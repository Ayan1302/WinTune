"""Memory trend analysis that respects time.

WinTune's Show-WTMemoryTrend compares the median of the first 3 samples
with the last 3, regardless of whether those samples span an hour or a
week, and memory.csv only ever stores the top 15 apps (so an app dropping
out looks identical to an app using 0 MB). This module instead fits a
robust slope (Theil-Sen: median of pairwise slopes) per app over actual
elapsed time, and reports growth in MB/day with the sample span, so
"leaking" means a sustained climb, not "was bigger on Friday".
"""
from __future__ import annotations

from datetime import datetime
from statistics import median


def _parse_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def theil_sen_slope(xs: list[float], ys: list[float]) -> float:
    """Median pairwise slope; robust to outliers, no distributional assumptions."""
    slopes = []
    for i in range(len(xs)):
        for j in range(i + 1, len(xs)):
            if xs[j] != xs[i]:
                slopes.append((ys[j] - ys[i]) / (xs[j] - xs[i]))
    return median(slopes) if slopes else 0.0


def analyse_memory(rows: list[dict], min_samples: int = 6,
                   leak_mb_per_day: float = 150.0) -> list[dict]:
    """Per-app trend: current level, peak, MB/day slope, leak verdict."""
    by_app: dict[str, list[tuple[datetime, float]]] = {}
    for r in rows:
        t = _parse_time(r["Time"])
        if t is not None:
            by_app.setdefault(r["App"], []).append((t, float(r["RamMB"])))

    out = []
    for app, samples in by_app.items():
        samples.sort()
        values = [v for _, v in samples]
        span_days = (samples[-1][0] - samples[0][0]).total_seconds() / 86400
        slope = 0.0
        if len(samples) >= min_samples and span_days > 0.25:
            # Cap pairwise cost on long histories: stride-sample to <=60 pts.
            pts = samples
            if len(pts) > 60:
                step = len(pts) / 60
                pts = [samples[int(i * step)] for i in range(60)]
            t0 = pts[0][0]
            xs = [(t - t0).total_seconds() / 86400 for t, _ in pts]
            slope = theil_sen_slope(xs, [v for _, v in pts])
        recent = median(values[-3:])
        growing = slope >= leak_mb_per_day and recent > 300
        out.append({
            "app": app,
            "samples": len(samples),
            "span_days": round(span_days, 2),
            "recent_median_mb": round(recent),
            "peak_mb": round(max(values)),
            "slope_mb_per_day": round(slope, 1),
            "verdict": ("growing - possible leak, restart it" if growing
                        else "stable" if len(samples) >= min_samples
                        else "not enough samples"),
        })
    return sorted(out, key=lambda a: a["recent_median_mb"], reverse=True)
