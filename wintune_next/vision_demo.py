"""Synthetic demo for the wider vision: declarative + budgets + bundle
+ benchmark + idle audit, with a planted story.

Story: a machine drifted from desired state (extra startup apps, DNS
changed, power plan wrong, one protected-path attempt in desired state
that must be refused), budgets breached on boot/jitter/idle RAM with
culprits, an idle footprint with real bloat candidates next to an
honest essential floor, and a benchmark where SQM+Ethernet genuinely
helps network metrics while a placebo tweak stays within noise.
All names/numbers invented.
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

from .benchmark import PROTOCOL, compare_benchmarks
from .budgets import budget_report
from .bundle import build_bundle, diff_bundles, import_plan, validate_bundle
from .declarative import apply_plan, drift, plan, undo, verify
from .idle import audit_idle


def synthetic_state() -> tuple[dict, dict]:
    desired = {
        "power": {"plan": "balanced", "fastStartup": False},
        "startup": {"disable": ["*ChatApp*", "*MusicStreamer*"],
                    "keep": ["SecurityHealth*", "OneDrive"]},
        "network": {"dns": ["1.1.1.1", "9.9.9.9"], "profile": "Private",
                    "endpoints": ["valorant-mumbai=<from net graph>"]},
        "gaming": {"gameMode": True, "disableGameBarCapture": True},
        # Must be refused by the engine, however it got into the config:
        "defender": {"disable": True},
    }
    current = {
        "power": {"plan": "high-performance", "fastStartup": True},
        "startup": {"disable": ["*ChatApp*"],
                    "keep": ["SecurityHealth*", "OneDrive"]},
        "network": {"dns": ["192.168.1.1"], "profile": "Public",
                    "endpoints": ["valorant-mumbai=<from net graph>"]},
        "gaming": {"gameMode": True, "disableGameBarCapture": False},
        "defender": {"disable": False},
        "unmanaged": {"leave": "me alone"},
    }
    return desired, current


def synthetic_budget_series(seed: int = 11) -> dict:
    rng = random.Random(seed)
    start = datetime(2026, 11, 20)
    def series(days, fn):
        return [{"time": (start + timedelta(days=d)).isoformat(),
                 **fn(d)} for d in range(days)]
    return {
        "boot_sec": series(30, lambda d: {
            "value": rng.gauss(72 if d >= 18 else 52, 4),
            "culprit": "ChatApp" if d >= 18 else None}),
        "idle_ram_mb": series(14, lambda d: {
            "value": rng.gauss(7900, 250), "culprit": "Browser"}),
        "idle_cpu_pct": series(14, lambda d: {"value": abs(rng.gauss(1.6, 0.7))}),
        "startup_enabled": series(14, lambda d: {"value": 11}),
        "game_median_ms": series(14, lambda d: {"value": rng.gauss(21, 2)}),
        "game_jitter_ms": series(14, lambda d: {
            "value": abs(rng.gauss(9, 3)), "culprit": "Wi-Fi retransmissions"}),
        "game_loss_pct": series(14, lambda d: {"value": abs(rng.gauss(0.05, 0.05))}),
        "bufferbloat_delta_p95_ms": series(7, lambda d: {
            "value": rng.gauss(120, 30), "culprit": "GameUpdater upload"}),
        "dpc_p99_us": series(7, lambda d: {"value": rng.gauss(420, 90)}),
    }


def synthetic_idle_processes() -> list[dict]:
    return [
        {"name": "MsMpEng (Defender)", "ram_mb": 340, "cpu_pct": 0.4,
         "publisher": "Microsoft"},
        {"name": "svchost (services)", "ram_mb": 1450, "cpu_pct": 0.8,
         "publisher": "Microsoft"},
        {"name": "explorer", "ram_mb": 280, "cpu_pct": 0.2,
         "publisher": "Microsoft"},
        {"name": "SearchIndexer", "ram_mb": 190, "cpu_pct": 0.3,
         "publisher": "Microsoft"},
        {"name": "Discord", "ram_mb": 620, "cpu_pct": 0.5},
        {"name": "Spotify", "ram_mb": 480, "cpu_pct": 0.3},
        {"name": "Steam", "ram_mb": 390, "cpu_pct": 0.2},
        {"name": "OneDrive", "ram_mb": 210, "cpu_pct": 0.1},
        {"name": "ChatAppUpdater", "ram_mb": 180, "cpu_pct": 0.9},
        {"name": "MusicStreamerHelper", "ram_mb": 140, "cpu_pct": 0.6},
        {"name": "Adobe Genuine Software Integrity", "ram_mb": 95, "cpu_pct": 0.2},
        {"name": "MysteryProcess", "ram_mb": 260, "cpu_pct": 1.4},
        {"name": "WallpaperEngine", "ram_mb": 300, "cpu_pct": 1.1},
    ]


def run_vision_demo(out_dir: str | Path) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    desired, current = synthetic_state()

    the_plan = plan(desired, current)
    applied_state, journal = apply_plan(current, the_plan)
    verify_problems = verify(desired, applied_state)
    replan = plan(desired, applied_state)
    undone_state, undo_problems = undo(applied_state, journal)
    # Crash simulation: journal-first rollback must restore original.
    crashed_state, crash_journal = apply_plan(current, the_plan, fail_at=2)

    budgets = budget_report(synthetic_budget_series())
    idle = audit_idle(synthetic_idle_processes())

    bundle = build_bundle(
        config={"startup": {"disable": ["*ChatApp*"], "keep": ["OneDrive"]},
                "power": {"plan": "balanced", "fastStartup": False},
                "network": {"enabled": True, "probeCount": 100,
                            "endpoints": ["valorant-mumbai=<from net graph>"]},
                "apps": {"install": ["Microsoft.PowerToys", "Git.Git",
                                     "Valve.Steam", "Discord.Discord"]}},
        apps=["Microsoft.PowerToys", "Git.Git", "Valve.Steam",
              "Discord.Discord", "Spotify.Spotify"],
        settings={"gaming": {"gameMode": True},
                  "network": {"dns": ["1.1.1.1", "9.9.9.9"]}},
        name="ayan-legion")
    bundle_v2 = json.loads(json.dumps(bundle))
    bundle_v2["apps"].append("Microsoft.VisualStudioCode")
    bundle_v2["settings"]["network"]["dns"] = ["9.9.9.9", "1.1.1.1"]

    rng = random.Random(3)
    bench = compare_benchmarks(
        before={
            "boot_sec": [rng.gauss(72, 4) for _ in range(10)],
            "game_jitter_ms": [abs(rng.gauss(11, 3)) for _ in range(120)],
            "game_median_ms": [rng.gauss(24, 3) for _ in range(120)],
            "idle_ram_mb": [rng.gauss(7900, 200) for _ in range(10)],
        },
        after={  # SQM + Ethernet + startup delay; placebo would be noise
            "boot_sec": [rng.gauss(54, 3) for _ in range(10)],
            "game_jitter_ms": [abs(rng.gauss(2.5, 1)) for _ in range(120)],
            "game_median_ms": [rng.gauss(21, 2) for _ in range(120)],
            "idle_ram_mb": [rng.gauss(7050, 180) for _ in range(10)],
        })

    report = {
        "declarative": {
            "plan": the_plan.render(),
            "changes": len(the_plan.changes),
            "refused_protected": [a.path for a in the_plan.refused],
            "verify_after_apply": verify_problems,
            "idempotent_replan_changes": len(replan.changes),
            "undo_problems": undo_problems,
            "undo_restores_original": undone_state == current,
            "crash_rollback_restores_original": crashed_state == current,
            "crash_journal_status": crash_journal.status,
            "drift_before_apply": drift(desired, current),
        },
        "budgets": budgets,
        "idle": idle,
        "bundle": {
            "valid": validate_bundle(bundle) == [],
            "problems": validate_bundle(bundle),
            "diff_to_v2": diff_bundles(bundle, bundle_v2),
            "import_plan_fresh_machine": import_plan(
                bundle, current_state={},
                installed_apps=["Git.Git"]),
        },
        "benchmark": bench,
        "benchmark_protocol": PROTOCOL,
    }
    (out / "vision-report.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out / "bundle.json").write_text(
        json.dumps(bundle, indent=2), encoding="utf-8")
    summary = [
        "# WinTune Next vision demo (synthetic)",
        "",
        "## Declarative plan", "```", the_plan.render(), "```",
        f"Verify after apply: {verify_problems or 'clean'}; "
        f"idempotent re-plan changes: {len(replan.changes)}; "
        f"undo restores original: {undone_state == current}; "
        f"crash rollback restores original: {crashed_state == current}.",
        "", "## Budgets", f"Score: {budgets['score']}",
        *[f"- {b['verdict']}" for b in budgets["budgets"]
          if b["status"] != "no-data"],
        "", "## Idle footprint", idle["verdict"],
        "", "## Bundle",
        f"Valid: {report['bundle']['valid']}; diff to v2: "
        f"{report['bundle']['diff_to_v2']}",
        "", "## Benchmark", bench["overall"],
        *[f"- {m}: {r['verdict']} (median diff {r['median_diff']} {r['unit']})"
          for m, r in bench["metrics"].items()],
    ]
    (out / "VISION-DEMO.md").write_text("\n".join(summary) + "\n",
                                        encoding="utf-8")
    return report
