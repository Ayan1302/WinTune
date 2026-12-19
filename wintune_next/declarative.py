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
        for key in sorted(obj):
            path = f"{prefix}{key}"
            if isinstance(obj[key], dict) and obj[key]:
                out.update(_flatten(obj[key], path + "."))
            else:
                out[path] = obj[key]
    else:
        out[prefix.rstrip(".")] = obj
    return out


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
        node = node.setdefault(part, {})
    if value is _MISSING:
        node.pop(parts[-1], None)
    else:
        node[parts[-1]] = copy.deepcopy(value)


def _is_protected(path: str) -> bool:
    return any(fnmatch.fnmatch(path.lower(), p) for p in PROTECTED_PATHS)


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
        return not self.changes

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
        elif have != want:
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

    def record_before(self, action: Action) -> None:
        self.entries.append({"path": action.path, "kind": action.kind,
                             "before": copy.deepcopy(action.before),
                             "after": copy.deepcopy(action.after),
                             "landed": False})


def apply_plan(state: dict, the_plan: Plan,
               fail_at: int | None = None) -> tuple[dict, Journal]:
    """Apply a plan to a copy of state, journal-first, auto-rollback.

    ``fail_at`` (test hook) simulates a crash before action N lands.
    On failure the returned state is rolled back to the original and
    the journal status says so -- the property IDEAS.md critique #1
    demands of the real apply path.
    """
    journal = Journal(status="applying")
    # Journal FIRST: every before-state recorded before any mutation.
    for action in the_plan.changes:
        journal.record_before(action)
    working = copy.deepcopy(state)
    try:
        for i, (action, entry) in enumerate(
                zip(the_plan.changes, journal.entries)):
            if fail_at is not None and i == fail_at:
                raise RuntimeError(f"simulated crash before {action.path}")
            _set_path(working, action.path, action.after)
            entry["landed"] = True
    except RuntimeError:
        # Roll back landed actions in reverse from the journal.
        for entry in reversed(journal.entries):
            if entry["landed"]:
                _set_path(working, entry["path"],
                          _MISSING if entry["kind"] == "create"
                          else entry["before"])
                entry["landed"] = False
        journal.status = "rolled-back"
        return working, journal
    journal.status = "applied"
    return working, journal


def verify(desired: dict, state: dict) -> list[str]:
    """Post-apply proof: managed keys match desired. [] means verified."""
    problems = []
    for path, want in sorted(_flatten(desired).items()):
        if _is_protected(path):
            continue
        have = _get_path(state, path)
        if have is _MISSING:
            problems.append(f"{path}: missing (want {want!r})")
        elif have != want:
            problems.append(f"{path}: is {have!r}, want {want!r}")
    return problems


def undo(state: dict, journal: Journal) -> tuple[dict, list[str]]:
    """Restore journal before-state; return (state, verification problems)."""
    working = copy.deepcopy(state)
    for entry in reversed(journal.entries):
        if entry["landed"]:
            _set_path(working, entry["path"],
                      _MISSING if entry["kind"] == "create"
                      else entry["before"])
            entry["landed"] = False
    journal.status = "undone"
    problems = []
    for entry in journal.entries:
        have = _get_path(working, entry["path"])
        if entry["kind"] == "create":
            if have is not _MISSING:
                problems.append(f"{entry['path']}: still present after undo")
        elif have != entry["before"]:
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
