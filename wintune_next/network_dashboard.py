"""Standalone network dashboard HTML (offline, no external assets).

Verdict-first like dashboard v2: the diagnosis and ranked fixes lead,
charts support them. One self-contained file anyone can open or share
(after redaction -- SSIDs/IPs are not rendered here by design).
"""
from __future__ import annotations

import html
from statistics import median

from .network import MYTHS, _parse_time


def _esc(value) -> str:
    return html.escape(str(value if value is not None else "-"))


def _session_chart(samples: list[dict], endpoint: str) -> str:
    """SVG: per-session median + p95-ish max band for one endpoint."""
    buckets: dict[str, list[float]] = {}
    for s in samples:
        if s["endpoint"] != endpoint or s.get("rtt_ms") is None:
            continue
        t = _parse_time(s.get("time"))
        if t is None:
            continue
        key = f"{t.date().isoformat()} {'eve' if t.hour >= 19 else 'day'} {s['load']}"
        buckets.setdefault(key, []).append(s["rtt_ms"])
    keys = sorted(buckets)
    if not keys:
        return "<p>No timed samples for chart.</p>"
    medians = [median(buckets[k]) for k in keys]
    p95s = [sorted(buckets[k])[int(0.95 * (len(buckets[k]) - 1))]
            for k in keys]
    width, height, pad = 860, 240, 36
    ymax = max(p95s) * 1.15 or 1
    def x(i): return pad + i * (width - 2 * pad) / max(len(keys) - 1, 1)
    def y(v): return height - pad - (v / ymax) * (height - 2 * pad)
    band = " ".join(f"{x(i):.0f},{y(v):.0f}" for i, v in enumerate(p95s))
    band += " " + " ".join(f"{x(i):.0f},{y(medians[i]):.0f}"
                            for i in reversed(range(len(keys))))
    line = " ".join(f"{x(i):.0f},{y(v):.0f}" for i, v in enumerate(medians))
    return f"""<svg viewBox="0 0 {width} {height}" role="img"
      aria-label="Session latency for {_esc(endpoint)}">
      <polygon points="{band}" fill="rgba(230,126,34,.25)"/>
      <polyline points="{line}" fill="none" stroke="#e67e22" stroke-width="2"/>
      <text x="{pad}" y="18" fill="currentColor" font-size="13">
        {_esc(endpoint)} session median (line) to p95 (band), ms</text>
      <text x="{pad}" y="{height - 8}" fill="currentColor" font-size="11">
        {_esc(keys[0])} .. {_esc(keys[-1])} (day/evening, idle/loaded)</text>
    </svg>"""


def render_network_dashboard(analysis: dict, samples: list[dict],
                             generated: str = "") -> str:
    endpoints = analysis.get("endpoints", {})
    game_ep = next((k for k in endpoints if "valorant" in k or "cs2" in k),
                   next(iter(endpoints), "gateway"))
    rows = []
    for name, data in sorted(endpoints.items()):
        a = data["all"]
        rows.append(
            f"<tr><td>{_esc(name)}</td><td>{a['samples']}</td>"
            f"<td>{_esc(a['median_ms'])}</td><td>{_esc(a['p95_ms'])}</td>"
            f"<td>{_esc(a['jitter_ms'])}</td><td>{a['loss_pct']}%</td>"
            f"<td><strong>{a['grade']}</strong></td></tr>")
    bloat = (analysis.get("bufferbloat") or {}).get("worst") or {}
    recs = []
    for i, r in enumerate(analysis.get("recommendations", []), 1):
        recs.append(f"""<li><strong>{i}. {_esc(r['title'])}</strong>
          <span class="conf">[{_esc(r['confidence'])} confidence]</span>
          <div>{_esc(r['action'])}</div>
          <div class="ev">Evidence: {_esc(r['evidence'])}</div>
          <div class="ev">CS2/Valorant impact: {_esc(r['expected_impact'])}</div>
          <div class="ev">Risk: {_esc(r['risk'])}; {_esc(r['reversibility'])}</div></li>""")
    myths = "".join(
        f"<li><strong>{_esc(m['claim'])}</strong> -- {_esc(m['verdict'])}. "
        f"{_esc(m['why'])} <em>Instead:</em> {_esc(m['instead'])}</li>"
        for m in MYTHS[:6])
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WinTune Next - network diagnosis</title>
<style>
 body{{font-family:system-ui,sans-serif;margin:2rem auto;max-width:920px;
   padding:0 1rem;line-height:1.5;color:#1a1a1a;background:#fff}}
 @media (prefers-color-scheme:dark){{body{{color:#eee;background:#141414}}}}
 table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #8884;
   padding:.35rem .5rem;text-align:left}}
 .verdict{{font-size:1.25rem;font-weight:650}}
 .ev{{opacity:.85;font-size:.92em}} .conf{{opacity:.7}}
 li{{margin-bottom:1rem}} svg{{width:100%;height:auto}}
</style></head><body>
<h1>Network diagnosis</h1>
<p class="verdict">{_esc(analysis.get('verdict'))}</p>
<p>{analysis.get('sample_count', 0)} probe samples. Grades weight jitter
and loss over headline ping, because that is what CS2/Valorant feel.
Generated {_esc(generated)}.</p>
<h2>Endpoints</h2>
<table><tr><th>Endpoint</th><th>n</th><th>Median ms</th><th>p95 ms</th>
<th>Jitter ms</th><th>Loss</th><th>Grade</th></tr>{''.join(rows)}</table>
<h2>Bufferbloat</h2>
<p>{('Worst: ' + _esc(bloat.get('endpoint')) + ' grade <strong>' +
     _esc(bloat.get('grade')) + '</strong>, +' +
     _esc(bloat.get('delta_p95_ms')) + ' ms p95 under load.')
    if bloat else 'No idle-vs-loaded comparison available (need >=10 each).'}</p>
{_session_chart(samples, game_ep)}
<h2>Ranked fixes</h2>
<ol>{''.join(recs) or '<li>No recommendations: probes look healthy.</li>'}</ol>
<h2>Placebos we will not sell you</h2>
<ul>{myths}</ul>
<p>Full list and reasoning: NETWORK.md. Everything here is read-only
advice; changes go through dry-run, journal, apply, undo.</p>
</body></html>"""
