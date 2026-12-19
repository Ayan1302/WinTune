"""Robust boot-history statistics.

Replaces WinTune's fixed "30% and 15s over the median of the last 10" rule
(lib/Boot.ps1 Invoke-WTBootTrack) with statistics that adapt to how noisy
*this* machine's boots actually are:

* median + MAD (median absolute deviation) instead of mean/SD, so one
  Windows-Update boot doesn't poison the baseline;
* a modified z-score per boot against a *prior-only* window, so a boot is
  judged against what came before it, never against itself or the future;
* a change-point scan that finds the single most likely moment the boot
  time level shifted (e.g. "boots got ~18s slower from 3 Dec"), which is
  the question a user actually asks;
* culprit scoring that aggregates the "Name +12.3s" strings WinTune already
  stores, weighted by how often a culprit appears on slow boots vs fast
  ones, instead of just listing the top 4 per boot.

Everything is pure stdlib and deterministic. No function here mutates input.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from statistics import median

# 0.6745 makes MAD a consistent estimator of the standard deviation for
# normally distributed data, so modified z-scores are comparable to z-scores.
_MAD_TO_SD = 0.6745


def mad(values: list[float], centre: float | None = None) -> float:
    """Median absolute deviation. Returns 0.0 for empty/singleton input."""
    if len(values) < 2:
        return 0.0
    c = median(values) if centre is None else centre
    return median([abs(v - c) for v in values])


def robust_sigma(values: list[float]) -> float:
    """MAD scaled to a sigma-like spread, with a floor.

    The floor matters: very consistent boots give MAD ~= 0, which would make
    a trivial +3s boot look like a 10-sigma event. We never claim a spread
    tighter than 2s or 3% of the median, whichever is larger.
    """
    if not values:
        return 0.0
    med = median(values)
    sigma = mad(values, med) / _MAD_TO_SD if mad(values, med) else 0.0
    return max(sigma, 2.0, 0.03 * med)


def modified_z(value: float, reference: list[float]) -> float:
    """How unusual `value` is vs `reference`, in robust sigmas."""
    if not reference:
        return 0.0
    return (value - median(reference)) / robust_sigma(reference)


def ewma(values: list[float], alpha: float = 0.3) -> list[float]:
    """Exponentially weighted moving average (trend line for charts)."""
    out: list[float] = []
    current: float | None = None
    for v in values:
        current = v if current is None else alpha * v + (1 - alpha) * current
        out.append(current)
    return out


@dataclass
class ChangePoint:
    index: int            # first boot of the new regime
    before_median: float
    after_median: float
    shift_sec: float      # after - before (positive = got slower)
    strength: float       # shift in units of pooled robust sigma


def find_change_point(values: list[float], min_segment: int = 5) -> ChangePoint | None:
    """Find the single split that best separates two boot-time regimes.

    Scans every candidate split, scoring by |median shift| relative to the
    pooled robust spread. Median-based, so a couple of freak boots on either
    side don't manufacture a change-point. Returns None when there is not
    enough data or no split is at least ~1 sigma / 5s.
    """
    n = len(values)
    if n < 2 * min_segment:
        return None
    best: ChangePoint | None = None
    for i in range(min_segment, n - min_segment + 1):
        before, after = values[:i], values[i:]
        b_med, a_med = median(before), median(after)
        shift = a_med - b_med
        pooled = math.sqrt((robust_sigma(before) ** 2 + robust_sigma(after) ** 2) / 2)
        strength = abs(shift) / pooled if pooled else 0.0
        # Slight preference for balanced splits: a split at the very edge
        # with the same strength is weaker evidence than one in the middle.
        balance = 1.0 - abs(i - n / 2) / n * 0.2
        if best is None or strength * balance > best.strength:
            best = ChangePoint(i, b_med, a_med, shift, strength * balance)
    if best is None or best.strength < 1.0 or abs(best.shift_sec) < 5:
        return None
    return best


@dataclass
class BootVerdict:
    index: int
    total_sec: float
    baseline_median: float | None   # median of prior boots (None if too few)
    z: float                        # robust z vs prior boots
    label: str                      # normal | slow | regression | fast | insufficient-data
    reason: str


def classify_boots(
    totals: list[float],
    window: int = 14,
    min_history: int = 5,
    z_slow: float = 2.0,
    z_regression: float = 3.5,
    min_shift_sec: float = 8.0,
) -> list[BootVerdict]:
    """Label each boot against the boots before it (never itself).

    Two conditions must both hold for 'regression': statistically unusual
    (z) *and* practically meaningful (seconds). This is the fix for both
    failure modes of a fixed percentage rule: crying wolf on a fast,
    consistent machine, and staying silent on a noisy one.
    """
    verdicts: list[BootVerdict] = []
    for i, total in enumerate(totals):
        prior = totals[max(0, i - window):i]
        if len(prior) < min_history:
            verdicts.append(BootVerdict(
                i, total, median(prior) if prior else None, 0.0,
                "insufficient-data",
                f"only {len(prior)} prior boot(s); need {min_history} to judge",
            ))
            continue
        base = median(prior)
        z = modified_z(total, prior)
        shift = total - base
        if z >= z_regression and shift >= min_shift_sec:
            label = "regression"
            reason = (f"{total:.0f}s vs usual {base:.0f}s "
                      f"(+{shift:.0f}s, {z:.1f} robust sigmas)")
        elif z >= z_slow and shift >= min_shift_sec / 2:
            label = "slow"
            reason = (f"{total:.0f}s vs usual {base:.0f}s "
                      f"(+{shift:.0f}s, {z:.1f} robust sigmas)")
        elif z <= -z_slow and shift <= -min_shift_sec / 2:
            label = "fast"
            reason = f"{total:.0f}s vs usual {base:.0f}s ({shift:.0f}s)"
        else:
            label = "normal"
            reason = f"{total:.0f}s, within normal variation of {base:.0f}s"
        verdicts.append(BootVerdict(i, total, base, round(z, 2), label, reason))
    return verdicts


_CULPRIT_RE = re.compile(r"^(?P<name>.+?)\s+\+(?P<sec>[\d.]+)s$")


def parse_culprits(text: str) -> list[tuple[str, float]]:
    """Parse WinTune's stored culprit string: 'Spotify +12.3s; Discord +4.0s'."""
    out: list[tuple[str, float]] = []
    for part in (text or "").split(";"):
        m = _CULPRIT_RE.match(part.strip())
        if m:
            out.append((m.group("name").strip(), float(m.group("sec"))))
    return out


@dataclass
class CulpritScore:
    name: str
    appearances: int
    slow_appearances: int     # appearances on boots labelled slow/regression
    total_degraded_sec: float
    median_degraded_sec: float
    score: float              # ranking score, see score_culprits
    explanation: str = field(default="")


def score_culprits(boots: list[dict], verdicts: list[BootVerdict]) -> list[CulpritScore]:
    """Rank culprits by evidence, not just by one bad boot.

    Score blends three signals: how much time the culprit is blamed for
    (median, so one freak value doesn't dominate), how often it shows up,
    and whether it disproportionately appears on slow boots. A culprit that
    appears on every boot at +3s is background noise; one that appears only
    on the slow boots at +20s is the story.

    Note: Windows' DegradationTime values overlap (parallel work), so these
    seconds must never be summed into "you'd save X seconds". The score is
    for ranking and explaining, not for promising savings.
    """
    slow_idx = {v.index for v in verdicts if v.label in ("slow", "regression")}
    by_name: dict[str, list[tuple[int, float]]] = {}
    for i, boot in enumerate(boots):
        for name, sec in parse_culprits(boot.get("Culprits", "")):
            by_name.setdefault(name, []).append((i, sec))

    scores: list[CulpritScore] = []
    for name, hits in by_name.items():
        secs = [s for _, s in hits]
        slow_hits = sum(1 for i, _ in hits if i in slow_idx)
        med = median(secs)
        slow_rate = slow_hits / len(hits)
        # Frequency saturates: the 20th appearance adds little evidence.
        # Seconds are sqrt-damped and rare culprits are evidence-discounted,
        # so two freak update-day boots (+38s) cannot outrank a culprit
        # blamed on every slow boot for a month (+14s).
        freq_weight = math.log1p(len(hits))
        evidence_weight = min(1.0, len(hits) / 3)
        score = math.sqrt(med) * freq_weight * (0.5 + slow_rate) * evidence_weight
        if slow_idx and slow_hits:
            expl = (f"appears on {slow_hits} of {len(slow_idx)} slow boots "
                    f"({len(hits)} appearances overall), "
                    f"typically blamed for +{med:.0f}s")
        else:
            expl = f"appears {len(hits)}x, typically +{med:.0f}s, not tied to slow boots"
        scores.append(CulpritScore(
            name=name, appearances=len(hits), slow_appearances=slow_hits,
            total_degraded_sec=round(sum(secs), 1),
            median_degraded_sec=round(med, 1),
            score=round(score, 2), explanation=expl,
        ))
    return sorted(scores, key=lambda c: c.score, reverse=True)


def summarise_boots(boots: list[dict]) -> dict:
    """Full boot analysis as a JSON-serialisable dict (the report core)."""
    totals = [float(b["TotalSec"]) for b in boots]
    verdicts = classify_boots(totals)
    cp = find_change_point(totals)
    recent = totals[-5:] if totals else []
    summary = {
        "boot_count": len(totals),
        "median_sec": round(median(totals), 1) if totals else None,
        "recent_median_sec": round(median(recent), 1) if recent else None,
        "robust_sigma_sec": round(robust_sigma(totals), 1) if totals else None,
        "best_sec": min(totals) if totals else None,
        "worst_sec": max(totals) if totals else None,
        "labels": {label: sum(1 for v in verdicts if v.label == label)
                   for label in ("normal", "slow", "regression", "fast",
                                 "insufficient-data")},
        "change_point": None,
        "verdicts": [vars(v) for v in verdicts],
        "culprits": [vars(c) for c in score_culprits(boots, verdicts)],
    }
    if cp is not None:
        when = boots[cp.index].get("Time", f"boot #{cp.index + 1}")
        direction = "slower" if cp.shift_sec > 0 else "faster"
        summary["change_point"] = {
            "index": cp.index,
            "from_time": when,
            "before_median_sec": round(cp.before_median, 1),
            "after_median_sec": round(cp.after_median, 1),
            "shift_sec": round(cp.shift_sec, 1),
            "strength_sigma": round(cp.strength, 2),
            "verdict": (f"Boots got ~{abs(cp.shift_sec):.0f}s {direction} from "
                        f"{when} (median {cp.before_median:.0f}s -> "
                        f"{cp.after_median:.0f}s)."),
        }
    return summary
