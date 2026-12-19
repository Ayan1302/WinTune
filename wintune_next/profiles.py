"""Machine profiles end-to-end: balanced / gaming / battery.

A profile is a small, reviewable *desired-state delta* over ``wintune.json``
-- not a tweak pack, and not three full config copies that drift apart.
This module is the strict layer on top of ``config.PROFILES``:

* every profile has a stated intent (what it optimises for, what it
  deliberately does not touch);
* applying a profile to a config produces a complete desired state that
  must pass ``config.validate_config`` -- a profile that yields an invalid
  config is a bug, and it fails loudly here instead of at apply time;
* ``profile_diff`` previews the exact leaf-by-leaf change before anything
  is applied (dry-run by construction: this module never writes files
  and never changes the system);
* protected keys can *never* be changed by a profile. A profile delta
  that tries to touch Defender / firewall / Windows Update / services,
  remove the startup keep-list, drop the restore-point safety net, or
  install apps is refused outright -- not silently stripped, because a
  silent strip would hide exactly the intent a reviewer needs to see.

Profiles only move documented, reversible settings (power plan, Game
Mode, alert thresholds, probe cadence). Switching profile is therefore
just another declarative diff: plan -> journal -> apply -> verify, with
the previous config as the undo.
"""
from __future__ import annotations

import copy
import fnmatch

from . import config as cfgmod

# Dotted-path patterns a profile may never set, however it is defined.
# The first block is the WinTune safety line (Defender/firewall/Update/
# services); the second is "a profile is a posture, not a licence":
# it cannot weaken the user's own keep-list, safety net, or app set.
PROTECTED_PROFILE_KEYS = [
    "*defender*", "*firewall*", "*windowsupdate*", "*windows update*",
    "*wuauserv*", "*trustedinstaller*", "*services.*",
    "*nagle*", "*networkthrottlingindex*", "*tcpnodelay*",
    "startup.keep", "safety.*", "apps.*",
]


class ProfileError(ValueError):
    """A profile definition or application was refused, with the reason."""


# name -> {description, when_to_use, delta}. Deltas are partial configs
# deep-merged over the base (lists replaced whole, per config.deep_merge).
# ``balanced`` is deliberately explicit rather than ``{}``: switching back
# to balanced must converge the keys gaming/battery moved, otherwise
# "balanced" would silently mean "whatever the last profile left behind".
PROFILE_DEFS: dict[str, dict] = {
    "balanced": {
        "description": "Everyday default: balanced power, Game Mode on, "
                       "normal alert thresholds, network probes on.",
        "when_to_use": "Daily driving -- work, browsing, occasional games. "
                       "The state a fresh bootstrap should land in.",
        "delta": {
            "power": {"plan": "balanced"},
            "gaming": {"disableGameBarCapture": True, "gameMode": True},
            "gameMode": {"powerPlan": ""},
            "memory": {"alertAppMB": 2500},
            "boot": {"targetSec": 60},
            "network": {"enabled": True, "bufferbloatTest": True,
                        "probeCount": 100},
        },
    },
    "gaming": {
        "description": "Match posture: high-performance power plan, Game "
                       "Mode + capture off, tighter memory alerts, "
                       "bufferbloat probing on so evening queueing is "
                       "measured, not guessed at.",
        "when_to_use": "CS2/Valorant sessions on AC power. Removes measured "
                       "interference only -- it does not kill services, "
                       "disable security, or promise FPS/ping.",
        "delta": {
            "power": {"plan": "high-performance"},
            "gaming": {"disableGameBarCapture": True, "gameMode": True},
            "gameMode": {"powerPlan": "high-performance"},
            "memory": {"alertAppMB": 2000},
            "boot": {"targetSec": 55},
            "network": {"enabled": True, "bufferbloatTest": True,
                        "probeCount": 200},
        },
    },
    "battery": {
        "description": "Unplugged posture: power-saver plan, relaxed boot "
                       "target, earlier heavy-app alerts, lighter network "
                       "probing (no loaded-latency test on battery).",
        "when_to_use": "On battery / travelling. Trades peak clocks for "
                       "runtime; nothing is disabled that a later profile "
                       "switch cannot restore.",
        "delta": {
            "power": {"plan": "power-saver"},
            "gaming": {"disableGameBarCapture": True, "gameMode": False},
            "gameMode": {"powerPlan": "power-saver"},
            "memory": {"alertAppMB": 1500},
            "boot": {"targetSec": 90},
            "network": {"enabled": True, "bufferbloatTest": False,
                        "probeCount": 50},
        },
    },
}


def _flatten(obj, prefix: str = "") -> dict[str, object]:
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


def protected_keys_in(delta: dict) -> list[str]:
    """Dotted paths in ``delta`` that a profile is never allowed to set."""
    return [path for path in _flatten(delta or {})
            if any(fnmatch.fnmatch(path.lower(), pattern)
                   for pattern in PROTECTED_PROFILE_KEYS)]


def _resolve(name_or_delta) -> tuple[str, dict]:
    """Accept a profile name or a raw delta dict; return (label, delta)."""
    if isinstance(name_or_delta, dict):
        return "<custom>", copy.deepcopy(name_or_delta)
    name = str(name_or_delta)
    if name not in PROFILE_DEFS:
        raise ProfileError(
            f"unknown profile {name!r}; known profiles: "
            f"{', '.join(sorted(PROFILE_DEFS))} "
            f"(try `profile list`)")
    return name, copy.deepcopy(PROFILE_DEFS[name]["delta"])


def validate_profile(name_or_delta) -> list[str]:
    """Problems with a profile definition ([] = safe to apply).

    Checks the two failure modes that matter: protected keys (refused)
    and a delta that is not even shaped like a config (unknown sections /
    keys / values, caught by the same schema as ``wintune.json``).
    """
    try:
        _label, delta = _resolve(name_or_delta)
    except ProfileError as exc:
        return [str(exc)]
    problems = [f"protected key '{path}' can never be changed by a "
                f"profile (WinTune safety line)"
                for path in protected_keys_in(delta)]
    problems.extend(f"profile delta: {p}"
                    for p in cfgmod.validate_config(delta))
    return problems


def list_profiles() -> list[dict]:
    """All profiles with intent and the exact keys each one moves."""
    out = []
    for name in sorted(PROFILE_DEFS):
        spec = PROFILE_DEFS[name]
        out.append({
            "name": name,
            "description": spec["description"],
            "when_to_use": spec["when_to_use"],
            "keys": sorted(_flatten(spec["delta"])),
            "delta": copy.deepcopy(spec["delta"]),
        })
    return out


def get_profile(name: str) -> dict:
    """One profile's full definition. Raises ProfileError if unknown."""
    label, delta = _resolve(name)
    spec = PROFILE_DEFS[label]
    return {"name": label, "description": spec["description"],
            "when_to_use": spec["when_to_use"],
            "keys": sorted(_flatten(delta)), "delta": delta,
            "protected_keys": list(PROTECTED_PROFILE_KEYS)}


def apply_profile_to_config(config: dict, name_or_delta) -> dict:
    """Desired state = profile delta deep-merged over ``config``.

    Pure function: the input config is not mutated and nothing is
    written anywhere. Raises ProfileError if the profile touches a
    protected key or the resulting config fails schema validation --
    the caller gets a refusal with reasons, never a half-valid state.
    """
    if not isinstance(config, dict):
        raise ProfileError("base config must be a JSON object (dict), "
                           f"got {type(config).__name__}")
    label, delta = _resolve(name_or_delta)
    refused = protected_keys_in(delta)
    if refused:
        raise ProfileError(
            f"profile '{label}' refused: it tries to change protected "
            f"key(s) {', '.join(refused)}. Profiles can never touch "
            f"Defender/firewall/Windows Update/services, the startup "
            f"keep-list, the restore-point safety net, or the app set.")
    desired = cfgmod.deep_merge(config, delta)
    problems = cfgmod.validate_config(desired)
    if problems:
        raise ProfileError(
            f"profile '{label}' would produce an invalid config: "
            + "; ".join(problems))
    return desired


def profile_diff(config: dict, name_or_delta) -> dict:
    """Preview switching ``config`` to a profile. Changes nothing.

    Returns the structured diff (for reports/tests) plus human lines
    (for the CLI). A protected-key attempt is reported in
    ``refused_protected`` with ``valid=False`` instead of raising, so a
    preview UI can show *why* -- ``apply_profile_to_config`` is the
    strict path that raises.
    """
    label, delta = _resolve(name_or_delta)
    refused = protected_keys_in(delta)
    if refused:
        return {"profile": label, "valid": False, "converged": False,
                "changes": [], "lines": [],
                "refused_protected": refused,
                "problems": [f"protected key '{p}' can never be changed "
                             f"by a profile" for p in refused],
                "desired_state": None}
    desired = cfgmod.deep_merge(config or {}, delta)
    problems = cfgmod.validate_config(desired)
    before_flat = _flatten(config or {})
    changes = [{"path": path, "before": before_flat.get(path),
                "after": after}
               for path, after in sorted(_flatten(desired).items())
               if before_flat.get(path) != after
               and path in _flatten(delta)]
    return {
        "profile": label,
        "valid": not problems,
        "converged": not changes,
        "changes": changes,
        "lines": cfgmod.diff_config(config or {}, desired),
        "refused_protected": [],
        "problems": problems,
        "desired_state": desired,
    }
