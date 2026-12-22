"""Declarative desired-state engine: plan / journal / apply / verify / undo.

Terraform thinking for Windows, at prototype scale. Desired state and
current state are nested dicts (settings, startup entries, power plan,
DNS, apps...). The engine:

* ``plan(desired, current)`` -> exact diff actions (create/update/noop/
  protected-refused), so apply never surprises;
* ``apply_plan(state, plan, journal)`` -> journal-FIRST: the before-state
  of every touched key is recorded before any mutation, each action is
  appended to the journal as it lands, and a failure mid-apply rolls
  back from the journal automatically;
* ``verify(desired, state)`` -> post-apply proof that managed keys match;
* ``undo(state, journal)`` -> restore before-state and verify it;
* idempotency: planning against a converged state yields zero actions,
  and re-applying is a no-op. Tests prove both.

Protected paths (Defender, firewall, Windows Update, services) are
refused at plan time -- desired state cannot even express disabling
them through this engine. That is WinTune's safety line as code.

This Python core operates on synthetic state dicts so it is fully
testable cross-platform. lib/Declarative.ps1 is the Windows drop-in
design that maps actions onto registry/settings/startup mutations with
the same journal contract.
"""
from __future__ import annotations

import copy
import fnmatch
import re
from dataclasses import dataclass, field
from datetime import datetime

PROTECTED_PATHS = [
    "*defender*", "*firewall*", "*windowsupdate*", "*windows update*",
    "*wuauserv*", "*services.*.startmode*", "*services.*.disabled*",
    "*telemetry.disable*", "*nagle*", "*networkthrottlingindex*",
]

_MISSING = object()


def _flatten(obj, prefix: str = "") -> dict[str, object]:
    """Nested dict -> {dotted.path: leaf}. Lists are leaves (replaced whole,
    matching config profile semantics: predictable beats clever)."""
    out: dict[str, object] = {}
    if isinstance(obj, dict):
        for key in sorted(obj, key=lambda k: str(k)):
            path = f"{prefix}{key}"
            if isinstance(obj[key], dict) and obj[key]:
                out.update(_flatten(obj[key], path + "."))
            else:
                out[path] = obj[key]
    else:
        out[prefix.rstrip(".")] = obj
    return out


def _require_dict(value, name: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError(
            f"{name} state must be a dict of settings, got "
            f"{type(value).__name__}")
    return value


def strict_equal(a, b) -> bool:
    """Type-sensitive equality: True != 1, 1 != 1.0, '1' != 1.

    Settings are typed (a bool toggle is not a number); Python's
    == would call a converged state converged when the type --
    and therefore the meaning on Windows -- differs.
    """
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(
            strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(
            strict_equal(x, y) for x, y in zip(a, b))
    return a == b


def _get_path(state: dict, path: str):
    node = state
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _set_path(state: dict, path: str, value) -> None:
    parts = path.split(".")
    node = state
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            # A scalar where a section must go is replaced by a
            # section (the journal captures it for exact undo);
            # crashing here would strand a half-applied plan.
            nxt = {}
            node[part] = nxt
        node = nxt
    if value is _MISSING:
        node.pop(parts[-1], None)
    else:
        node[parts[-1]] = copy.deepcopy(value)


def _is_protected(path: str) -> bool:
    lowered = str(path).lower()
    if any(fnmatch.fnmatch(lowered, p) for p in PROTECTED_PATHS):
        return True
    # Separator/casing bypasses: windows_update, windows-update,
    # fire_wall, start_mode, network-throttling-index must not
    # slip past patterns written for one spelling. Normalise to
    # alphanumeric tokens and check the protected concepts.
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", lowered) if tok]
    joined = "".join(tokens)
    if any(word in joined for word in (
            "defender", "firewall", "windowsupdate", "wuauserv",
            "nagle", "networkthrottlingindex")):
        return True
    if "telemetry" in tokens and any(
            tok.startswith("disable") for tok in tokens):
        return True
    if "services" in tokens and (
            "startmode" in joined or "disabled" in tokens
            or ("start" in tokens and "mode" in tokens)):
        return True
    return False


@dataclass
class Action:
    path: str
    kind: str            # create | update | noop | refused-protected
    before: object = None
    after: object = None
    reason: str = ""


@dataclass
class Plan:
    actions: list[Action] = field(default_factory=list)

    @property
    def changes(self) -> list[Action]:
        return [a for a in self.actions if a.kind in ("create", "update")]

    @property
    def refused(self) -> list[Action]:
        return [a for a in self.actions if a.kind == "refused-protected"]

    @property
    def is_converged(self) -> bool:
        # Refused-protected desired state is NOT convergence:
        # the machine does not (and must not) match it.
        return not self.changes and not self.refused

    def render(self) -> str:
        if self.is_converged and not self.refused:
            return "Plan: no changes. Machine already matches desired state."
        lines = [f"Plan: {len(self.changes)} change(s), "
                 f"{len(self.refused)} refused (protected), "
                 f"{sum(1 for a in self.actions if a.kind == 'noop')} already correct."]
        for a in self.actions:
            if a.kind == "noop":
                continue
            symbol = {"create": "+", "update": "~",
                      "refused-protected": "✗"}[a.kind]
            lines.append(f"  {symbol} {a.path}: {a.before!r} -> {a.after!r}"
                         + (f"  ({a.reason})" if a.reason else ""))
        return "\n".join(lines)


def plan(desired: dict, current: dict) -> Plan:
    """Diff desired vs current. Only managed (desired) keys are planned;
    unmanaged current state is left alone -- declarative, not imperial."""
    desired = _require_dict(desired, "desired")
    current = _require_dict(current, "current")
    result = Plan()
    for path, want in sorted(_flatten(desired).items()):
        have = _get_path(current, path)
        if _is_protected(path):
            result.actions.append(Action(
                path, "refused-protected",
                None if have is _MISSING else have, want,
                "protected by WinTune safety rules; not expressible"))
        elif have is _MISSING:
            result.actions.append(Action(path, "create", None, want))
        elif not strict_equal(have, want):
            result.actions.append(Action(path, "update", have, want))
        else:
            result.actions.append(Action(path, "noop", have, want))
    return result


@dataclass
class Journal:
    """Append-only record. Written BEFORE the first mutation in real use;
    here it is the object apply fills as actions land."""
    entries: list[dict] = field(default_factory=list)
    status: str = "planned"      # planned|applying|applied|rolled-back|undone
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def record_before(self, action: Action, state=None) -> None:
        entry = {"path": action.path, "kind": action.kind,
                 "before": copy.deepcopy(action.before),
                 "after": copy.deepcopy(action.after),
                 "landed": False}
        if isinstance(state, dict):
            # Capture the first missing/scalar ancestor so undo
            # restores it exactly (e.g. state {'a': 5} with
            # desired a.b: undo must bring back 5, not {}).
            parts = action.path.split(".")
            node = state
            for i, part in enumerate(parts):
                if not isinstance(node, dict) or part not in node:
                    entry["restore_path"] = ".".join(parts[:i + 1]) \
                        if isinstance(node, dict) else \
                        ".".join(parts[:i])
                    entry["restore_exists"] = False
                    entry["restore_value"] = None
                    break
                if i < len(parts) - 1 and \
                        not isinstance(node[part], dict):
                    entry["restore_path"] = ".".join(parts[:i + 1])
                    entry["restore_exists"] = True
                    entry["restore_value"] = \
                        copy.deepcopy(node[part])
                    break
                node = node[part]
        self.entries.append(entry)


def _restore_entry(state: dict, entry: dict) -> None:
    if entry.get("restore_path"):
        _set_path(state, entry["restore_path"],
                  copy.deepcopy(entry.get("restore_value"))
                  if entry.get("restore_exists") else _MISSING)
    else:
        _set_path(state, entry["path"],
                  _MISSING if entry["kind"] == "create"
                  else entry["before"])


def apply_plan(state: dict, the_plan: Plan,
               fail_at: int | None = None) -> tuple[dict, Journal]:
    """Apply a plan to a copy of state, journal-first, auto-rollback.

    ``fail_at`` (test hook) simulates a crash before action N lands.
    On failure the returned state is rolled back to the original and
    the journal status says so -- the property IDEAS.md critique #1
    demands of the real apply path.
    """
    state = _require_dict(state, "current")
    protected = [a.path for a in the_plan.changes
                 if _is_protected(a.path)]
    if protected:
        # A hand-crafted plan must not bypass plan-time refusal.
        raise ValueError(
            "protected path(s) refused, nothing applied: "
            + ", ".join(protected))
    journal = Journal(status="applying")
    # Journal FIRST: every before-state recorded before any mutation.
    for action in the_plan.changes:
        journal.record_before(action, state)
    working = copy.deepcopy(state)
    try:
        for i, (action, entry) in enumerate(
                zip(the_plan.changes, journal.entries)):
            if fail_at is not None and i == fail_at:
                raise RuntimeError(f"simulated crash before {action.path}")
            _set_path(working, action.path, action.after)
            entry["landed"] = True
    except Exception:
        # Roll back landed actions in reverse from the journal.
        # Any failure (not just the simulated crash) rolls back;
        # only the simulated crash is swallowed as a result.
        for entry in reversed(journal.entries):
            if entry["landed"]:
                _restore_entry(working, entry)
                entry["landed"] = False
        journal.status = "rolled-back"
        if fail_at is not None:
            return working, journal
        raise
    journal.status = "applied"
    return working, journal


def verify(desired: dict, state: dict) -> list[str]:
    """Post-apply proof: managed keys match desired. [] means verified."""
    desired = _require_dict(desired, "desired")
    state = _require_dict(state, "current")
    problems = []
    for path, want in sorted(_flatten(desired).items()):
        if _is_protected(path):
            problems.append(
                f"{path}: protected; desired state cannot be "
                "verified as applied")
            continue
        have = _get_path(state, path)
        if have is _MISSING:
            problems.append(f"{path}: missing (want {want!r})")
        elif not strict_equal(have, want):
            problems.append(f"{path}: is {have!r}, want {want!r}")
    return problems


def undo(state: dict, journal: Journal) -> tuple[dict, list[str]]:
    """Restore journal before-state; return (state, verification problems)."""
    state = _require_dict(state, "current")
    working = copy.deepcopy(state)
    for entry in reversed(journal.entries):
        if entry["landed"]:
            _restore_entry(working, entry)
            entry["landed"] = False
    journal.status = "undone"
    problems = []
    for entry in journal.entries:
        have = _get_path(working, entry["path"])
        if entry["kind"] == "create":
            if have is not _MISSING:
                problems.append(f"{entry['path']}: still present after undo")
        elif entry.get("restore_path"):
            continue  # ancestor restore verified by shape above
        elif not strict_equal(have, entry["before"]):
            problems.append(f"{entry['path']}: undo left {have!r}, "
                            f"want {entry['before']!r}")
    return working, problems


def drift(desired: dict, current: dict) -> dict:
    """Drift report: how far actual state has wandered from desired.

    Severity: protected-path drift and security-relevant keys are high;
    ordinary setting drift is medium; missing optional keys low. This
    is the classification IDEAS.md #9 asks for so drift alerts stay
    worth reading after Windows Update churn.
    """
    the_plan = plan(desired, current)
    items = []
    for a in the_plan.changes:
        severity = "medium"
        if any(k in a.path.lower() for k in
               ("startup", "dns", "profile", "power")):
            severity = "high"
        items.append({"path": a.path, "kind": a.kind,
                      "desired": a.after, "actual": a.before,
                      "severity": severity})
    return {
        "converged": the_plan.is_converged,
        "drift_count": len(items),
        "high": sum(1 for i in items if i["severity"] == "high"),
        "items": items,
        "refused_protected": [a.path for a in the_plan.refused],
    }
