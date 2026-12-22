"""Dashboard v2: one self-contained, offline HTML file.

Improvements over lib/Dashboard.ps1:
* verdict first — the change-point and top recommendations lead, charts
  support them (the current dashboard shows data and leaves the thinking
  to the reader);
* boot chart shows the robust baseline band (median +/- sigma) and marks
  regression boots and the change-point, instead of only a fixed target;
* memory trend chart (the data is already collected hourly but never
  charted);
* responsive (no 420px minimum columns), light/dark via prefers-color-scheme,
  print-friendly, and no computer name in the title so it is shareable;
* pure string building from already-computed analysis, so it renders in
  milliseconds and can be unit-tested — unlike the current dashboard,
  which re-runs health+gaming checks (20-40s) on every view.
"""
from __future__ import annotations

import html

from .stats import ewma


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


def _boot_chart(boots: list[dict], summary: dict, target: float = 60) -> str:
    if not boots:
        return '<p class="muted">No boots recorded yet.</p>'
    w, h, left, bottom, top = 920, 280, 44, 244, 16
    totals = [b["TotalSec"] for b in boots]
    ymax = max(max(totals), target) * 1.15
    n = len(boots)
    bw = max(3.0, (w - left - 12) / n)
    scale = (bottom - top) / ymax

    def y(sec: float) -> float:
        return bottom - sec * scale

    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" '
             f'aria-label="Boot time for the last {n} boots">']
    # baseline band: median +/- robust sigma
    med, sigma = summary.get("median_sec"), summary.get("robust_sigma_sec")
    if med and sigma:
        parts.append(
            f'<rect x="{left}" y="{y(med + sigma):.0f}" width="{w - left - 12}" '
            f'height="{max(2, 2 * sigma * scale):.0f}" class="band"/>'
            f'<line x1="{left}" x2="{w - 12}" y1="{y(med):.0f}" y2="{y(med):.0f}" '
            f'class="median"/><text x="{w - 10}" y="{y(med) - 4:.0f}" '
            f'class="axis" text-anchor="end">usual {med:.0f}s</text>')
    for sec in (0, 30, 60, 90, 120, 180):
        if sec <= ymax:
            parts.append(
                f'<line x1="{left}" x2="{w - 12}" y1="{y(sec):.0f}" '
                f'y2="{y(sec):.0f}" class="grid"/>'
                f'<text x="6" y="{y(sec) + 4:.0f}" class="axis">{sec}s</text>')
    parts.append(
        f'<line x1="{left}" x2="{w - 12}" y1="{y(target):.0f}" '
        f'y2="{y(target):.0f}" class="target"/>'
        f'<text x="{left + 4}" y="{y(target) - 4:.0f}" class="axis">'
        f'target {target:.0f}s</text>')

    verdicts = {v["index"]: v for v in summary.get("verdicts", [])}
    # verdict indices are over the full history; boots here may be a tail.
    offset = summary.get("boot_count", n) - n
    for i, b in enumerate(boots):
        x = left + i * bw + 1
        main_h = b["MainPathSec"] * scale
        post_h = b["PostBootSec"] * scale
        label = verdicts.get(offset + i, {}).get("label", "")
        cls = "bar regression" if label == "regression" else \
              "bar slow" if label == "slow" else "bar"
        tip = _esc(f"{b['Time'][:16].replace('T', ' ')}: {b['TotalSec']:.0f}s "
                   f"(desktop {b['MainPathSec']:.0f}s + after login "
                   f"{b['PostBootSec']:.0f}s) {b.get('Culprits', '')}")
        parts.append(
            f'<g><title>{tip}</title>'
            f'<rect x="{x:.0f}" y="{y(b["MainPathSec"]):.0f}" '
            f'width="{max(2, bw - 2):.0f}" height="{main_h:.0f}" class="{cls} main"/>'
            f'<rect x="{x:.0f}" y="{y(b["MainPathSec"] + b["PostBootSec"]):.0f}" '
            f'width="{max(2, bw - 2):.0f}" height="{post_h:.0f}" class="{cls} post"/></g>')
    # EWMA trend line
    trend = ewma(totals)
    points = " ".join(f"{left + i * bw + bw / 2:.0f},{y(v):.0f}"
                      for i, v in enumerate(trend))
    parts.append(f'<polyline points="{points}" class="trend"/>')
    cp = summary.get("change_point")
    if cp and offset <= cp["index"] < offset + n:
        x = left + (cp["index"] - offset) * bw
        parts.append(
            f'<line x1="{x:.0f}" x2="{x:.0f}" y1="{top}" y2="{bottom}" '
            f'class="changepoint"/><text x="{x + 4:.0f}" y="{top + 10}" '
            f'class="axis">shift {cp["shift_sec"]:+.0f}s</text>')
    parts.append("</svg>")
    return "".join(parts)


def _memory_chart(rows: list[dict]) -> str:
    total = [(r["Time"], r["RamMB"] / 1024) for r in rows if r["App"] == "_InUse"]
    if len(total) < 2:
        return '<p class="muted">Not enough memory samples yet.</p>'
    # stride-sample to at most 160 points
    if len(total) > 160:
        step = len(total) / 160
        total = [total[int(i * step)] for i in range(160)]
    w, h, left, bottom, top = 920, 200, 44, 168, 14
    ymax = max(max(v for _, v in total), 0.1) * 1.15
    scale = (bottom - top) / ymax
    pts = " ".join(
        f"{left + i * (w - left - 12) / (len(total) - 1):.0f},"
        f"{bottom - v * scale:.0f}" for i, (_, v) in enumerate(total))
    area = f"{left},{bottom} {pts} {w - 12},{bottom}"
    return (f'<svg viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="RAM in use over time">'
            f'<polygon points="{area}" class="mem-area"/>'
            f'<polyline points="{pts}" class="mem-line"/>'
            f'<text x="6" y="{bottom - ymax / 1.15 * scale + 4:.0f}" '
            f'class="axis">{ymax / 1.15:.0f} GB</text>'
            f'<text x="{left}" y="{h - 8}" class="axis">'
            f'{_esc(total[0][0][:10])}</text>'
            f'<text x="{w - 12}" y="{h - 8}" class="axis" text-anchor="end">'
            f'{_esc(total[-1][0][:10])}</text></svg>')


_CSS = """
:root{--bg:#f6f7f9;--panel:#fff;--line:#dde2ea;--text:#161a20;--muted:#5d6878;
--main:#3b7bff;--post:#f09a2e;--ok:#1d9e6c;--warn:#b8860b;--bad:#d64545;--band:#3b7bff22}
@media(prefers-color-scheme:dark){:root{--bg:#0f1216;--panel:#171b21;--line:#262c35;
--text:#e6e9ee;--muted:#8a94a3;--band:#4c8dff2a}}
*{box-sizing:border-box}body{margin:0;font:14px/1.55 "Segoe UI",system-ui,sans-serif;
background:var(--bg);color:var(--text)}
header{padding:24px clamp(16px,4vw,36px) 4px}h1{margin:0;font-size:22px}
h2{font-size:13px;margin:0 0 12px;color:var(--muted);text-transform:uppercase;letter-spacing:.8px}
main{padding:14px clamp(16px,4vw,36px) 40px;display:grid;gap:16px;
grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr))}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.wide{grid-column:1/-1}.muted{color:var(--muted)}
.kpis{display:flex;gap:28px;flex-wrap:wrap}.kpi b{display:block;font-size:26px}
.kpi span{color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse}td,th{padding:6px 8px;border-top:1px solid var(--line);
text-align:left;vertical-align:top}.num{text-align:right;font-variant-numeric:tabular-nums}
svg{width:100%;height:auto}.grid{stroke:var(--line)}.axis{fill:var(--muted);font-size:11px}
.band{fill:var(--band)}.median{stroke:var(--main);stroke-dasharray:2 3}
.target{stroke:var(--ok);stroke-dasharray:5 4}.trend{fill:none;stroke:var(--text);
stroke-width:1.6;opacity:.55}.changepoint{stroke:var(--bad);stroke-dasharray:3 3}
.bar.main{fill:var(--main)}.bar.post{fill:var(--post);opacity:.85}
.bar.regression.main,.bar.regression.post{fill:var(--bad)}
.bar.slow.post{fill:var(--warn)}
.mem-area{fill:var(--band)}.mem-line{fill:none;stroke:var(--main);stroke-width:1.8}
.rec{border-top:1px solid var(--line);padding:10px 0}.rec:first-of-type{border-top:0}
.pill{font-size:11px;font-weight:700;padding:1px 8px;border-radius:10px;
border:1px solid var(--line);color:var(--muted)}
.verdict{font-size:16px;font-weight:600}
@media print{:root{--bg:#fff;--panel:#fff;--text:#161a20;--muted:#444}body{background:#fff;color:#161a20}section{break-inside:avoid}}
"""


def render_dashboard(boots: list[dict], boot_summary: dict,
                     memory_rows: list[dict], memory_trends: list[dict],
                     recommendations: list, target_sec: float = 60,
                     generated: str = "") -> str:
    tail = boots[-45:]
    cp = boot_summary.get("change_point")
    verdict = (cp["verdict"] if cp else
               (f"Boots are stable: median {boot_summary.get('median_sec')}s "
                f"over {boot_summary.get('boot_count')} boots."
                if boot_summary.get('median_sec') is not None
                else "No boot history recorded yet."))
    labels = boot_summary.get("labels", {})
    kpis = [
        (f"{boot_summary.get('recent_median_sec', '-')}s", "median, last 5 boots"),
        (f"{boot_summary.get('median_sec', '-')}s", "median, all boots"),
        (str(labels.get("regression", 0)), "regression boots"),
        (str(labels.get("slow", 0)), "slow boots"),
        (str(boot_summary.get("boot_count", 0)), "boots recorded"),
    ]
    kpi_html = "".join(f'<div class="kpi"><b>{_esc(v)}</b><span>{_esc(k)}</span></div>'
                       for v, k in kpis)
    culprit_rows = "".join(
        f'<tr><td>{_esc(c["name"])}</td><td class="num">{c["appearances"]}</td>'
        f'<td class="num">+{c["median_degraded_sec"]:.0f}s</td>'
        f'<td class="muted">{_esc(c["explanation"])}</td></tr>'
        for c in boot_summary.get("culprits", [])[:8])
    mem_rows = "".join(
        f'<tr><td>{_esc(t["app"])}</td><td class="num">{t["recent_median_mb"]} MB</td>'
        f'<td class="num">{t["peak_mb"]} MB</td>'
        f'<td class="num">{t["slope_mb_per_day"]:+.0f} MB/day</td>'
        f'<td class="muted">{_esc(t["verdict"])}</td></tr>'
        for t in memory_trends if t["app"] != "_InUse")
    rec_html = "".join(
        f'<div class="rec"><b>{_esc(r.title)}</b> '
        f'<span class="pill">{_esc(r.confidence)} confidence</span>'
        f'<div>{_esc(r.action)}</div>'
        f'<div class="muted">Evidence: {_esc(r.evidence)}</div></div>'
        for r in recommendations) or '<p class="muted">Nothing to suggest. Measured state looks healthy.</p>'

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WinTune dashboard</title><style>{_CSS}</style></head><body>
<header><h1>WinTune</h1>
<div class="muted">Generated {_esc(generated)} &middot; offline report, no data leaves this file</div>
<p class="verdict">{_esc(verdict)}</p></header>
<main>
<section class="wide"><div class="kpis">{kpi_html}</div></section>
<section class="wide"><h2>Boot time (blue: until desktop, orange: after login, red: regression)</h2>
{_boot_chart(tail, boot_summary, target_sec)}</section>
<section><h2>Top boot culprits (ranked by evidence)</h2>
<table><tr><th>Culprit</th><th class="num">Seen</th><th class="num">Typical</th><th>Why it ranks here</th></tr>
{culprit_rows}</table>
<p class="muted">Windows degradation times overlap (parallel work), so they rank culprits; they are not seconds you would save.</p></section>
<section><h2>Recommendations (nothing applied automatically)</h2>{rec_html}</section>
<section class="wide"><h2>RAM in use</h2>{_memory_chart(memory_rows)}</section>
<section class="wide"><h2>Memory by app (trend, not snapshot)</h2>
<table><tr><th>App</th><th class="num">Recent median</th><th class="num">Peak</th><th class="num">Trend</th><th>Verdict</th></tr>
{mem_rows}</table></section>
</main></body></html>"""
