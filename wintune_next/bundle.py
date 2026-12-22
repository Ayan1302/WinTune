"""Reproducibility bundle: fresh install -> one command -> known-good.

A bundle is the full desired state as portable JSON: WinTune config,
profiles, winget app manifest, and declared settings. It is diffable,
versionable (git), and shareable after redaction. This module builds,
validates and diffs bundles; lib/Bootstrap.ps1 is the Windows side
(dry-run by default, journal-first when it applies).

Deliberately NOT in a bundle: passwords, licence keys, browser
profiles, personal files, machine-specific paths that won't exist on
the next install. Reproducibility is about the *system*, not cloning
your data -- backups are a different tool's job.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import validate_config
from .declarative import plan as declarative_plan
from .profiles import PROFILE_DEFS

BUNDLE_SCHEMA = 1
# Top-level keys a bundle may carry. Unknown keys are loud errors, like
# config typos: a misspelled "setings" must not silently drop state.
_BUNDLE_KEYS = {"schema_version", "bundle_version", "version",
                "wintune_next_version", "name", "created", "config",
                "apps", "settings", "profiles", "notes"}


class BundleError(ValueError):
    """A bundle could not be exported/imported; message says exactly why."""
# Winget ids are Publisher.Package. The obvious regex
# r"^[\w.+-]+(\.[\w.+-]+)+$" is catastrophically ambiguous (CodeQL
# "inefficient regular expression"): '.' is in the character class AND
# the separator, so a long non-matching id backtracks exponentially.
# This charset regex is unambiguous (one quantifier, linear), and the
# interior-dot check in _is_winget_id preserves the old regex's exact
# language: charset-only, at least 3 chars, a '.' that is neither the
# first nor the last character.
_WINGET_ID_CHARS_RE = re.compile(r"^[\w.+-]+$")


def _is_winget_id(app: str) -> bool:
    return (len(app) >= 3 and "." in app[1:-1]
            and _WINGET_ID_CHARS_RE.match(app) is not None)
_FORBIDDEN_KEYS = {"password", "passwd", "secret", "token", "apikey",
                   "api_key", "licence", "licensekey", "privatekey"}


def build_bundle(config: dict, apps: list[str] | None = None,
                 settings: dict | None = None,
                 name: str = "wintune-bundle",
                 profiles: list[str] | None = None) -> dict:
    """Assemble a bundle from config + app manifest + declared settings.

    Carries three version stamps, on purpose: ``schema_version`` /
    ``bundle_version`` (the bundle format, for importers) and
    ``wintune_next_version`` (the tool that wrote it, for debugging).
    ``profiles`` optionally names the machine profiles this bundle is
    meant to be used with (validated against profiles.PROFILE_DEFS).
    """
    apps = apps or ((config.get("apps") or {}).get("install") or [])
    return {
        "schema_version": BUNDLE_SCHEMA,
        "bundle_version": BUNDLE_SCHEMA,
        "version": BUNDLE_SCHEMA,
        "wintune_next_version": __version__,
        "name": name,
        "profiles": list(profiles or []),
        "created": datetime.now().isoformat(timespec="seconds"),
        "config": copy.deepcopy(config),
        "apps": sorted(set(apps)),
        "settings": copy.deepcopy(settings or {}),
        "notes": "Desired state only. No secrets, no personal files. "
                 "Apply via bootstrap dry-run -> journal -> apply -> verify.",
    }


def validate_bundle(bundle: dict) -> list[str]:
    """Return problems ([] = valid). Loud, specific, like config validation.

    Every problem names the field and the fix, because bundles travel:
    the person importing one on a fresh install should never have to
    guess which key a validator objected to.
    """
    problems: list[str] = []
    if not isinstance(bundle, dict):
        return [f"bundle root must be a JSON object, got "
                f"{type(bundle).__name__}"]
    for key in sorted(set(bundle) - _BUNDLE_KEYS):
        problems.append(f"unknown top-level key '{key}' (typo? known: "
                        f"{', '.join(sorted(_BUNDLE_KEYS))})")
    # Version fields: schema_version is canonical; bundle_version /
    # version are aliases that must agree with it when present, so a
    # hand-edited bundle cannot claim two formats at once.
    if "schema_version" not in bundle:
        problems.append(f"schema_version is missing (expected "
                        f"{BUNDLE_SCHEMA}; was this file written by "
                        f"build_bundle/export_bundle?)")
    elif bundle.get("schema_version") != BUNDLE_SCHEMA:
        problems.append(f"schema_version must be {BUNDLE_SCHEMA}, "
                        f"got {bundle.get('schema_version')!r} -- this "
                        f"tool cannot import that bundle format")
    for alias in ("bundle_version", "version"):
        if alias in bundle and bundle[alias] != bundle.get("schema_version"):
            problems.append(f"{alias}={bundle[alias]!r} disagrees with "
                            f"schema_version="
                            f"{bundle.get('schema_version')!r}; "
                            f"fix one of them")
    if "name" in bundle and not (isinstance(bundle["name"], str)
                                 and bundle["name"].strip()):
        problems.append("name must be a non-empty string")
    config = bundle.get("config")
    if not isinstance(config, dict):
        problems.append("config must be an object (the wintune.json "
                        "desired state)")
    else:
        problems.extend(f"config: {p}" for p in validate_config(config))
    if "settings" in bundle and not isinstance(bundle["settings"], dict):
        problems.append("settings must be an object of declared settings")
    profiles = bundle.get("profiles", [])
    if not isinstance(profiles, list) or \
            not all(isinstance(p, str) for p in profiles):
        problems.append("profiles must be a list of profile names "
                        f"({', '.join(sorted(PROFILE_DEFS))})")
    else:
        for profile in profiles:
            if profile not in PROFILE_DEFS:
                problems.append(f"profiles: unknown profile "
                                f"{profile!r} (known: "
                                f"{', '.join(sorted(PROFILE_DEFS))})")
    apps = bundle.get("apps")
    if not isinstance(apps, list):
        problems.append("apps must be a list of winget ids")
    else:
        for i, app in enumerate(apps):
            if not isinstance(app, str) or not _is_winget_id(app):
                problems.append(f"apps[{i}]: {app!r} is not a winget id "
                                f"(expected Publisher.Package form, "
                                f"e.g. 'Git.Git')")
        dupes = sorted({a for a in apps if apps.count(a) > 1})
        if dupes:
            problems.append(f"apps: duplicates present: {dupes}")
    # Secrets must never ride along in a shareable bundle.
    def scan(obj, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k.lower().replace("-", "").replace("_", "") in \
                        {f.replace("_", "") for f in _FORBIDDEN_KEYS}:
                    problems.append(f"{path}{k}: secrets do not belong "
                                    f"in a bundle")
                scan(v, path + k + ".")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                scan(v, f"{path}[{i}].")
    scan(bundle)
    return problems


def diff_bundles(before: dict, after: dict) -> dict:
    """What changes if you move from bundle A to bundle B."""
    config_plan = declarative_plan(after.get("config") or {},
                                   before.get("config") or {})
    settings_plan = declarative_plan(after.get("settings") or {},
                                     before.get("settings") or {})
    apps_before, apps_after = set(before.get("apps") or []), \
        set(after.get("apps") or [])
    return {
        "config_changes": [f"{a.path}: {a.before!r} -> {a.after!r}"
                           for a in config_plan.changes],
        "settings_changes": [f"{a.path}: {a.before!r} -> {a.after!r}"
                             for a in settings_plan.changes],
        "apps_added": sorted(apps_after - apps_before),
        "apps_removed": sorted(apps_before - apps_after),
        "profiles_before": list(before.get("profiles") or []),
        "profiles_after": list(after.get("profiles") or []),
        "refused_protected": [a.path for a in
                              config_plan.refused + settings_plan.refused],
    }


def import_plan(bundle: dict, current_state: dict,
                installed_apps: list[str] | None = None) -> dict:
    """Plan to converge a (fresh) machine onto a bundle. Dry-run data only.

    current_state: synthetic/actual state dict for config+settings.
    Apps already installed are no-ops -- idempotent bootstrap.
    """
    problems = validate_bundle(bundle)
    if problems:
        return {"valid": False, "problems": problems, "actions": []}
    desired = {"config": bundle.get("config") or {},
               "settings": bundle.get("settings") or {}}
    the_plan = declarative_plan(desired, current_state)
    installed = set(installed_apps or [])
    return {
        "valid": True,
        "problems": [],
        "plan": the_plan.render(),
        "changes": len(the_plan.changes),
        "refused_protected": [a.path for a in the_plan.refused],
        "apps_to_install": [a for a in bundle.get("apps", [])
                            if a not in installed],
        "apps_already_present": [a for a in bundle.get("apps", [])
                                 if a in installed],
        "converged": the_plan.is_converged and
                     all(a in installed for a in bundle.get("apps", [])),
    }


def round_trip_validate(bundle: dict) -> dict:
    """Prove a bundle survives JSON export -> import unchanged.

    Serialises and re-parses the bundle, validates both copies, and
    compares them canonically. Catches the reproducibility killers a
    plain validate misses: non-JSON values (tuples, sets, datetimes)
    that would crash or silently mutate on export, and key ordering
    that would make git diffs noisy. Returns {ok, problems, bundle}
    where bundle is the normalised (re-parsed) copy.
    """
    problems = validate_bundle(bundle)
    try:
        text = json.dumps(bundle, indent=2, sort_keys=True)
    except (TypeError, ValueError) as exc:
        return {"ok": False,
                "problems": problems + [f"bundle is not JSON-"
                                        f"serialisable: {exc}"],
                "bundle": None}
    normalised = json.loads(text)
    problems.extend(p for p in validate_bundle(normalised)
                    if p not in problems)
    if normalised != bundle:
        changed = sorted(
            k for k in set(normalised) | set(bundle)
            if normalised.get(k) != bundle.get(k))
        problems.append("round-trip changed top-level key(s): "
                        + ", ".join(changed)
                        + " (non-JSON types such as tuples/sets do "
                          "not survive export)")
    return {"ok": not problems, "problems": problems,
            "bundle": normalised}


def export_bundle(bundle: dict, path: str | Path) -> Path:
    """Write a bundle to ``path`` as UTF-8 JSON, after round-trip proof.

    Refuses to write an invalid bundle: a broken bundle discovered on
    the fresh install it was meant to bootstrap is the worst outcome.
    Raises BundleError listing every problem.
    """
    check = round_trip_validate(bundle)
    if not check["ok"]:
        raise BundleError("refusing to export an invalid bundle:\n- "
                          + "\n- ".join(check["problems"]))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(check["bundle"], indent=2, sort_keys=True)
                   + "\n", encoding="utf-8")
    return out


def import_bundle(path: str | Path) -> dict:
    """Read and validate a bundle file. Raises BundleError, clearly.

    Distinguishes the three real failure modes -- file missing, file
    not JSON, JSON that is not a valid bundle -- instead of surfacing
    a bare traceback on a fresh machine.
    """
    src = Path(path)
    if not src.is_file():
        raise BundleError(f"bundle file not found: {src}")
    try:
        bundle = json.loads(src.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"{src} is not valid JSON: {exc}") from exc
    check = round_trip_validate(bundle)
    if not check["ok"]:
        raise BundleError(f"{src} is not a valid bundle:\n- "
                          + "\n- ".join(check["problems"]))
    return check["bundle"]
