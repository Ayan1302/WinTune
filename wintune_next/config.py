"""Config schema validation + named profiles with diff preview.

Today Get-WTConfig parses JSON and hopes: a typo'd key is silently ignored
(Get-WTOpt returns the default), an unknown power.plan is passed to
powercfg as if it were a GUID, and missing boot.* keys are dereferenced
directly. For a tool whose whole promise is "measured and reproducible",
config mistakes should be loud, early, and specific.

Profiles are partial configs deep-merged over the base config, so
`balanced` / `gaming` / `battery` are small, reviewable deltas instead of
three full copies that drift apart. The diff preview shows exactly what
switching profile would change before anything is applied.
"""
from __future__ import annotations

import copy

# section -> {key: (type, validator-or-None, description)}
_SCHEMA: dict[str, dict[str, tuple]] = {
    "startup": {
        "disable": (list, "str-list", "wildcard patterns to turn off"),
        "keep": (list, "str-list", "wildcard patterns that always win"),
    },
    "power": {
        "plan": (str, ("balanced", "high-performance", "power-saver"),
                 "power plan name"),
        "fastStartup": (bool, None, "Fast Startup on/off"),
    },
    "memory": {
        "ensureCompression": (bool, None, ""),
        "edgeNoBackground": (bool, None, ""),
        "alertAppMB": ((int, float), (100, 64000), "heavy-app alert threshold"),
    },
    "gaming": {
        "disableGameBarCapture": (bool, None, ""),
        "gameMode": (bool, None, "Windows Game Mode"),
    },
    "gameMode": {
        "closeApps": (list, "str-list", "process names closed by `game`"),
        "reopenApps": (list, "str-list", "process names reopened by `game -End`"),
        "powerPlan": (str, ("", "balanced", "high-performance", "power-saver"), ""),
    },
    "boot": {
        "targetSec": ((int, float), (10, 600), "slow-boot target"),
        "compareWithLast": (int, (3, 100), "regression window"),
        "regressionPercent": ((int, float), (1, 500), ""),
        "regressionMinSec": ((int, float), (0, 300), ""),
        "trackerDelayMinutes": (int, (0, 120), ""),
    },
    "drift": {"checkDelayMinutes": (int, (0, 120), "")},
    "delayedLaunch": {
        "delayMinutes": (int, (0, 120), ""),
        "gapSeconds": (int, (0, 600), ""),
        "apps": (list, "apps", "delayed-launch app entries"),
    },
    "maintenance": {"tempOlderThanDays": (int, (0, 365), "")},
    "health": {
        "driverMaxAgeYears": ((int, float), (0, 20), ""),
        "biosMaxAgeYears": ((int, float), (0, 20), ""),
        "minFreePercent": ((int, float), (0, 90), ""),
        "maxUptimeDays": ((int, float), (1, 365), ""),
    },
    "apps": {"install": (list, "str-list", "winget ids")},
    "safety": {"createRestorePoint": (bool, None, "")},
    "network": {
        "enabled": (bool, None, "network audit/probes on/off"),
        "probeCount": (int, (10, 1000), "pings per endpoint per session"),
        "probeIntervalSec": ((int, float), (0.2, 60), "seconds between probes"),
        "bufferbloatTest": (bool, None, "loaded-latency test on/off"),
        "dnsBenchmark": (bool, None, "benchmark resolvers in audit"),
        "endpoints": (list, "str-list",
                      "extra probe endpoints (host or name=host); game "
                      "server addresses go here, never hardcoded"),
    },
}

_APP_KEYS = {"name", "enabled", "processName", "path", "args"}


def validate_config(cfg: dict) -> list[str]:
    """Return a list of human-readable problems ([] means valid).

    Unknown keys are errors, not warnings: in a safety-first tool a
    silently-ignored `stratup.disable` typo is a real failure mode.
    """
    problems: list[str] = []
    if not isinstance(cfg, dict):
        return ["config root must be a JSON object"]
    for section, values in cfg.items():
        if section not in _SCHEMA:
            problems.append(f"unknown section '{section}' (typo? known: "
                            f"{', '.join(sorted(_SCHEMA))})")
            continue
        if not isinstance(values, dict):
            problems.append(f"'{section}' must be an object")
            continue
        for key, value in values.items():
            spec = _SCHEMA[section].get(key)
            if spec is None:
                problems.append(f"unknown key '{section}.{key}' (typo? known: "
                                f"{', '.join(sorted(_SCHEMA[section]))})")
                continue
            typ, rule, _ = spec
            # bool is a subclass of int in Python; exclude it from numbers.
            if isinstance(value, bool) and typ is not bool:
                problems.append(f"'{section}.{key}' must be {typ}, got boolean")
                continue
            if not isinstance(value, typ):
                problems.append(f"'{section}.{key}' must be "
                                f"{getattr(typ, '__name__', typ)}, "
                                f"got {type(value).__name__}")
                continue
            if rule == "str-list":
                bad = [v for v in value if not isinstance(v, str) or not v.strip()]
                if bad:
                    problems.append(f"'{section}.{key}' must be non-empty strings; "
                                    f"bad entries: {bad!r}")
            elif rule == "apps":
                for i, app in enumerate(value):
                    if not isinstance(app, dict):
                        problems.append(f"'delayedLaunch.apps[{i}]' must be an object")
                        continue
                    unknown = set(app) - _APP_KEYS
                    if unknown:
                        problems.append(f"'delayedLaunch.apps[{i}]' unknown keys: "
                                        f"{sorted(unknown)}")
                    if app.get("enabled") and not app.get("path"):
                        problems.append(f"'delayedLaunch.apps[{i}]' is enabled "
                                        "but has no path")
            elif isinstance(rule, tuple) and rule and isinstance(rule[0], str):
                if value not in rule:
                    problems.append(f"'{section}.{key}' must be one of "
                                    f"{list(rule)}, got {value!r}")
            elif isinstance(rule, tuple) and len(rule) == 2:
                lo, hi = rule
                if not (lo <= value <= hi):
                    problems.append(f"'{section}.{key}'={value} outside "
                                    f"sane range {lo}..{hi}")
    # Cross-field sanity: keep must be able to win, so flag exact overlaps
    # where the same pattern is in both lists (almost always a mistake).
    startup = cfg.get("startup") or {}
    overlap = set(startup.get("disable") or []) & set(startup.get("keep") or [])
    if overlap:
        problems.append(f"patterns in both startup.disable and startup.keep "
                        f"(keep wins, so disable is dead config): {sorted(overlap)}")
    return problems


PROFILES: dict[str, dict] = {
    "balanced": {},  # the base config as-is
    "gaming": {
        "power": {"plan": "high-performance"},
        "gaming": {"disableGameBarCapture": True, "gameMode": True},
        "gameMode": {"powerPlan": "high-performance"},
        "memory": {"alertAppMB": 2000},
        "network": {"enabled": True, "bufferbloatTest": True},
    },
    "battery": {
        "power": {"plan": "power-saver"},
        "memory": {"alertAppMB": 1500},
        "boot": {"targetSec": 90},
    },
}


def deep_merge(base: dict, overlay: dict) -> dict:
    """Merge overlay onto a copy of base; lists are replaced, not unioned.

    Replacing lists is the predictable choice for profiles: a gaming
    profile that wants a different closeApps list should say the whole
    list, and the diff preview then shows it honestly.
    """
    out = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def apply_profile(cfg: dict, name: str) -> dict:
    if name not in PROFILES:
        raise ValueError(f"unknown profile {name!r}; known: {sorted(PROFILES)}")
    return deep_merge(cfg, PROFILES[name])


def diff_config(before: dict, after: dict, prefix: str = "") -> list[str]:
    """Human-readable leaf-by-leaf diff, for previewing a profile switch."""
    lines: list[str] = []
    for key in sorted(set(before) | set(after)):
        path = f"{prefix}{key}"
        b, a = before.get(key), after.get(key)
        if isinstance(b, dict) and isinstance(a, dict):
            lines.extend(diff_config(b, a, path + "."))
        elif b != a:
            lines.append(f"{path}: {b!r} -> {a!r}")
    return lines
