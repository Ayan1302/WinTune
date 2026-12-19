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
import re
from datetime import datetime

from .config import validate_config
from .declarative import plan as declarative_plan

BUNDLE_SCHEMA = 1
_WINGET_ID_RE = re.compile(r"^[\w.+-]+(\.[\w.+-]+)+$")
_FORBIDDEN_KEYS = {"password", "passwd", "secret", "token", "apikey",
                   "api_key", "licence", "licensekey", "privatekey"}


def build_bundle(config: dict, apps: list[str] | None = None,
                 settings: dict | None = None,
                 name: str = "wintune-bundle") -> dict:
    """Assemble a bundle from config + app manifest + declared settings."""
    apps = apps or ((config.get("apps") or {}).get("install") or [])
    return {
        "schema_version": BUNDLE_SCHEMA,
        "name": name,
        "created": datetime.now().isoformat(timespec="seconds"),
        "config": copy.deepcopy(config),
        "apps": sorted(set(apps)),
        "settings": copy.deepcopy(settings or {}),
        "notes": "Desired state only. No secrets, no personal files. "
                 "Apply via bootstrap dry-run -> journal -> apply -> verify.",
    }


def validate_bundle(bundle: dict) -> list[str]:
    """Return problems ([] = valid). Loud, specific, like config validation."""
    problems: list[str] = []
    if not isinstance(bundle, dict):
        return ["bundle root must be a JSON object"]
    if bundle.get("schema_version") != BUNDLE_SCHEMA:
        problems.append(f"schema_version must be {BUNDLE_SCHEMA}, "
                        f"got {bundle.get('schema_version')!r}")
    config = bundle.get("config")
    if not isinstance(config, dict):
        problems.append("bundle.config must be an object (wintune.json)")
    else:
        problems.extend(f"config: {p}" for p in validate_config(config))
    apps = bundle.get("apps")
    if not isinstance(apps, list):
        problems.append("bundle.apps must be a list of winget ids")
    else:
        for app in apps:
            if not isinstance(app, str) or not _WINGET_ID_RE.match(app):
                problems.append(f"apps: {app!r} is not a winget id "
                                f"(expected Publisher.Package form)")
        if len(apps) != len(set(apps)):
            problems.append("apps: duplicates present")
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
