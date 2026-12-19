"""WinTune Next CLI. Read-only by design: it analyses and recommends,
it never changes the system. Applying remains WinTune's `apply -DryRun`
-> `apply` -> `undo` flow.

    python -m wintune_next demo
    python -m wintune_next analyze  --boots data/boots.csv
    python -m wintune_next recommend --boots ... --memory ... \
        --startup startup.json --config config/wintune.json
    python -m wintune_next validate --config config/wintune.json
    python -m wintune_next profile  --config config/wintune.json --name gaming
    python -m wintune_next report   --boots ... --memory ... --redact \
        --out report.json
    python -m wintune_next dashboard --boots ... --memory ... --out dash.html
    python -m wintune_next network-demo
    python -m wintune_next network-analyze --probes data/network-probes.csv \
        --audit data/network-audit.json --html network.html
    python -m wintune_next network-ab --before before.csv --after after.csv
    python -m wintune_next network-myths
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import config as cfgmod
from .dashboard import render_dashboard
from .io import read_boots, read_json, read_memory
from .memory import analyse_memory
from .network import (EXPERIMENT_PROTOCOL, MYTHS, analyse_network,
                      compare_ab, generate_network_demo, read_probes)
from .benchmark import PROTOCOL as BENCH_PROTOCOL, compare_benchmarks
from .budgets import budget_report
from .bundle import diff_bundles, import_plan, validate_bundle
from .declarative import drift as drift_report, plan as declarative_plan
from .idle import audit_idle
from .network_dashboard import render_network_dashboard
from .vision_demo import run_vision_demo
from .recommend import recommend
from .redact import redact_obj
from .sample import generate
from .stats import summarise_boots

SCHEMA_VERSION = 1


def _load_all(args) -> tuple[dict, list, list, list, dict]:
    boots, _ = read_boots(args.boots) if getattr(args, "boots", None) else ([], 0)
    memory, _ = read_memory(args.memory) if getattr(args, "memory", None) else ([], 0)
    startup = read_json(args.startup) if getattr(args, "startup", None) else []
    config = read_json(args.config) if getattr(args, "config", None) else {}
    return summarise_boots(boots), boots, memory, startup, config


def _full_report(args) -> dict:
    summary, boots, memory, startup, config = _load_all(args)
    trends = analyse_memory(memory)
    recs = recommend(summary, trends, startup, config)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "boot": summary,
        "memory_trends": trends,
        "recommendations": [vars(r) for r in recs],
    }
    if getattr(args, "redact", False):
        report = redact_obj(report)
        report["redacted"] = True
    return report


def _print_recommendations(recs: list[dict]) -> None:
    if not recs:
        print("No recommendations: measured state looks healthy.")
        return
    for i, r in enumerate(recs, 1):
        print(f"{i}. {r['title']}  [{r['confidence']} confidence]")
        print(f"   Do:       {r['action']}")
        print(f"   Evidence: {r['evidence']}")
        print(f"   Risk:     {r['risk']}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="wintune-next",
                                description="WinTune analytics prototype (read-only)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, *names):
        for n in names:
            sp.add_argument(f"--{n}", required=n in ("boots", "config"))

    sp = sub.add_parser("analyze", help="boot regression analytics")
    common(sp, "boots")
    sp = sub.add_parser("recommend", help="explainable recommendations")
    common(sp, "boots", "memory", "startup", "config")
    sp = sub.add_parser("validate", help="validate wintune.json")
    common(sp, "config")
    sp = sub.add_parser("profile", help="preview a named profile diff")
    common(sp, "config")
    sp.add_argument("--name", required=True, choices=sorted(cfgmod.PROFILES))
    sp = sub.add_parser("report", help="structured JSON report export")
    common(sp, "boots", "memory", "startup", "config")
    sp.add_argument("--out")
    sp.add_argument("--redact", action="store_true",
                    help="scrub usernames/paths/machine names for sharing")
    sp = sub.add_parser("dashboard", help="dashboard v2 HTML")
    common(sp, "boots", "memory", "startup", "config")
    sp.add_argument("--out", default="dashboard.html")
    sp = sub.add_parser("network-demo", help="synthetic network demo + diagnosis")
    sp.add_argument("--dir", default="demo/network")
    sp = sub.add_parser("network-analyze", help="latency/jitter/bufferbloat analysis")
    sp.add_argument("--probes", required=True)
    sp.add_argument("--audit")
    sp.add_argument("--background")
    sp.add_argument("--out")
    sp.add_argument("--html")
    sp = sub.add_parser("network-ab", help="A/B verdict from two probe files")
    sp.add_argument("--before", required=True)
    sp.add_argument("--after", required=True)
    sp.add_argument("--endpoint")
    sp = sub.add_parser("network-myths", help="placebo latency tweaks, debunked")
    sp = sub.add_parser("vision-demo", help="declarative/budgets/bundle/benchmark/idle demo")
    sp.add_argument("--dir", default="demo/vision")
    sp = sub.add_parser("plan", help="declarative plan: desired vs current JSON")
    sp.add_argument("--desired", required=True); sp.add_argument("--current", required=True)
    sp = sub.add_parser("budgets", help="SLO compliance from metric series JSON")
    sp.add_argument("--series", required=True)
    sp = sub.add_parser("bundle", help="validate/diff/import-plan a bundle")
    sp.add_argument("action", choices=["validate", "diff", "import-plan"])
    sp.add_argument("--bundle", required=True); sp.add_argument("--other")
    sp.add_argument("--current"); sp.add_argument("--installed", default="")
    sp = sub.add_parser("benchmark", help="before/after benchmark verdicts (JSON metric lists)")
    sp.add_argument("--before", required=True); sp.add_argument("--after", required=True)
    sp = sub.add_parser("idle-audit", help="idle footprint audit from process JSON")
    sp.add_argument("--processes", required=True)
    sp = sub.add_parser("demo", help="generate sample data + full demo outputs")
    sp.add_argument("--dir", default="demo")

    args = p.parse_args(argv)

    if args.cmd == "network-myths":
        for m in MYTHS:
            print(f"- {m['claim']}\n  Verdict: {m['verdict']}\n  {m['why']}\n  Instead: {m['instead']}\n")
        return 0

    if args.cmd == "network-ab":
        def rtts(path):
            samples, _ = read_probes(path)
            return [s["rtt_ms"] for s in samples
                    if s["rtt_ms"] is not None
                    and (not args.endpoint or s["endpoint"] == args.endpoint)]
        result = compare_ab(rtts(args.before), rtts(args.after))
        print(json.dumps(result, indent=2))
        print("\n" + EXPERIMENT_PROTOCOL)
        return 0

    if args.cmd in ("network-demo", "network-analyze"):
        if args.cmd == "network-demo":
            root = Path(args.dir)
            paths = generate_network_demo(root / "sample-data")
            probes, audit_p, bg_p = paths["probes"], paths["audit"], paths["background"]
            out_json, out_html = root / "network-report.json", root / "network-dashboard.html"
        else:
            probes, audit_p, bg_p = args.probes, args.audit, args.background
            out_json, out_html = args.out, args.html
        samples, skipped = read_probes(probes)
        audit = read_json(audit_p) if audit_p else {}
        background = read_json(bg_p) if bg_p else []
        analysis = analyse_network(samples, audit, background)
        print(analysis["verdict"])
        for name, data in sorted(analysis["endpoints"].items()):
            a = data["all"]
            print(f"  {name}: median {a['median_ms']} ms, p95 {a['p95_ms']} ms, "
                  f"jitter {a['jitter_ms']} ms, loss {a['loss_pct']}%, grade {a['grade']}")
        bloat = analysis["bufferbloat"]["worst"]
        if bloat:
            print(f"  bufferbloat: grade {bloat['grade']} "
                  f"(+{bloat['delta_p95_ms']} ms p95 under load, {bloat['endpoint']})")
        print("Ranked fixes:")
        for i, r in enumerate(analysis["recommendations"], 1):
            print(f"{i}. {r['title']}  [{r['confidence']} confidence]")
            print(f"   Do:       {r['action']}")
            print(f"   Evidence: {r['evidence']}")
            print(f"   Impact:   {r['expected_impact']}")
        if out_json:
            Path(out_json).parent.mkdir(parents=True, exist_ok=True)
            Path(out_json).write_text(json.dumps(analysis, indent=2), encoding="utf-8")
            print(f"Report written to {out_json} ({skipped} bad rows skipped)")
        if out_html:
            Path(out_html).parent.mkdir(parents=True, exist_ok=True)
            Path(out_html).write_text(render_network_dashboard(
                analysis, samples,
                generated=datetime.now().isoformat(timespec="seconds")),
                encoding="utf-8")
            print(f"Dashboard written to {out_html}")
        return 0

    if args.cmd == "vision-demo":
        report = run_vision_demo(args.dir)
        print(report["declarative"]["plan"])
        print(f"Budgets: {report['budgets']['score']}; "
              f"breaches: {', '.join(report['budgets']['breaches'])}")
        print(report["idle"]["verdict"])
        print(f"Benchmark: {report['benchmark']['overall']}")
        print(f"Vision demo written to {args.dir}/ (VISION-DEMO.md, vision-report.json, bundle.json)")
        return 0

    if args.cmd == "plan":
        desired, current = read_json(args.desired), read_json(args.current)
        print(declarative_plan(desired, current).render())
        print(json.dumps(drift_report(desired, current), indent=2, default=str))
        return 0

    if args.cmd == "budgets":
        report = budget_report(read_json(args.series))
        print(report["score"])
        for b in report["budgets"]:
            print(f"  [{b['status']}] {b['verdict']}")
        return 1 if report["breaches"] else 0

    if args.cmd == "bundle":
        bundle = read_json(args.bundle)
        if args.action == "validate":
            problems = validate_bundle(bundle)
            print("\n".join(problems) if problems else "Bundle OK.")
            return 1 if problems else 0
        if args.action == "diff":
            print(json.dumps(diff_bundles(bundle, read_json(args.other)),
                             indent=2, default=str))
            return 0
        current = read_json(args.current) if args.current else {}
        installed = [a for a in args.installed.split(",") if a]
        print(json.dumps(import_plan(bundle, current, installed),
                         indent=2, default=str))
        return 0

    if args.cmd == "benchmark":
        result = compare_benchmarks(read_json(args.before),
                                    read_json(args.after))
        print(result["overall"])
        for metric, r in result["metrics"].items():
            print(f"  {metric}: {r['verdict']} "
                  f"(median diff {r['median_diff']} {r['unit']}, "
                  f"n={r['before'].get('n')}/{r['after'].get('n')})")
        print("\n" + BENCH_PROTOCOL)
        return 0

    if args.cmd == "idle-audit":
        result = audit_idle(read_json(args.processes))
        print(result["verdict"])
        for f in result["findings"][:12]:
            print(f"  {f['name']}: {f['category']}, {f['ram_mb']} MB -- {f['suggestion']}")
        return 0

    if args.cmd == "demo":
        root = Path(args.dir)
        paths = generate(root / "sample-data")
        ns = argparse.Namespace(
            boots=str(paths["boots"]), memory=str(paths["memory"]),
            startup=str(paths["startup"]), config=str(paths["config"]),
            redact=True)
        report = _full_report(ns)
        (root / "report.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8")
        boots, _ = read_boots(paths["boots"])
        memory, _ = read_memory(paths["memory"])
        summary = report["boot"]
        from .recommend import Recommendation
        recs = [Recommendation(**r) for r in report["recommendations"]]
        (root / "dashboard.html").write_text(render_dashboard(
            boots, summary, memory, report["memory_trends"], recs,
            generated=report["generated"]), encoding="utf-8")
        print(summary["change_point"]["verdict"] if summary["change_point"]
              else "No boot regime shift detected.")
        _print_recommendations(report["recommendations"])
        print(f"\nDemo written to {root}/ (dashboard.html, report.json, sample-data/)")
        return 0

    if args.cmd == "validate":
        problems = cfgmod.validate_config(read_json(args.config))
        if problems:
            print("Config problems:")
            for problem in problems:
                print(f"  - {problem}")
            return 1
        print("Config OK.")
        return 0

    if args.cmd == "profile":
        cfg = read_json(args.config)
        merged = cfgmod.apply_profile(cfg, args.name)
        problems = cfgmod.validate_config(merged)
        lines = cfgmod.diff_config(cfg, merged)
        print(f"Profile '{args.name}' would change:")
        print("\n".join(f"  {line}" for line in lines) or "  (nothing)")
        if problems:
            print("Resulting config problems:")
            for problem in problems:
                print(f"  - {problem}")
            return 1
        return 0

    if args.cmd == "analyze":
        boots, skipped = read_boots(args.boots)
        summary = summarise_boots(boots)
        print(f"{summary['boot_count']} boots ({skipped} bad rows skipped), "
              f"median {summary['median_sec']}s, "
              f"recent median {summary['recent_median_sec']}s, "
              f"typical variation +/-{summary['robust_sigma_sec']}s")
        if summary["change_point"]:
            print(summary["change_point"]["verdict"])
        for v in summary["verdicts"]:
            if v["label"] in ("slow", "regression"):
                print(f"  boot #{v['index'] + 1}: {v['label']} - {v['reason']}")
        print("Top culprits:")
        for c in summary["culprits"][:5]:
            print(f"  {c['name']}: {c['explanation']}")
        return 0

    if args.cmd == "recommend":
        report = _full_report(args)
        _print_recommendations(report["recommendations"])
        return 0

    if args.cmd == "report":
        text = json.dumps(_full_report(args), indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"Report written to {args.out}"
                  + (" (redacted)" if args.redact else ""))
        else:
            print(text)
        return 0

    if args.cmd == "dashboard":
        summary, boots, memory, startup, config = _load_all(args)
        trends = analyse_memory(memory)
        recs = recommend(summary, trends, startup, config)
        Path(args.out).write_text(render_dashboard(
            boots, summary, memory, trends, recs,
            target_sec=float((config.get("boot") or {}).get("targetSec", 60)),
            generated=datetime.now().isoformat(timespec="seconds")),
            encoding="utf-8")
        print(f"Dashboard written to {args.out}")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
