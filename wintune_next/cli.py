"""WinTune CLI. Read-only by design: it analyses and recommends,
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
    python -m wintune_next --version
    python -m wintune_next report --demo --out demo
        # unified health report: health-report.json + dashboard.html
    python -m wintune_next report data/ --out out/
        # same, from a data dir (boots.csv, memory.csv, probes, ...)
    python -m wintune_next evidence --demo --out demo
    python -m wintune_next evidence --probes data/network-probes.csv \
        --audit data/network-audit.json --out evidence/
        # ISP/SQM evidence pack: evidence-pack.md + .json
    python -m wintune_next profile list
    python -m wintune_next profile show gaming
    python -m wintune_next profile diff gaming --config config/wintune.json
    python -m wintune_next memory-audit --audit memory-audit.json
    python -m wintune_next storage-analyze --scan storage-scan.json
    python -m wintune_next storage-plan --scan storage-scan.json \
        --out plan.json
    python -m wintune_next memory-myths
    python -m wintune_next storage-myths
    python -m wintune_next process-audit --census process-census.json
    python -m wintune_next process-myths
    python -m wintune_next duplicates-analyze --scan duplicates-scan.json
    python -m wintune_next duplicates-plan --scan duplicates-scan.json
    python -m wintune_next duplicates-myths
    python -m wintune_next relocate-plan --input relocate.json
    python -m wintune_next merge-plan --source 'D:\\Photos 2' --source 'D:\\Photos 3' --destination 'D:\\Photos'
        # merge folders preview (v1.23.0): read-only plan; apply
        # via dashboard buttons or Merge-WTFolders -Apply
    python -m wintune_next photos-plan --source 'D:\\iPhone' --destination 'D:\\Photos'
        # photo organiser preview (v1.25.0): rename by EXIF/
        # creation_time date taken into YYYY/MM, read-only plan;
        # apply via dashboard or Organise-WTPhotos -Apply
    python -m wintune_next boot-audit --audit boot-audit.json
    python -m wintune_next boot-myths
    python -m wintune_next history show|drift|export|record|delete
        # local history + drift watch (backups/history/history.json,
        # on this PC only, nothing uploaded)
    python -m wintune_next app-updates [--out data/app-updates.json]
        # read-only winget outdated audit (lists only; updating is
        # dashboard-bridge only, preview + confirm, NOT undoable)
    python -m wintune_next battery [--out data/battery.json]
        # read-only battery health: design vs full-charge capacity
        # wear %, cycle count if reported, charge/status, honest
        # drain estimate; calm no-battery state on desktops
    python -m wintune_next declarative-profile export|validate|plan|apply|undo
        # portable wintune.json profile (v1.21.0): export verified
        # settings redacted, import preview diff, apply ticked items
        # journal-first with undo; apps opt-in, not undoable
    python -m wintune_next check-update [--json] [--force]
        # opt-in update check (v1.22.0): asks GitHub for the latest
        # published release only, cached 24 h on this PC, offline-
        # calm, never downloads/installs; running it IS the opt-in
    python -m wintune_next wifi [--json] [--redact]
        # one read-only Wi-Fi sample (signal/band/channel/link
        # rate); SSID shown locally only, --redact hides it; the
        # walk-around mode lives in the dashboard Wi-Fi tab
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from . import config as cfgmod
from . import evidence as evidencemod
from . import profiles as profilesmod
from . import report as reportmod
from .dashboard import render_dashboard
from .results_dashboard import (build_results_dashboard,
                                collect_embedded_files)
from .io import read_boots, read_json, read_memory
from .memory import analyse_memory
from .network import (EXPERIMENT_PROTOCOL, MYTHS, analyse_network,
                      compare_ab, generate_network_demo, read_probes)
from .benchmark import PROTOCOL as BENCH_PROTOCOL, compare_benchmarks
from .budgets import budget_report
from .bundle import (BundleError, diff_bundles, export_bundle,
                     import_bundle, import_plan,
                     round_trip_validate, validate_bundle)
from .declarative import drift as drift_report, plan as declarative_plan
from .idle import audit_idle
from .memory_audit import (MEMORY_MYTHS,
                           analyse_memory as analyse_memory_audit,
                           format_memory_report)
from .processes import (PROCESS_MYTHS, analyse_processes,
                        format_process_report)
from .duplicates import (DUPLICATE_MYTHS, analyse_duplicates,
                         duplicates_plan, format_duplicates_report)
from .relocate import format_relocate_report, validate_relocation
from .merge_folders import build_merge_plan, format_merge_report
from .photos import build_photo_plan, format_photo_report
from .boot import BOOT_MYTHS, analyse_boot, format_boot_report
from .storage import (STORAGE_MYTHS, analyse_documents,
                      analyse_drive, drive_plan, format_drive_report,
                      analyse_storage, documents_plan,
                      format_documents_report, format_storage_report,
                      organisation_plan, quarantine_plan)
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


def _cmd_profile(args) -> int:
    """profile list|show|diff, plus the legacy --config/--name form."""
    positional = list(args.profile_args or [])
    action = positional[0] if positional else None
    name = (positional[1] if len(positional) > 1 else None) or args.name
    try:
        if action in (None, "list") and not name:
            profiles = profilesmod.list_profiles()
            if args.json:
                print(json.dumps(profiles, indent=2))
            else:
                for profile in profiles:
                    print(f"{profile['name']}: {profile['description']}")
                    print(f"  moves: {', '.join(profile['keys'])}")
            return 0
        if action == "show" or (action not in ("diff", "list")
                                and not args.config):
            profile = profilesmod.get_profile(name or action)
            if args.json:
                print(json.dumps(profile, indent=2))
            else:
                print(f"{profile['name']}: {profile['description']}")
                print(f"When: {profile['when_to_use']}")
                print("Desired-state delta:")
                print(json.dumps(profile["delta"], indent=2))
                print("Protected keys a profile can never change: "
                      + ", ".join(profile["protected_keys"]))
            return 0
        # diff (explicit, bare name with --config, or legacy form)
        profile_name = name or (action if action != "diff" else None)
        if not profile_name:
            print("profile diff needs a profile name "
                  "(balanced|gaming|battery)", file=sys.stderr)
            return 2
        if not args.config:
            print("profile diff needs --config config/wintune.json",
                  file=sys.stderr)
            return 2
        diff = profilesmod.profile_diff(read_json(args.config),
                                        profile_name)
        if args.json:
            print(json.dumps(diff, indent=2, default=str))
        else:
            print(f"Profile '{profile_name}' would change:")
            print("\n".join(f"  {line}" for line in diff["lines"])
                  or "  (nothing -- already converged)")
            if diff["refused_protected"]:
                print("Refused (protected): "
                      + ", ".join(diff["refused_protected"]))
        if diff["problems"]:
            print("Resulting config problems:")
            for problem in diff["problems"]:
                print(f"  - {problem}")
            return 1
        return 0
    except profilesmod.ProfileError as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _cmd_report(args) -> int:
    """Unified health report, or the legacy structured JSON export."""
    data_dir = args.data_dir_opt or args.data_dir
    unified = bool(args.demo or data_dir or args.probes or args.idle
                   or args.desired or args.series
                   or (args.out and not args.out.endswith(".json")))
    if not unified:
        if not (args.boots and args.config):
            print("report needs --demo, a data dir, or the legacy "
                  "--boots/--config pair", file=sys.stderr)
            return 2
        text = json.dumps(_full_report(args), indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"Report written to {args.out}"
                  + (" (redacted)" if args.redact else ""))
        else:
            print(text)
        return 0

    if args.demo:
        report = reportmod.demo_health_report()
    else:
        kwargs = reportmod.load_data_dir(data_dir) if data_dir else {}
        # Explicit files override whatever the data dir provided.
        if args.boots:
            kwargs["boots"], _ = read_boots(args.boots)
        if args.memory:
            kwargs["memory_rows"], _ = read_memory(args.memory)
        if args.startup:
            kwargs["startup"] = read_json(args.startup)
        if args.config:
            kwargs["config"] = read_json(args.config)
        if args.probes:
            kwargs["network_samples"], _ = read_probes(args.probes)
        if args.audit:
            kwargs["audit"] = read_json(args.audit)
        if args.background:
            kwargs["background"] = read_json(args.background)
        if args.idle:
            kwargs["idle_processes"] = read_json(args.idle)
        if args.desired:
            kwargs["desired"] = read_json(args.desired)
        if args.current:
            kwargs["current"] = read_json(args.current)
        if args.series:
            kwargs["budget_series"] = read_json(args.series)
        kwargs.setdefault("source", "cli")
        report = reportmod.build_health_report(
            redact=not args.no_redact, **kwargs)

    out = Path(args.out or ".")
    if out.suffix == ".json":
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        html_path = out.parent / args.dashboard_name
        html_path.write_text(reportmod.render_health_dashboard(report),
                             encoding="utf-8")
        paths = {"json": out, "html": html_path}
    else:
        paths = reportmod.write_health_report(
            report, out, dashboard_name=args.dashboard_name)
    verdict = report["verdict"]
    print(f"[{verdict['status']}] {verdict['headline']}")
    print(f"Budgets: {verdict['budgets_score']}; "
          f"drift: {report['drift']['verdict']}")
    print(f"Health report written to {paths['json']} and {paths['html']}"
          + (" (redacted)" if report["redacted"] else ""))
    return 0


def _cmd_evidence(args) -> int:
    """ISP/SQM evidence pack from probes (or the synthetic demo)."""
    synthetic = bool(args.demo)
    traceroutes = []
    if args.demo:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths = generate_network_demo(Path(tmp) / "network")
            samples, _ = read_probes(paths["probes"])
            audit = read_json(paths["audit"])
            background = read_json(paths["background"])
        traceroutes.append({
            "label": "valorant-mumbai (synthetic example)",
            "text": " 1  2 ms  3 ms  2 ms  192.168.1.1\n"
                    " 2  9 ms  10 ms  9 ms  10.0.0.1\n"
                    " 3  * * * Request timed out.\n"
                    " 4  21 ms  22 ms  21 ms  "
                    "example-mumbai.isp.net (203.0.113.9)\n"})
    elif args.data_dir or args.probes:
        kwargs = (reportmod.load_data_dir(args.data_dir)
                  if args.data_dir else {})
        samples = kwargs.get("network_samples") or []
        audit = kwargs.get("audit") or {}
        background = kwargs.get("background") or []
        if args.probes:
            samples, _ = read_probes(args.probes)
        if args.audit:
            audit = read_json(args.audit)
        if args.background:
            background = read_json(args.background)
    else:
        print("evidence needs --demo, --data-dir DIR, or "
              "--probes network-probes.csv", file=sys.stderr)
        return 2
    for trace_path in args.traceroute or []:
        traceroutes.append({
            "label": Path(trace_path).stem,
            "text": Path(trace_path).read_text(encoding="utf-8-sig")})
    pack = evidencemod.build_evidence_pack(
        samples, audit, background, traceroutes=traceroutes,
        synthetic=synthetic)
    paths = evidencemod.write_evidence_pack(pack, args.out)
    verdict = pack["verdict"]
    print(f"[{verdict['primary_suspect']}] {verdict['headline']}")
    print(f"ISP escalation warranted: "
          f"{'yes' if verdict['isp_escalation_warranted'] else 'no'}")
    print(f"Evidence pack written to {paths['markdown']} and "
          f"{paths['json']}")
    return 0


def _read_json_dict(path: str) -> dict | None:
    """Read a JSON object robustly (BOM-tolerant); None on error."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Cannot read {path}: {exc}", file=sys.stderr)
        return None
    if not isinstance(data, dict):
        print(f"{path} must contain a JSON object", file=sys.stderr)
        return None
    return data


def _write_json(path: str, data) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _cmd_memory_storage(args) -> int:
    if args.cmd == "memory-myths":
        for m in MEMORY_MYTHS:
            print(f"- Myth: {m['myth']}\n  Truth: {m['truth']}\n")
        return 0
    if args.cmd == "storage-myths":
        for m in STORAGE_MYTHS:
            print(f"- Myth: {m['myth']}\n  Truth: {m['truth']}\n")
        return 0
    if args.cmd == "duplicates-myths":
        for m in DUPLICATE_MYTHS:
            print(f"- Myth: {m['myth']}\n  Truth: {m['truth']}\n")
        return 0
    if args.cmd == "relocate-plan":
        request = _read_json_dict(args.input)
        if request is None:
            return 2
        plan = validate_relocation(
            request.get("source", ""),
            request.get("destination_parent", ""),
            source_exists=request.get("source_exists", True),
            destination_exists=request.get("destination_exists", False),
            allow_cross_drive=request.get("allow_cross_drive", False),
            leave_shortcut=request.get("leave_shortcut", False),
            shortcut_exists=request.get("shortcut_exists", False))
        print(format_relocate_report(plan))
        if args.json_out:
            _write_json(args.json_out, plan)
            print(f"\nJSON written to {args.json_out}")
        return 0 if plan["ok"] else 1
    if args.cmd == "merge-plan":
        plan = build_merge_plan(
            args.source or [], args.destination,
            allow_cross_drive=args.allow_cross_drive)
        print(format_merge_report(plan))
        if args.json_out:
            _write_json(args.json_out, plan)
            print(f"\nJSON written to {args.json_out}")
        return 0 if plan["ok"] else 1
    if args.cmd == "photos-plan":
        plan = build_photo_plan(
            args.source, args.destination,
            allow_cross_drive=args.allow_cross_drive,
            fallback_modified=args.fallback_modified)
        print(format_photo_report(plan))
        if args.json_out:
            _write_json(args.json_out, plan)
            print(f"\nJSON written to {args.json_out}")
        return 0 if plan["ok"] else 1
    if args.cmd in ("duplicates-analyze", "duplicates-plan"):
        scan = _read_json_dict(args.scan)
        if scan is None:
            return 2
        analysis = analyse_duplicates(scan)
        plan = duplicates_plan(
            scan, quarantine_root=args.quarantine_root)
        print(format_duplicates_report(
            analysis, plan if args.cmd == "duplicates-plan" else None))
        if args.json_out:
            _write_json(args.json_out,
                        {"analysis": analysis, "plan": plan})
            print(f"\nJSON written to {args.json_out}")
        return 0
    if args.cmd == "boot-myths":
        for m in BOOT_MYTHS:
            print(f"- Myth: {m['myth']}\n  Truth: {m['truth']}\n")
        return 0
    if args.cmd == "boot-audit":
        audit = _read_json_dict(args.audit)
        if audit is None:
            return 2
        result = analyse_boot(audit)
        print(format_boot_report(result))
        if args.json_out:
            _write_json(args.json_out, result)
            print(f"\nJSON written to {args.json_out}")
        return 0
    if args.cmd == "process-myths":
        for m in PROCESS_MYTHS:
            print(f"- Myth: {m['myth']}\n  Truth: {m['truth']}\n")
        return 0
    if args.cmd == "process-audit":
        census = _read_json_dict(args.census)
        if census is None:
            return 2
        result = analyse_processes(census)
        print(format_process_report(result))
        if args.json_out:
            _write_json(args.json_out, result)
            print(f"\nJSON written to {args.json_out}")
        return 0
    if args.cmd == "memory-audit":
        audit = _read_json_dict(args.audit)
        if audit is None:
            return 2
        result = analyse_memory_audit(audit)
        print(format_memory_report(result))
        if args.json_out:
            _write_json(args.json_out, result)
            print(f"\nJSON written to {args.json_out}")
        return 0
    if args.cmd in ("drive-analyze", "drive-plan"):
        inventory = _read_json_dict(args.inventory)
        if inventory is None:
            return 2
        analysis = analyse_drive(inventory)
        plan = drive_plan(
            inventory, include_subfolder=args.include_subfolder)
        print(format_drive_report(
            analysis, plan if args.cmd == "drive-plan" else None))
        if args.json_out:
            _write_json(args.json_out,
                        {"analysis": analysis, "plan": plan})
            print(f"\nJSON written to {args.json_out}")
        return 0
    if args.cmd in ("documents-analyze", "documents-plan"):
        inventory = _read_json_dict(args.inventory)
        if inventory is None:
            return 2
        analysis = analyse_documents(inventory)
        plan = documents_plan(
            inventory, include_subfolder=args.include_subfolder)
        print(format_documents_report(
            analysis, plan if args.cmd == "documents-plan" else None))
        if args.json_out:
            _write_json(args.json_out,
                        {"analysis": analysis, "plan": plan})
            print(f"\nJSON written to {args.json_out}")
        return 0
    # storage-analyze / storage-plan share the scan input.
    scan = _read_json_dict(args.scan)
    if scan is None:
        return 2
    if args.cmd == "storage-analyze":
        result = analyse_storage(scan)
        print(format_storage_report(result))
        if args.json_out:
            _write_json(args.json_out, result)
            print(f"\nJSON written to {args.json_out}")
        return 0
    plan = {
        "organisation_plan": organisation_plan(scan, root=args.root),
        "quarantine_plan": quarantine_plan(scan),
        "safety": "Plan only: nothing is moved or deleted by "
                  "WinTune. Every move is journalled and reversible; "
                  "quarantine first, delete later only after human "
                  "review. System paths are never planned.",
    }
    if args.out:
        _write_json(args.out, plan)
        print(f"Storage plan written to {args.out}: "
              f"{len(plan['organisation_plan'])} organisation moves, "
              f"{len(plan['quarantine_plan'])} quarantine moves. "
              "Nothing has been moved or deleted.")
    else:
        print(json.dumps(plan, indent=2))
    return 0


def _cmd_declarative_profile(args) -> int:
    """declarative-profile export|validate|plan|apply|undo."""
    from .declarative_profile import (
        ProfileError, apply_import, build_profile,
        collect_current_state, format_plan, load_profile_text,
        plan_import, profile_to_text, undo_import,
        validate_profile)
    work = Path(args.work_dir)
    action = args.profile_action
    try:
        if action == "export":
            current = collect_current_state(
                work, include_apps=args.include_apps)
            out = build_profile(
                current, include_apps=args.include_apps,
                include_private_dns=args.include_private_dns)
            dest = Path(args.out or args.file)
            if dest.exists() and not args.force:
                print(f"Refused: {dest} already exists. Export "
                      "to another name with --out, or pass "
                      "--force to overwrite it. Nothing was "
                      "written.")
                return 1
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(profile_to_text(out["profile"]),
                            encoding="utf-8")
            if args.json:
                print(json.dumps(out, indent=2))
            else:
                print(f"Profile exported to {dest} "
                      "(settings only -- no files, passwords, "
                      "Wi-Fi names, usernames or paths).")
                print("Included: " + "; ".join(out["included"]))
                for note in out["omitted"]:
                    print(f"Left out: {note}")
                for warning in out["warnings"]:
                    print(f"Warning: {warning}")
            return 0
        if action == "undo":
            if not args.confirm:
                print("Refused: undo needs --confirm. "
                      "Nothing was changed.")
                return 1
            if not args.journal:
                print("undo needs --journal PATH (printed by "
                      "apply). Nothing was changed.")
                return 2
            out = undo_import(
                args.journal, work,
                system_undo=_profile_system_undo(work))
            print(json.dumps(out, indent=2) if args.json
                  else out["message"])
            return 0
        src = Path(args.file)
        if not src.is_file():
            print(f"Profile file not found: {src}. Export one "
                  "first, or pass --file PATH.")
            return 1
        profile, warnings = load_profile_text(
            src.read_text(encoding="utf-8-sig"))
        if action == "validate":
            check = validate_profile(profile)
            if args.json:
                print(json.dumps(
                    {"valid": check["valid"],
                     "problems": check["problems"],
                     "warnings": warnings}, indent=2))
            else:
                print("Profile OK (schema v1, strict validation "
                      "passed).")
                for warning in warnings:
                    print(f"Warning: {warning}")
            return 0
        has_apps = bool((profile.get("apps") or {})
                        .get("winget_ids"))
        current = collect_current_state(work,
                                        include_apps=has_apps)
        plan = plan_import(profile, current)
        if action == "plan":
            if args.json:
                print(json.dumps(plan, indent=2, default=str))
            else:
                print(format_plan(plan))
                for warning in warnings:
                    if warning not in plan["warnings"]:
                        print(f"Warning: {warning}")
            return 0
        # apply
        if not args.confirm:
            print(format_plan(plan))
            print("Refused: apply needs --confirm after seeing "
                  "the preview above. Nothing was changed.")
            return 1
        if args.select:
            selected = [s.strip() for s in args.select.split(",")
                        if s.strip()]
        elif args.defaults:
            selected = [i["id"] for i in plan["items"]
                        if i["default_selected"]]
        else:
            print(format_plan(plan))
            print("Apply needs --select ID,ID (from the preview) "
                  "or --defaults. Nothing was changed.")
            return 2
        out = apply_import(
            profile, current, selected, work,
            system_executor=_profile_system_executor(work),
            acknowledge_apps=args.acknowledge_apps)
        print(json.dumps(out, indent=2) if args.json
              else out["message"]
              + (f"\nJournal: {out['journal_path']}"
                 if out.get("journal_path") else ""))
        return 0
    except ProfileError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _profile_ps_executor(work: Path):
    """PowerShell bridge-actions executor, Windows only."""
    if sys.platform != "win32":
        return None
    if not (work / "bridge-actions.ps1").is_file():
        return None
    from .bridge import PowerShellExecutor, normalise_result
    executor = PowerShellExecutor(work)

    def run(request):
        result = normalise_result(executor(request))
        result.setdefault("ok", True)
        if result.get("error_code") == "admin_required":
            result["requires_admin"] = True
        return result
    return run


def _profile_system_executor(work: Path):
    run = _profile_ps_executor(work)
    if run is None:
        return None
    return lambda item: run({
        "action": "profile", "phase": "apply-item",
        "params": {"id": item["id"], "after": item["after"]}})


def _profile_system_undo(work: Path):
    run = _profile_ps_executor(work)
    if run is None:
        return None
    return lambda entry: run({
        "action": "profile", "phase": "undo-item",
        "params": {"id": entry["id"],
                   "journal_path": entry.get(
                       "system_journal_path")}})


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="wintune-next",
                                description="WinTune analytics prototype (read-only)")
    p.add_argument("--version", action="version",
                   version=f"wintune-next {__version__}")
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
    sp = sub.add_parser("profile",
                        help="machine profiles: list | show NAME | "
                             "diff NAME --config CFG "
                             "(legacy: --config CFG --name NAME)")
    sp.add_argument("profile_args", nargs="*",
                    help="list, show NAME, diff NAME, or just NAME")
    sp.add_argument("--config")
    sp.add_argument("--name")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable output")
    sp = sub.add_parser("report",
                        help="unified health report (JSON + HTML "
                             "dashboard); legacy JSON export with "
                             "--boots/--config/--out FILE.json")
    sp.add_argument("data_dir", nargs="?",
                    help="directory with boots.csv/memory.csv/"
                         "network-probes.csv/... (or use --demo)")
    sp.add_argument("--demo", action="store_true",
                    help="synthetic data, every section populated")
    sp.add_argument("--data-dir", dest="data_dir_opt")
    sp.add_argument("--boots"); sp.add_argument("--memory")
    sp.add_argument("--startup"); sp.add_argument("--config")
    sp.add_argument("--probes"); sp.add_argument("--audit")
    sp.add_argument("--background")
    sp.add_argument("--idle", help="idle process snapshot JSON")
    sp.add_argument("--desired"); sp.add_argument("--current")
    sp.add_argument("--series", help="budget metric series JSON")
    sp.add_argument("--out",
                    help="output directory (health-report.json + "
                         "dashboard.html); legacy: a .json file")
    sp.add_argument("--dashboard-name", default="dashboard.html")
    sp.add_argument("--redact", action="store_true",
                    help="scrub usernames/paths/machine names for "
                         "sharing (default for the health report)")
    sp.add_argument("--no-redact", action="store_true",
                    help="keep identifying details (stays on this "
                         "machine only)")
    sp = sub.add_parser("evidence",
                        help="ISP/SQM evidence pack (Markdown + JSON)")
    sp.add_argument("--demo", action="store_true",
                    help="synthetic sample network data")
    sp.add_argument("--data-dir")
    sp.add_argument("--probes"); sp.add_argument("--audit")
    sp.add_argument("--background")
    sp.add_argument("--traceroute", action="append", default=[],
                    help="tracert/traceroute text file (repeatable)")
    sp.add_argument("--out", default=".",
                    help="output directory or evidence-pack.md path")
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
    sp.add_argument("action", choices=["validate", "diff", "import-plan",
                                       "round-trip", "export", "import"])
    sp.add_argument("--bundle", required=True); sp.add_argument("--other")
    sp.add_argument("--current"); sp.add_argument("--installed", default="")
    sp.add_argument("--out", help="export destination path")
    sp = sub.add_parser("benchmark", help="before/after benchmark verdicts (JSON metric lists)")
    sp.add_argument("--before", required=True); sp.add_argument("--after", required=True)
    sp = sub.add_parser("idle-audit", help="idle footprint audit from process JSON")
    sp.add_argument("--processes", required=True)
    sp = sub.add_parser("memory-audit",
                        help="memory pressure audit from audit JSON")
    sp.add_argument("--audit", required=True)
    sp.add_argument("--json-out")
    sp = sub.add_parser("storage-analyze",
                        help="storage reclaim analysis from scan JSON")
    sp.add_argument("--scan", required=True)
    sp.add_argument("--json-out")
    sp = sub.add_parser("storage-plan",
                        help="reversible organisation/quarantine plan "
                             "from scan JSON (plan only, moves nothing)")
    sp.add_argument("--scan", required=True)
    sp.add_argument("--out", help="write plan JSON here "
                                  "(default: print to stdout)")
    sp.add_argument("--root", default="Organised",
                    help="destination root for organised files")
    sp = sub.add_parser("documents-analyze",
                        help="Documents inventory summary from "
                             "inventory JSON")
    sp.add_argument("--inventory", required=True)
    sp.add_argument("--include-subfolder")
    sp.add_argument("--json-out")
    sp = sub.add_parser("documents-plan",
                        help="preview Documents organisation plan "
                             "(plan only, moves nothing)")
    sp.add_argument("--inventory", required=True)
    sp.add_argument("--include-subfolder")
    sp.add_argument("--json-out")
    sp = sub.add_parser("drive-analyze",
                        help="drive inventory summary from inventory JSON")
    sp.add_argument("--inventory", required=True)
    sp.add_argument("--include-subfolder")
    sp.add_argument("--json-out")
    sp = sub.add_parser("drive-plan",
                        help="preview drive organisation plan "
                             "(loose root files only, moves nothing)")
    sp.add_argument("--inventory", required=True)
    sp.add_argument("--include-subfolder")
    sp.add_argument("--json-out")
    sp = sub.add_parser("memory-myths",
                        help="RAM cleaner/pagefile myths, debunked")
    sp = sub.add_parser("storage-myths",
                        help="registry/PC-cleaner myths, debunked")
    sp = sub.add_parser("process-audit",
                        help="process census audit from census JSON")
    sp.add_argument("--census", required=True)
    sp.add_argument("--json-out")
    sp = sub.add_parser("duplicates-analyze",
                        help="duplicate groups + reclaimable space "
                             "from scan JSON")
    sp.add_argument("--scan", required=True)
    sp.add_argument("--quarantine-root")
    sp.add_argument("--json-out")
    sp = sub.add_parser("duplicates-plan",
                        help="keep-one quarantine plan from scan "
                             "JSON (plan only, moves nothing)")
    sp.add_argument("--scan", required=True)
    sp.add_argument("--quarantine-root")
    sp.add_argument("--json-out")
    sp = sub.add_parser("relocate-plan",
                        help="validate a whole-folder relocation "
                             "from JSON (plan only, moves nothing)")
    sp.add_argument("--input", required=True,
                    help="JSON: source, destination_parent, "
                         "optional existence/option flags")
    sp.add_argument("--json-out")
    sp = sub.add_parser("merge-plan",
                        help="preview merging several folders into "
                             "one destination (plan only, moves "
                             "nothing; duplicates kept aside, "
                             "same-name files kept both renamed)")
    sp.add_argument("--source", action="append", default=[],
                    help="source folder (repeat for each folder)")
    sp.add_argument("--destination", required=True,
                    help="destination folder (may already exist)")
    sp.add_argument("--allow-cross-drive", action="store_true",
                    help="preview a cross-drive merge (copies "
                         "every byte; apply still needs the "
                         "dashboard acknowledgement or "
                         "-AllowCrossDrive)")
    sp.add_argument("--json-out")
    sp = sub.add_parser("photos-plan",
                        help="preview organising photos/videos by "
                             "date taken (EXIF/creation_time) "
                             "into YYYY/MM with date-prefixed "
                             "names; plan only, moves nothing, "
                             "missing dates labelled/skipped")
    sp.add_argument("--source", required=True,
                    help="folder with the photo/video import")
    sp.add_argument("--destination", required=True,
                    help="destination folder (may be the source "
                         "itself for in-place YYYY/MM)")
    sp.add_argument("--allow-cross-drive", action="store_true",
                    help="preview a cross-drive organise (copies "
                         "every byte)")
    sp.add_argument("--fallback-modified", action="store_true",
                    help="explicitly opt in: files with no date "
                         "inside use the modified date, labelled "
                         "modified-fallback in the plan")
    sp.add_argument("--json-out")
    sp = sub.add_parser("duplicates-myths",
                        help="auto-delete duplicate-finder myths, "
                             "debunked")
    sp = sub.add_parser("boot-audit",
                        help="boot + startup audit from audit JSON")
    sp.add_argument("--audit", required=True)
    sp.add_argument("--json-out")
    sp = sub.add_parser("boot-myths",
                        help="registry-cleaner/boot-booster myths, "
                             "debunked")
    sp = sub.add_parser("process-myths",
                        help="process-count/service-disabling myths, "
                             "debunked")
    sp = sub.add_parser("make-results",
                        help="embed result files into dashboard.html "
                             "-> pre-loaded WinTune-Results.html")
    sp.add_argument("--dashboard", default="dashboard.html")
    sp.add_argument("--out", default="WinTune-Results.html")
    sp.add_argument("--work-dir", default=".",
                    help="WinTune folder holding backups/history "
                         "(default: current folder)")
    sp.add_argument("--source", default="bat", choices=["bat","exe","cli"])
    sp.add_argument("--record-history", action="store_true",
                    help="record this audit into local history first "
                         "(used by WinTune.bat; demo never records)")
    sp.add_argument("files", nargs="*",
                    help="results.txt / audit JSON / CSV files to embed")
    sp = sub.add_parser("bridge",
                        help="serve the dashboard locally (127.0.0.1, "
                             "one-time token) with action buttons")
    sp.add_argument("--work-dir", default=".")
    sp.add_argument("--dashboard", default="WinTune-Results.html")
    sp.add_argument("--no-open", action="store_true")
    sp = sub.add_parser("history",
                        help="local history + drift watch: "
                             "show|drift|export|record|delete")
    sp.add_argument("history_cmd",
                    choices=("show", "drift", "export", "record",
                             "delete"))
    sp.add_argument("--work-dir", default=".",
                    help="WinTune folder (default: current folder)")
    sp.add_argument("--out", help="export destination (default: stdout)")
    sp.add_argument("--confirm", action="store_true",
                    help="required for delete: removes only "
                         "backups/history/history.json")
    sp = sub.add_parser("app-updates",
                        help="read-only winget app-updates audit "
                             "(lists outdated apps; installs nothing)")
    sp.add_argument("--out", help="write audit JSON here "
                                  "(e.g. data/app-updates.json)")
    sp.add_argument("--from-file",
                    help="parse saved 'winget upgrade' output "
                         "instead of running winget (testing)")
    sp.add_argument("--json", action="store_true",
                    help="print audit JSON instead of plain text")
    sp = sub.add_parser("battery",
                        help="read-only battery health audit "
                             "(wear %, cycles, charge; desktop-safe)")
    sp.add_argument("--out", help="write audit JSON here "
                                  "(e.g. data/battery.json)")
    sp.add_argument("--from-file",
                    help="parse saved CIM JSON or powercfg "
                         "/batteryreport XML instead of asking "
                         "Windows (testing)")
    sp.add_argument("--json", action="store_true",
                    help="print audit JSON instead of plain text")
    sp = sub.add_parser("wifi",
                        help="one read-only Wi-Fi sample "
                             "(signal/band/channel/link rate)")
    sp.add_argument("--out", help="write sample JSON here "
                                  "(e.g. data/wifi.json)")
    sp.add_argument("--from-file",
                    help="parse saved 'netsh wlan show interfaces' "
                         "output instead of running netsh (testing)")
    sp.add_argument("--json", action="store_true",
                    help="print sample JSON instead of plain text")
    sp.add_argument("--redact", action="store_true",
                    help="hide the network name (SSID) in output; "
                         "use this for anything you share")

    sp = sub.add_parser(
        "declarative-profile",
        help="portable wintune.json profile: export verified "
             "settings (redacted), validate, preview import diff, "
             "apply ticked items journal-first, undo")
    sp.add_argument("profile_action",
                    choices=("export", "validate", "plan",
                             "apply", "undo"))
    sp.add_argument("--work-dir", default=".",
                    help="WinTune folder (default: current folder)")
    sp.add_argument("--file", default="wintune.json",
                    help="profile file (default: wintune.json)")
    sp.add_argument("--out", help="export destination "
                                  "(default: --file)")
    sp.add_argument("--force", action="store_true",
                    help="export: overwrite an existing file")
    sp.add_argument("--include-apps", action="store_true",
                    help="export: include winget app IDs "
                         "(opt-in; reveals what you run)")
    sp.add_argument("--include-private-dns", action="store_true",
                    help="export: keep private/router DNS "
                         "(Pi-hole-style setups only)")
    sp.add_argument("--select",
                    help="apply: comma-separated item IDs from "
                         "the plan preview")
    sp.add_argument("--defaults", action="store_true",
                    help="apply: the preview's default-ticked "
                         "items (never apps or Private profile)")
    sp.add_argument("--confirm", action="store_true",
                    help="required for apply/undo")
    sp.add_argument("--acknowledge-apps", action="store_true",
                    help="apply: I understand winget app "
                         "installs are NOT undoable by WinTune")
    sp.add_argument("--journal", help="undo: profile journal path "
                                      "printed by apply")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable output")
    sp = sub.add_parser(
        "check-update",
        help="opt-in: ask GitHub if a newer WinTune release is "
             "published (cached 24 h, never downloads/installs)")
    sp.add_argument("--work-dir", default=".",
                    help="folder holding backups/update-check cache")
    sp.add_argument("--force", action="store_true",
                    help="ignore the 24 h cache and ask GitHub again")
    sp.add_argument("--from-file",
                    help="parse a saved GitHub release JSON instead "
                         "of the network (offline/testing)")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser(
        "measure",
        help="read-only before/after proof: record this boot's "
             "boot time/RAM/processes, compare medians")
    sp.add_argument("measure_cmd",
                    choices=("record", "compare", "show"),
                    nargs="?", default="record")
    sp.add_argument("--work-dir", default=".")
    sp.add_argument("--label", default="none",
                    choices=("before", "after", "none"))
    sp.add_argument("--split", help="compare: ISO timestamp "
                                    "splitting before/after")
    sp.add_argument("--from-file",
                    help="record: sample JSON from the PowerShell "
                         "collector (boot_time, boot_seconds, "
                         "available_ram_mb, process_count)")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser(
        "undo",
        help="find undo journals: --last / --all / list "
             "(plan only; wintune.ps1 executes the undo)")
    sp.add_argument("--work-dir", default=".")
    group = sp.add_mutually_exclusive_group()
    group.add_argument("--last", action="store_true")
    group.add_argument("--all", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser(
        "drift-check",
        help="read-only drift check for the optional scheduled "
             "watch; exit 2 when something drifted")
    sp.add_argument("--work-dir", default=".")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser(
        "support-bundle",
        help="one redacted zip a tester can send (errors, "
             "Windows/hardware basics; nothing uploaded)")
    sp.add_argument("--work-dir", default=".")
    sp.add_argument("--out", help="zip destination")
    sp.add_argument("--from-file",
                    help="system-info JSON from PowerShell "
                         "(windows_version/build, RAM, drives)")
    sp = sub.add_parser(
        "speed",
        help="live internet speed test: download/upload/ping/"
             "jitter, plain gaming+streaming verdict (empty "
             "test data only, ~35 MB, result saved locally)")
    sp.add_argument("--work-dir", default=".")
    sp.add_argument("--endpoint",
                    help="https speed-test server base "
                         "(default: speed.cloudflare.com; or "
                         "set WINTUNE_SPEED_ENDPOINT)")
    sp.add_argument("--history", action="store_true",
                    help="show past tests + median compare, "
                         "run no new test")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("demo", help="generate sample data + full demo outputs")
    sp.add_argument("--dir", default="demo")

    args = p.parse_args(argv)

    if args.cmd == "measure":
        from .measure import (MeasureError, compare, format_compare,
                              format_entry, load_measure,
                              record_sample)
        work = Path(args.work_dir)
        try:
            if args.measure_cmd == "record":
                if not args.from_file:
                    print("measure record needs --from-file "
                          "sample.json (the PowerShell collector "
                          "writes it; or just run: .\\wintune.ps1 "
                          "measure). Nothing was recorded.")
                    return 2
                sample = read_json(args.from_file)
                result = record_sample(work, sample,
                                       label=args.label)
                print(json.dumps(result, indent=2) if args.json
                      else format_entry(result["entry"],
                                        result["count"],
                                        result["updated"]))
                return 0
            store = load_measure(work)
            if args.measure_cmd == "show":
                print(json.dumps(store, indent=2) if args.json
                      else f"{len(store['entries'])} boot(s) "
                           "recorded in "
                           "backups\\measure\\measure.json.")
                return 0
            result = compare(store["entries"], split=args.split)
            print(json.dumps(result, indent=2) if args.json
                  else format_compare(result))
            return 0
        except MeasureError as exc:
            print(str(exc))
            return 1

    if args.cmd == "undo":
        from .undo_discovery import format_plan, undo_plan
        mode = "all" if args.all else "last" if args.last else "list"
        plan = undo_plan(Path(args.work_dir), mode=mode)
        print(json.dumps(plan, indent=2) if args.json
              else format_plan(plan))
        return 0

    if args.cmd == "drift-check":
        from .history import HistoryError, drift_report, load_history
        try:
            store = load_history(Path(args.work_dir))
        except HistoryError as exc:
            print(str(exc))
            return 1
        items = drift_report(store.get("entries") or [])
        watch = [i for i in items if i.get("severity") == "watch"]
        if args.json:
            print(json.dumps({"drift": items, "watch": len(watch)},
                             indent=2))
        elif watch:
            print("WinTune drift check: something you fixed has "
                  "changed back. Nothing was changed automatically:")
            for item in watch:
                print(f"- {item['title']}: {item['detail']}")
            print("Open WinTune and use the fix card to set it "
                  "again (preview first, undo included).")
        else:
            print("WinTune drift check: nothing worrying drifted. "
                  "Read-only check; nothing was changed.")
        return 2 if watch else 0

    if args.cmd == "support-bundle":
        from .support_bundle import write_support_bundle
        info = read_json(args.from_file) if args.from_file else None
        dest = write_support_bundle(Path(args.work_dir),
                                    out=args.out, system_info=info)
        print(f"Support bundle written: {dest}\n"
              "It is redacted (no username, computer name, Wi-Fi "
              "name, IPs or file lists) and nothing was uploaded. "
              "Open README.txt inside it to see exactly what a "
              "helper would receive before sending.")
        return 0

    if args.cmd == "speed":
        from .speed import (SpeedCancelled, SpeedError,
                            format_result, history_summary,
                            load_history, run_speed_test)
        try:
            if args.history:
                summary = history_summary(
                    load_history(Path(args.work_dir))["entries"])
                if args.json:
                    print(json.dumps(summary, indent=2))
                elif not summary["count"]:
                    print("No speed tests yet. Run: "
                          ".\\wintune-cli.ps1 speed")
                else:
                    for e in summary["recent"]:
                        print(f"{e['when']}  down "
                              f"{e['download_mbps']:.1f} Mbps  "
                              f"up {e['upload_mbps']:.1f} Mbps  "
                              f"ping {e['ping_ms']:.0f} ms")
                    if summary.get("compare"):
                        print(summary["compare"]["words"])
                return 0
            print("Testing speed (empty test data only, about "
                  "35 MB). Ctrl+C stops; nothing is changed.")
            last_stage = [None]
            def _progress(event):
                stage = event.get("stage")
                if stage in ("download", "upload") \
                        and event.get("mbps") is not None:
                    print(f"\r{stage.capitalize()}: "
                          f"{event['mbps']:.1f} Mbps   ",
                          end="", flush=True)
                elif stage != last_stage[0]:
                    last_stage[0] = stage
                    if stage == "ping":
                        print("Ping... ", end="", flush=True)
                    elif stage == "ping-done":
                        print(f"{event['ping_ms']:.0f} ms, "
                              f"wobble {event['jitter_ms']:.0f} ms")
            result = run_speed_test(
                Path(args.work_dir), endpoint=args.endpoint,
                progress=None if args.json else _progress)
            print()
            print(json.dumps(result, indent=2) if args.json
                  else format_result(result))
            return 0
        except KeyboardInterrupt:
            print("\nSpeed test stopped. Nothing was changed "
                  "and no result was saved.")
            return 130
        except (SpeedError, SpeedCancelled) as exc:
            print(str(exc) or "Speed test stopped. Nothing "
                  "was changed and no result was saved.")
            return 1

    if args.cmd == "make-results":
        dashboard = Path(args.dashboard)
        if not dashboard.is_file():
            print(f"Dashboard not found: {dashboard}")
            return 1
        if getattr(args, "record_history", False):
            from .history import HistoryError, record_audit
            try:
                result = record_audit(Path(args.work_dir))
                print(result["message"])
            except HistoryError as exc:
                print(str(exc))
        files = collect_embedded_files(args.files)
        if not files:
            print("No result files found to embed. Run the collectors "
                  "(or double-click WinTune.bat) first.")
            return 1
        try:
            from .history import embedded_history
            html = build_results_dashboard(
                dashboard.read_text(encoding="utf-8-sig"), files,
                history=embedded_history(Path(args.work_dir)),
                source=args.source)
        except ValueError as exc:
            print(str(exc))
            return 1
        Path(args.out).write_text(html, encoding="utf-8")
        print(f"Wrote {args.out} with {len(files)} result file(s) "
              "embedded. Open it in a browser -- your grades and "
              "ranked fixes are already loaded. It contains your "
              "machine details: review before sharing.")
        return 0

    if args.cmd == "check-update":
        from .update_check import check_for_update, format_result
        fetcher = None
        if args.from_file:
            saved = json.loads(Path(args.from_file).read_text(
                encoding="utf-8-sig"))
            fetcher = lambda: saved  # noqa: E731
        result = check_for_update(
            work_dir=Path(args.work_dir), fetcher=fetcher,
            force=bool(args.force or args.from_file))
        print(json.dumps(result, indent=2) if args.json
              else format_result(result))
        return 0

    if args.cmd == "app-updates":
        from .app_updates import (collect_app_updates, format_audit,
                                  parse_winget_upgrade)
        if args.from_file:
            text = Path(args.from_file).read_text(
                encoding="utf-8-sig", errors="replace")
            audit = parse_winget_upgrade(text)
        else:
            audit = collect_app_updates()
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(audit, indent=2) + "\n",
                           encoding="utf-8")
        print(json.dumps(audit, indent=2) if args.json
              else format_audit(audit))
        if args.out and not args.json:
            print(f"Wrote {args.out}")
        return 0

    if args.cmd == "battery":
        from .battery import (build_battery_audit, collect_battery,
                              format_audit as format_battery,
                              parse_battery_cim,
                              parse_battery_report_xml)
        if args.from_file:
            text = Path(args.from_file).read_text(
                encoding="utf-8-sig", errors="replace")
            raw = (parse_battery_report_xml(text)
                   if text.lstrip().startswith("<")
                   else parse_battery_cim(text))
            audit = build_battery_audit(raw, source="file")
        else:
            audit = collect_battery()
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(audit, indent=2) + "\n",
                           encoding="utf-8")
        print(json.dumps(audit, indent=2) if args.json
              else format_battery(audit))
        if args.out and not args.json:
            print(f"Wrote {args.out}")
        return 0

    if args.cmd == "wifi":
        from .wifi import (collect_wifi_sample, format_sample,
                           parse_netsh_interfaces, redact_sample)
        if args.from_file:
            sample = parse_netsh_interfaces(
                Path(args.from_file).read_text(
                    encoding="utf-8-sig", errors="replace"))
        else:
            sample = collect_wifi_sample()
        shown = redact_sample(sample) if args.redact else sample
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            # The file on disk is local, like the other results;
            # --redact still wins when the user asked for it.
            out.write_text(json.dumps(shown, indent=2) + "\n",
                           encoding="utf-8")
        print(json.dumps(shown, indent=2) if args.json
              else format_sample(sample, redact=args.redact))
        if args.out and not args.json:
            print(f"Wrote {args.out}")
        return 0

    if args.cmd == "history":
        from .history import (HistoryError, delete_history,
                              drift_report as history_drift,
                              export_history, load_history,
                              monthly_summary, record_audit)
        work = Path(args.work_dir)
        try:
            if args.history_cmd == "record":
                result = record_audit(work)
                print(result["message"])
                return 0
            if args.history_cmd == "delete":
                if not args.confirm:
                    print("Refused: deleting history needs --confirm. "
                          "It removes only "
                          "backups\\history\\history.json in the "
                          "WinTune folder. Nothing was deleted.")
                    return 1
                gone = delete_history(work)
                print("History deleted. Future checks start a fresh "
                      "history; nothing else was touched."
                      if gone else
                      "No history file found -- nothing to delete.")
                return 0
            store = load_history(work)
            if args.history_cmd == "export":
                text = json.dumps(export_history(store), indent=2)
                if args.out:
                    Path(args.out).write_text(text + "\n",
                                              encoding="utf-8")
                    print(f"Redacted history export written to "
                          f"{args.out} (grades/metrics/fix names "
                          "only -- no paths, usernames or IPs).")
                else:
                    print(text)
                return 0
            summary = monthly_summary(store)
            if args.history_cmd == "drift":
                items = history_drift(store.get("entries") or [])
                if not items:
                    print("Nothing drifted since your previous "
                          "check (or not enough history yet -- "
                          "run WinTune again in a few days).")
                for item in items:
                    print(f"- {item['title']}: {item['detail']}")
                return 0
            # show
            for line in summary["lines"]:
                print(line)
            for entry in (store.get("entries") or [])[-10:]:
                overall = entry.get("overall") or {}
                mods = ", ".join(
                    f"{k} {(v or {}).get('grade')}"
                    for k, v in (entry.get("modules") or {}).items())
                print(f"  {entry.get('timestamp')}  "
                      f"{overall.get('grade')} "
                      f"({overall.get('score')}/100)  {mods}")
            print("Stored only on this PC at "
                  "backups\\history\\history.json. Nothing is "
                  "uploaded, ever.")
            return 0
        except HistoryError as exc:
            print(str(exc))
            return 1

    if args.cmd == "bridge":
        import webbrowser
        from .bridge import serve_bridge
        dash = Path(args.dashboard)
        if not dash.is_file():
            print(f"Dashboard not found: {dash}")
            return 1
        work = Path(args.work_dir).resolve()
        # Fixed relaunch argv for the dashboard's "Reopen WinTune
        # with permission" button: same bridge, same results file,
        # no collectors re-run. Built here, never from the browser.
        import sys as _sys
        relaunch_argv = [_sys.executable, "-m", "wintune_next",
                         "bridge", "--work-dir", str(work),
                         "--dashboard", str(dash.resolve())]
        serve_bridge(work,
                     dash.read_text(encoding="utf-8"),
                     open_browser=None if args.no_open
                     else webbrowser.open,
                     relaunch_argv=relaunch_argv)
        return 0

    if args.cmd == "profile":
        return _cmd_profile(args)
    if args.cmd == "declarative-profile":
        return _cmd_declarative_profile(args)
    if args.cmd == "report":
        return _cmd_report(args)
    if args.cmd == "evidence":
        return _cmd_evidence(args)
    if args.cmd in ("memory-audit", "storage-analyze", "storage-plan",
                    "documents-analyze", "documents-plan",
                    "drive-analyze", "drive-plan",
                    "duplicates-analyze", "duplicates-plan",
                    "duplicates-myths", "relocate-plan", "merge-plan",
                    "photos-plan",
                    "memory-myths", "storage-myths",
                    "process-audit", "process-myths",
                    "boot-audit", "boot-myths"):
        return _cmd_memory_storage(args)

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
        if args.action == "import":
            try:
                bundle = import_bundle(args.bundle)
            except BundleError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Bundle '{bundle.get('name')}' OK: format "
                  f"v{bundle.get('bundle_version', bundle.get('schema_version'))}, "
                  f"{len(bundle.get('apps', []))} apps, profiles "
                  f"{bundle.get('profiles') or []}.")
            return 0
        bundle = read_json(args.bundle)
        if args.action == "round-trip":
            check = round_trip_validate(bundle)
            print("Round-trip OK: bundle survives export/import "
                  "unchanged." if check["ok"] else
                  "\n".join(check["problems"]))
            return 0 if check["ok"] else 1
        if args.action == "export":
            if not args.out:
                print("bundle export needs --out PATH", file=sys.stderr)
                return 2
            try:
                written = export_bundle(bundle, args.out)
            except BundleError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Bundle exported to {written}")
            return 0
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
