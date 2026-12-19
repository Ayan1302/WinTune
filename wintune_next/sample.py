"""Deterministic synthetic data so the prototype can be demoed anywhere.

Story baked into the data (so the analytics have something true to find):
* ~45 days of boots, median ~52s, then a regime shift to ~71s when a chat
  app and a music app start auto-launching (culprits appear on slow boots);
* a few one-off freak boots (update days) that must NOT become the baseline;
* 7 days of hourly memory samples with one app leaking ~220 MB/day and one
  heavy-but-stable app.
All names/numbers are invented for the demo.
"""
from __future__ import annotations

import csv
import json
import random
from datetime import datetime, timedelta
from pathlib import Path


def generate(out_dir: str | Path, seed: int = 42) -> dict[str, Path]:
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    start = datetime(2026, 11, 3, 8, 15)

    boots_path = out / "boots.csv"
    with open(boots_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Time", "TotalSec", "MainPathSec", "PostBootSec", "Culprits", "Flag"])
        for day in range(45):
            t = start + timedelta(days=day, minutes=rng.randint(-40, 90))
            shifted = day >= 30
            main = rng.gauss(24, 2.5)
            post = rng.gauss(43 if shifted else 27, 4)
            culprits = [("Windows Defender Antivirus Service", rng.gauss(3, 1))]
            if shifted:
                culprits += [("ChatApp", rng.gauss(14, 3)),
                             ("MusicStreamer", rng.gauss(9, 2.5))]
            if day in (9, 37):  # update-day freak boots
                post += rng.gauss(55, 8)
                culprits.append(("Windows Modules Installer", rng.gauss(38, 6)))
            if rng.random() < 0.3:
                culprits.append(("GameLauncher", rng.gauss(5, 2)))
            total = main + post
            culprit_text = "; ".join(
                f"{name} +{max(1.0, sec):.1f}s"
                for name, sec in sorted(culprits, key=lambda c: -c[1])[:4])
            w.writerow([t.isoformat(), f"{total:.1f}", f"{main:.1f}",
                        f"{post:.1f}", culprit_text, ""])

    memory_path = out / "memory.csv"
    with open(memory_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Time", "App", "RamMB", "PrivateMB"])
        t0 = datetime(2026, 12, 11, 0, 0)
        for hour in range(7 * 24):
            t = t0 + timedelta(hours=hour)
            day_frac = hour / 24
            apps = {
                "_InUse": 8200 + 220 * day_frac + rng.gauss(0, 250),
                "Browser": 2100 + rng.gauss(0, 180),
                "ChatApp": 650 + 220 * day_frac + rng.gauss(0, 40),  # the leak
                "MusicStreamer": 480 + rng.gauss(0, 60),
                "IDE": 1250 + rng.gauss(0, 220),
                "Windows services": 1400 + rng.gauss(0, 90),
                "Defender": 320 + rng.gauss(0, 30),
            }
            for app, mb in apps.items():
                w.writerow([t.isoformat(), app, f"{max(20, mb):.0f}",
                            f"{max(20, mb * 0.82):.0f}"])

    startup_path = out / "startup.json"
    startup_path.write_text(json.dumps([
        {"Name": "ChatApp", "Command": r"C:\Users\demo\AppData\Local\ChatApp\ChatApp.exe",
         "Enabled": True, "Source": "HKCU Run"},
        {"Name": "MusicStreamer", "Command": r"C:\Users\demo\AppData\Roaming\MusicStreamer\MusicStreamer.exe --minimized",
         "Enabled": True, "Source": "HKCU Run"},
        {"Name": "GameLauncher", "Command": r"D:\Games\GameLauncher\launcher.exe -silent",
         "Enabled": True, "Source": "HKLM Run"},
        {"Name": "OneDrive", "Command": r"C:\Program Files\Microsoft OneDrive\OneDrive.exe /background",
         "Enabled": True, "Source": "HKCU Run"},
        {"Name": "SecurityHealth", "Command": r"C:\Windows\System32\SecurityHealthSystray.exe",
         "Enabled": True, "Source": "HKLM Run"},
        {"Name": "OldUpdater", "Command": r"C:\Users\demo\AppData\Local\OldUpdater\updater.exe",
         "Enabled": False, "Source": "HKCU Run"},
    ], indent=2), encoding="utf-8")

    config_path = out / "wintune.json"
    config_path.write_text(json.dumps({
        "startup": {"disable": ["*GameLauncher*"],
                    "keep": ["SecurityHealth*", "OneDrive"]},
        "power": {"plan": "balanced", "fastStartup": False},
        "memory": {"ensureCompression": True, "edgeNoBackground": True,
                   "alertAppMB": 2500},
        "gaming": {"disableGameBarCapture": True, "gameMode": True},
        "gameMode": {"closeApps": ["ChatApp"], "reopenApps": ["ChatApp"],
                     "powerPlan": ""},
        "boot": {"targetSec": 60, "compareWithLast": 10,
                 "regressionPercent": 30, "regressionMinSec": 15,
                 "trackerDelayMinutes": 6},
        "drift": {"checkDelayMinutes": 15},
        "delayedLaunch": {"delayMinutes": 3, "gapSeconds": 20, "apps": []},
        "maintenance": {"tempOlderThanDays": 7},
        "health": {"driverMaxAgeYears": 2, "biosMaxAgeYears": 2,
                   "minFreePercent": 15, "maxUptimeDays": 7},
        "apps": {"install": []},
        "safety": {"createRestorePoint": True},
        "network": {"enabled": True, "probeCount": 100,
                    "probeIntervalSec": 0.2, "bufferbloatTest": True,
                    "dnsBenchmark": True,
                    "endpoints": ["valorant-mumbai=<from net graph>"]},
    }, indent=2), encoding="utf-8")

    return {"boots": boots_path, "memory": memory_path,
            "startup": startup_path, "config": config_path}
