"""Benchmark harness analysis: repeatable before/after, noise handled.

Protocol (the part most "optimizers" skip):
* Same machine state except the one change; same power plan, plugged
  in, same background load, same time-of-day where it matters.
* Multiple runs per side (>=7 boots/launches, >=100 network probes);
  report median + p95 + spread, never the single best run.
* Interleave ABAB when the change is toggleable; when it isn't
  (fresh install), collect before-data over several days first.
* Verdict via the same bootstrap logic as network A/B, per metric,
  with a practical-significance floor. "Within noise" is a result.
* Frame-time/latency in game: capture with CapFrameX/PresentMon or
  in-game graphs, export CSV, analyse frame-time p95/p99 (not average
  FPS, which hides stutter). This module analyses exported numbers;
  it does not inject into games or anti-cheat territory.
"""
from __future__ import annotations

from statistics import median, pstdev

from .network import compare_ab
from .network import percentile

# metric -> (unit, practical floor, lower_is_better)
METRICS = {
    "boot_sec": ("s", 3.0, True),
    "app_launch_sec": ("s", 0.3, True),
    "idle_ram_mb": ("MB", 200, True),
    "idle_cpu_pct": ("%", 0.5, True),
    "game_median_ms": ("ms", 3.0, True),
    "game_jitter_ms": ("ms", 2.0, True),
    "frame_time_p95_ms": ("ms", 0.5, True),
    "fps_p1_low": ("fps", 3.0, False),
}


def summarise_runs(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    med = median(values)
    sd = pstdev(values) if len(values) > 1 else 0.0
    return {
        "n": len(values),
        "median": round(med, 2),
        "p95": round(percentile(values, 95), 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
        "sd": round(sd, 2),
        # Coefficient of variation: is this benchmark even repeatable?
        "cv_pct": round(100 * sd / med, 1) if med else None,
        "repeatable": (100 * sd / med < 10) if med else False,
    }


def compare_benchmarks(before: dict[str, list[float]],
                       after: dict[str, list[float]]) -> dict:
    """Per-metric verdicts + overall. Honest about noise and direction."""
    results = {}
    for metric in sorted(set(before) | set(after)):
        unit, floor, lower_better = METRICS.get(metric, ("", 0.0, True))
        b, a = before.get(metric, []), after.get(metric, [])
        # compare_ab assumes lower-is-better; flip sign for FPS-style.
        # Boots/launches/idle: >=7 runs/side per protocol. Network and
        # frame-time: >=20 (and ideally >=100 probes). One threshold
        # for both would either fake boot verdicts or block them.
        min_n = 7 if metric in ("boot_sec", "app_launch_sec",
                                "idle_ram_mb", "idle_cpu_pct") else 20
        if lower_better:
            verdict = compare_ab(b, a, practical_ms=floor, min_samples=min_n)
        else:
            verdict = compare_ab([-v for v in b], [-v for v in a],
                                 practical_ms=floor, min_samples=min_n)
            if "median_diff_ms" in verdict:
                verdict["median_diff_ms"] = -verdict["median_diff_ms"]
        results[metric] = {
            "unit": unit,
            "before": summarise_runs(b),
            "after": summarise_runs(a),
            "verdict": verdict["verdict"],
            "median_diff": verdict.get("median_diff_ms"),
            "reason": verdict.get("reason", ""),
        }
    helped = [m for m, r in results.items() if r["verdict"] == "helped"]
    hurt = [m for m, r in results.items() if r["verdict"] == "hurt"]
    noise = [m for m, r in results.items() if r["verdict"] == "within-noise"]
    if helped and not hurt:
        overall = f"Improvement proven on: {', '.join(helped)}."
    elif hurt and not helped:
        overall = f"Regression proven on: {', '.join(hurt)}. Revert."
    elif helped and hurt:
        overall = (f"Mixed: helped {', '.join(helped)}; "
                   f"hurt {', '.join(hurt)}. Decide by what you value.")
    else:
        overall = ("No proven difference. Within noise is a result -- "
                   "do not keep the change on this evidence.")
    return {"metrics": results, "helped": helped, "hurt": hurt,
            "within_noise": noise, "overall": overall}


PROTOCOL = """\
Benchmark protocol:
1. Baseline first, over days not minutes, at the hours you care about.
2. One change. Journal it. Interleave ABAB if toggleable.
3. Boots/launches >=7 runs/side; network >=100 probes/side;
   frame-time captures >=3 matches/side, same map/mode/settings.
4. Report median + p95 + n next to every claim. Best-run screenshots
   are marketing, not measurement.
5. Keep only 'helped' verdicts. Revert 'hurt'. 'Within noise' = revert
   too, unless the change has non-performance value you can name.
"""
