"""Performance budgets / SLOs: measured promises, tracked over time.

Instead of "your PC feels faster", WinTune holds itself to budgets:
boot p95, idle RAM/CPU, startup count, game-network jitter/loss,
bufferbloat grade, DPC latency. Each budget is evaluated over a log
window with compliance %, breach episodes, and culprit attribution
where the data carries it. Breach = alert with a reason, not a toast
that says "slow!".

Budgets are per-machine and user-tunable; defaults below are a sane
starting set for a 16 GB gaming laptop, not universal law.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median

from .network import bufferbloat_grade
from .network import percentile

# metric -> (comparator, threshold, unit, description)
# comparator: "p95<=", "median<=", "max<=", "grade<=" (bufferbloat)
DEFAULT_BUDGETS: dict[str, dict] = {
    "boot_sec": {"rule": "p95<=", "threshold": 70, "unit": "s",
                 "label": "Boot time p95"},
    "boot_median_sec": {"rule": "median<=", "threshold": 55, "unit": "s",
                        "label": "Boot time median"},
    "idle_ram_mb": {"rule": "median<=", "threshold": 7168, "unit": "MB",
                    "label": "Idle RAM (10 min after boot)"},
    "idle_cpu_pct": {"rule": "p95<=", "threshold": 3, "unit": "%",
                     "label": "Idle CPU sustained"},
    "startup_enabled": {"rule": "max<=", "threshold": 8, "unit": "entries",
                        "label": "Enabled startup entries"},
    "game_median_ms": {"rule": "median<=", "threshold": 35, "unit": "ms",
                       "label": "Game endpoint median latency"},
    "game_jitter_ms": {"rule": "p95<=", "threshold": 5, "unit": "ms",
                       "label": "Game endpoint jitter"},
    "game_loss_pct": {"rule": "max<=", "threshold": 0.1, "unit": "%",
                      "label": "Game endpoint packet loss"},
    "bufferbloat_delta_p95_ms": {"rule": "max<=", "threshold": 15,
                                 "unit": "ms",
                                 "label": "Bufferbloat (+p95 under load)"},
    "dpc_p99_us": {"rule": "p95<=", "threshold": 500, "unit": "µs",
                   "label": "DPC latency p99 (where measurable)"},
}


@dataclass
class BudgetResult:
    metric: str
    label: str
    rule: str
    threshold: float
    unit: str
    observed: float | None
    samples: int
    compliance_pct: float | None   # % of samples within threshold
    status: str                    # ok | breach | no-data
    culprits: list[str]
    verdict: str


def _observed(values: list[float], rule: str) -> float:
    if rule.startswith("p95"):
        return percentile(values, 95)
    if rule.startswith("median"):
        return median(values)
    return max(values)


def evaluate_budgets(series: dict[str, list[dict]],
                     budgets: dict | None = None) -> list[BudgetResult]:
    """Evaluate budgets over metric series.

    series: {metric: [{time, value, culprit?}, ...]}. Culprit
    attribution: names attached to breaching samples, ranked by count.
    """
    budgets = budgets or DEFAULT_BUDGETS
    results: list[BudgetResult] = []
    for metric, spec in budgets.items():
        rows = [r for r in series.get(metric, [])
                if isinstance(r.get("value"), (int, float))]
        if not rows:
            results.append(BudgetResult(
                metric, spec["label"], spec["rule"], spec["threshold"],
                spec["unit"], None, 0, None, "no-data", [],
                f"{spec['label']}: no data yet -- measure before judging."))
            continue
        values = [float(r["value"]) for r in rows]
        observed = _observed(values, spec["rule"])
        within = sum(1 for v in values if v <= spec["threshold"])
        compliance = round(100 * within / len(values), 1)
        breaching = [r for r in rows if float(r["value"]) > spec["threshold"]]
        culprit_counts: dict[str, int] = {}
        for r in breaching:
            if r.get("culprit"):
                culprit_counts[r["culprit"]] = \
                    culprit_counts.get(r["culprit"], 0) + 1
        culprits = [c for c, _ in sorted(
            culprit_counts.items(), key=lambda kv: -kv[1])[:3]]
        status = "ok" if observed <= spec["threshold"] else "breach"
        extra = ""
        if metric == "bufferbloat_delta_p95_ms":
            extra = f" (grade {bufferbloat_grade(observed)})"
        verdict = (
            f"{spec['label']}: {spec['rule'].split('<=')[0]} "
            f"{observed:.1f}{spec['unit']} vs budget "
            f"{spec['threshold']}{spec['unit']}{extra} -- "
            f"{'within budget' if status == 'ok' else 'BREACH'} "
            f"({compliance}% of {len(values)} samples inside"
            + (f"; top culprits: {', '.join(culprits)}" if culprits else "")
            + ").")
        results.append(BudgetResult(
            metric, spec["label"], spec["rule"], spec["threshold"],
            spec["unit"], round(observed, 1), len(values), compliance,
            status, culprits, verdict))
    return results


def budget_report(series: dict[str, list[dict]],
                  budgets: dict | None = None) -> dict:
    results = evaluate_budgets(series, budgets)
    measured = [r for r in results if r.status != "no-data"]
    return {
        "budgets": [vars(r) for r in results],
        "measured": len(measured),
        "breaches": [r.metric for r in measured if r.status == "breach"],
        "score": (f"{sum(1 for r in measured if r.status == 'ok')}/"
                  f"{len(measured)} budgets within SLO"
                  if measured else "no budgets measured yet"),
    }
