"""Build a pre-loaded results dashboard (WinTune-Results.html).

The one-click launcher (WinTune.bat -> WinTune.ps1) runs the read-only
collectors, then calls ``make-results`` here to embed the collected
result files into a copy of dashboard.html. Opening that copy shows
the user's own grades/charts/ranked fixes immediately -- no manual
drag-and-drop. Manual drop still works on both files.

Safety: embedding is pure text substitution of JSON-encoded file
contents. ``</script>`` and HTML comment sequences inside results
(paths, app names) are escaped so embedded data can never break out
of the script block or execute. Nothing is uploaded anywhere; the
generated file contains the user's machine details, so it must be
treated like the results files themselves (review before sharing).
"""
from __future__ import annotations

import json
from pathlib import Path

PLACEHOLDER = "/*__WINTUNE_EMBEDDED__*/null"


def escape_for_script(json_text: str) -> str:
    """Make JSON safe to inline inside an HTML <script> block."""
    return (
        json_text.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_results_dashboard(dashboard_html: str,
                            files: list[tuple[str, str]],
                            history: dict | None = None) -> str:
    """Return dashboard HTML with ``files`` [(name, text)] embedded.

    ``history`` is the redacted local-history copy (grades/metrics
    only, see history.embedded_history) so the dashboard can show
    trend/drift/monthly views. It is already fingerprint-free.
    """
    if PLACEHOLDER not in dashboard_html:
        raise ValueError(
            "dashboard.html has no embedded-data placeholder; "
            "update WinTune (git pull / fresh ZIP) and re-run.")
    payload = {
        "generated_by": "WinTune one-click launcher",
        "files": [{"name": name, "text": text.lstrip("\ufeff")}
                      for name, text in files],
        "history": history,
    }
    encoded = escape_for_script(json.dumps(payload, ensure_ascii=False))
    return dashboard_html.replace(PLACEHOLDER, encoded, 1)


def collect_embedded_files(paths: list[str | Path]) -> list[tuple[str, str]]:
    """Read result files as (basename, text), skipping missing ones."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in paths:
        path = Path(raw)
        if not path.is_file() or path.name in seen:
            continue
        seen.add(path.name)
        out.append((path.name,
                    # utf-8-sig: PowerShell 5.1 Set-Content -Encoding UTF8
                    # writes a BOM; JSON.parse() in the dashboard
                    # rejects a leading BOM, so strip it here.
                    path.read_text(encoding="utf-8-sig", errors="replace")))
    return out
