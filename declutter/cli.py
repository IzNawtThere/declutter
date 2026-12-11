"""Command-line interface for Declutter."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .config import (
    DEFAULT_CONFIG_PATH,
    is_forbidden_path,
    load_config,
    save_config,
)
from .engine import DeclutterEngine, format_size
from .journal import Journal
from .licensing import LicenseManager
from .macos import (
    APP_BUNDLE_PATH,
    get_screenshot_location,
    install_launch_agent,
    launch_agent_status,
    send_notification,
    set_screenshot_location,
    uninstall_launch_agent,
)
from .models import WatchedFolder
from .server import serve_forever
from .site_builder import DEFAULT_DOMAIN, DEFAULT_SITE_OUT, build_site, serve_site
from .smart_rename import SmartRenameEngine

# ANSI helpers (auto-disabled if stdout is not a TTY)
_TTY = sys.stdout.isatty()
C_RESET = "\033[0m" if _TTY else ""
C_BOLD = "\033[1m" if _TTY else ""
C_DIM = "\033[2m" if _TTY else ""
C_RED = "\033[31m" if _TTY else ""
C_GREEN = "\033[32m" if _TTY else ""
C_YELLOW = "\033[33m" if _TTY else ""
C_BLUE = "\033[34m" if _TTY else ""
C_MAGENTA = "\033[35m" if _TTY else ""
C_CYAN = "\033[36m" if _TTY else ""


def _shorten(path_str: str | None) -> str:
    if not path_str:
        return "—"
    home = str(Path.home())
    return path_str.replace(home, "~", 1) if path_str.startswith(home) else path_str


def _print_scan_summary(report_dict: dict[str, Any], show_items: bool = False, action_filter: str | None = None, limit: int = 120) -> None:
    s = report_dict["summary"]
    print(f"\n{C_BOLD}Declutter Scan Report{C_RESET} {C_DIM}({report_dict['duration_ms']} ms){C_RESET}")
    for f in report_dict["folders_scanned"]:
        print(f"  • {C_CYAN}{f['name']}{C_RESET}: {f['item_count']} items ({format_size(f['total_bytes'])}) — {_shorten(f['path'])}")

    for w in report_dict.get("warnings", []):
        print(f"  {C_YELLOW}⚠ {w}{C_RESET}")

    print(
        f"\n  {C_RED}Trash (reclaimable):{C_RESET} {s['counts']['trash']} items ({format_size(s['reclaimable_bytes'])})\n"
        f"  {C_BLUE}Classify / Move:    {C_RESET} {s['counts']['move']} items ({format_size(s['bytes_by_action']['move'])})\n"
        f"  {C_YELLOW}Needs Review:       {C_RESET} {s['counts']['review']} items\n"
        f"  {C_DIM}Keep in Place:      {C_RESET} {s['counts']['keep']} items\n"
        f"  {C_MAGENTA}Protected Vault:    {C_RESET} {s['protected_count']} items (shielded from auto-trash)"
    )

    if s["categories"]:
        print(f"\n{C_BOLD}Category Breakdown:{C_RESET}")
        for c in s["categories"]:
            acts = ", ".join(f"{k}:{v}" for k, v in c["actions"].items())
            print(f"  {c['category']:30s} {c['count']:4d} items  {format_size(c['size_bytes']):>10s}  {C_DIM}[{acts}]{C_RESET}")

    dups = report_dict.get("duplicate_groups", [])
    if dups:
        print(f"\n{C_BOLD}Exact SHA-256 Duplicates ({len(dups)} groups, {format_size(s['duplicate_wasted_bytes'])} wasted):{C_RESET}")
        for g in dups:
            dup_names = ", ".join(Path(p).name for p in g["duplicate_paths"])
            print(f"  • Keep {C_GREEN}{g['keep_name']}{C_RESET} | Trash {C_RED}{dup_names}{C_RESET} ({format_size(g['wasted_bytes'])})")

    chains = report_dict.get("version_chains", [])
    if chains:
        print(
            f"\n{C_BOLD}Superseded Version Chains (advisory — {len(chains)} families, "
            f"{format_size(s['version_chain_reclaimable_bytes'])} optional savings):{C_RESET}"
        )
        for ch in chains[:10]:
            print(
                f"  • Latest: {C_GREEN}{ch['latest_name']}{C_RESET} "
                f"({len(ch['older_items'])} older versions = {format_size(ch['reclaimable_bytes'])})"
            )

    if show_items:
        items = report_dict["items"]
        if action_filter and action_filter != "all":
            items = [i for i in items if i["action"] == action_filter]
        else:
            items = [i for i in items if i["action"] in ("trash", "move", "review")]

        print(f"\n{C_BOLD}Planned Actions ({len(items)} shown, max {limit}):{C_RESET}")
        for it in items[:limit]:
            act = it["action"]
            color = C_RED if act == "trash" else C_BLUE if act == "move" else C_YELLOW
            prot = f" {C_MAGENTA}[PROTECTED]{C_RESET}" if it["protected"] else ""
            target = "macOS Trash" if act == "trash" else _shorten(it.get("destination_path"))
            print(
                f"  {color}{act.upper():6s}{C_RESET} {format_size(it['size_bytes']):>9s}  "
                f"{it['name']}{prot}\n"
                f"         {C_DIM}{it['category']} -> {target} ({it['rule_id']}){C_RESET}"
            )


def cmd_scan(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    engine = DeclutterEngine(cfg)
    folder_ids = args.folder or None
    report = engine.scan(folder_ids=folder_ids)
    data = report.to_dict()
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        _print_scan_summary(
            data,
            show_items=args.verbose or args.command == "preview",
            action_filter=getattr(args, "action", None),
            limit=getattr(args, "limit", 120),
        )
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    journal = Journal()
    engine = DeclutterEngine(cfg, journal)
    report = engine.scan(folder_ids=args.folder or None)

    items = report.items
    if args.category:
        cats = {c.lower() for c in args.category}
        items = [i for i in items if i.category.lower() in cats]
    if args.trash_only:
        items = [i for i in items if i.action == "trash"]
    elif args.move_only:
        items = [i for i in items if i.action == "move"]

    eligible = [
        i
        for i in items
        if i.action in ("move", "trash")
        and (not args.safe_only or (i.auto_apply and not (i.protected and i.action == "trash")))
    ]

    if not eligible:
        print("Nothing to apply matching the specified filters.")
        return 0

    move_cnt = sum(1 for i in eligible if i.action == "move")
    trash_cnt = sum(1 for i in eligible if i.action == "trash")
    trash_bytes = sum(i.size_bytes for i in eligible if i.action == "trash")

    if args.dry_run:
        res = engine.apply(eligible, mode="cli_dry_run", dry_run=True, safe_only=args.safe_only)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(
                f"{C_CYAN}[DRY RUN]{C_RESET} Would classify/move {move_cnt} items and "
                f"move {trash_cnt} items ({format_size(trash_bytes)}) to macOS Trash."
            )
        return 0

    if not args.yes:
        print(
            f"About to classify/move {C_BLUE}{move_cnt}{C_RESET} items and move "
            f"{C_RED}{trash_cnt}{C_RESET} items ({format_size(trash_bytes)}) to macOS Trash (reversible)."
        )
        ans = input("Proceed? [y/N] ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted — no files were modified.")
            return 1

    res = engine.apply(
        eligible,
        mode="cli_safe" if args.safe_only else "cli_manual",
        dry_run=False,
        safe_only=args.safe_only,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(
            f"{C_GREEN}✓ Complete{C_RESET} (run_id={res['run_id']}): "
            f"{res['moved']} moved · {res['trashed']} trashed ({format_size(res['reclaimed_bytes'])}) · "
            f"{res['failed']} failed"
        )
        print(f"  To reverse this entire run: {C_BOLD}declutter undo --run {res['run_id']}{C_RESET}")
    return 0 if res["failed"] == 0 else 2


def cmd_undo(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    journal = Journal()
    engine = DeclutterEngine(cfg, journal)
    if args.op:
        res = engine.undo_operation(args.op)
    else:
        res = engine.undo_run(args.run)
    if args.json:
        print(json.dumps(res, indent=2))
    elif res.get("ok"):
        if "restored" in res:
            print(f"{C_GREEN}✓ Undid {res['run_id']}:{C_RESET} restored {res['restored']} items.")
        else:
            print(f"{C_GREEN}✓ Restored{C_RESET} to {_shorten(res.get('restored_to'))}")
    else:
        print(f"{C_RED}✗ Undo failed:{C_RESET} {res.get('error', 'Some items could not be restored')}")
        return 1
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    journal = Journal()
    runs = journal.list_runs(limit=args.limit, include_dry_runs=args.all)
    if args.json:
        print(json.dumps({"runs": runs}, indent=2))
        return 0
    if not runs:
        print("No recorded runs yet.")
        return 0
    print(f"\n{C_BOLD}Declutter Run History:{C_RESET}")
    for r in runs:
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["started_at"]))
        status = f"{r['undoable_count']} undoable" if r["undoable_count"] else "undone/empty"
        print(
            f"  {C_CYAN}{r['run_id']}{C_RESET}  {ts}  [{r['mode']}]  "
            f"moved:{r['moved_count']}  trashed:{r['trashed_count']} ({format_size(r['reclaimed_bytes'])})  "
            f"{C_DIM}({status}){C_RESET}"
        )
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    engine = DeclutterEngine(cfg)
    res = engine.explain_path(args.path)
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    d = res["decision"]
    print(f"\n{C_BOLD}Explain:{C_RESET} {d['name']}")
    print(f"  Action:    {d['action'].upper()}")
    print(f"  Category:  {d['category']}")
    print(f"  Rule:      {d['rule_name']} ({d['rule_id']})")
    print(f"  Reason:    {d['reason']}")
    print(f"  Protected: {'Yes' if d['protected'] else 'No'}")
    if d.get("destination_path"):
        print(f"  Dest:      {_shorten(d['destination_path'])}")
    if d.get("signals"):
        print(f"  Signals:   {', '.join(d['signals'])}")
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    rules = sorted(cfg.rules, key=lambda r: r.priority)
    if args.json:
        print(json.dumps([r.to_dict() for r in rules], indent=2))
        return 0
    print(f"\n{C_BOLD}Declutter Rules ({len(rules)}) — {DEFAULT_CONFIG_PATH}:{C_RESET}")
    for r in rules:
        flag = f"{C_GREEN}ON {C_RESET}" if r.enabled else f"{C_DIM}OFF{C_RESET}"
        prot = f" {C_MAGENTA}[PROTECTED]{C_RESET}" if r.protected else ""
        auto = "auto" if r.auto_apply else "manual"
        print(f"  P{r.priority:02d} [{flag}] {r.action.upper():6s} ({auto:6s}) {r.name}{prot}")
        print(f"       {C_DIM}{r.id} -> {r.category} ({r.destination or 'Trash'}){C_RESET}")
    return 0


def cmd_folders(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config) if args.config else None
    cfg = load_config(cfg_path)
    if args.folders_action == "list":
        for f in cfg.folders:
            flag = "ON " if f.enabled else "OFF"
            print(f"  [{flag}] {f.id:15s} {f.name:18s} {_shorten(f.path)} -> {_shorten(f.destination_root or f.path + '/_Sorted')}")
        return 0
    if args.folders_action == "add":
        target = str(Path(args.path).expanduser().resolve())
        forbidden, reason = is_forbidden_path(target)
        if forbidden:
            print(f"{C_RED}Blocked:{C_RESET} {reason}", file=sys.stderr)
            return 1
        fid = args.id or Path(target).name.lower().replace(" ", "_")
        cfg.folders.append(
            WatchedFolder(
                id=fid,
                name=args.name or Path(target).name,
                path=target,
                enabled=True,
                destination_root=args.dest or "",
            )
        )
        save_config(cfg, cfg_path)
        print(f"{C_GREEN}✓ Added watched folder:{C_RESET} {target}")
        return 0
    if args.folders_action == "remove":
        before = len(cfg.folders)
        cfg.folders = [f for f in cfg.folders if f.id != args.id]
        if len(cfg.folders) == before:
            print(f"Folder id not found: {args.id}", file=sys.stderr)
            return 1
        save_config(cfg, cfg_path)
        print(f"{C_GREEN}✓ Removed folder:{C_RESET} {args.id}")
        return 0
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    journal = Journal()
    interval = max(5, int(args.interval))
    mode = "safe_auto" if args.apply else "dry_run"
    print(f"Watching {[f.name for f in cfg.folders if f.enabled]} every {interval}s (mode={mode}). Press Ctrl+C to stop.")
    try:
        while True:
            cfg = load_config(Path(args.config) if args.config else None)
            engine = DeclutterEngine(cfg, journal)
            report = engine.scan(respect_cooldown=True)
            actionable = [i for i in report.items if i.auto_apply and i.action in ("move", "trash")]
            if actionable:
                if args.apply:
                    res = engine.apply(actionable, mode="watch_auto", dry_run=False, safe_only=True)
                    if res["moved"] or res["trashed"]:
                        print(f"[{time.strftime('%H:%M:%S')}] Applied: {res['moved']} moved, {res['trashed']} trashed ({format_size(res['reclaimed_bytes'])})")
                        if cfg.automation.notify_on_run:
                            send_notification("Declutter Auto-Watch", f"{res['moved']} sorted · {res['trashed']} trashed", f"Reclaimed {format_size(res['reclaimed_bytes'])}")
                else:
                    print(f"[{time.strftime('%H:%M:%S')}] Dry-run: {len(actionable)} safe items ready")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped watch.")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config) if args.config else None
    cfg = load_config(cfg_path)
    if args.daemon_action == "status":
        st = launch_agent_status()
        if args.json:
            print(json.dumps(st, indent=2))
        else:
            state_str = f"{C_GREEN}RUNNING{C_RESET}" if st["loaded"] else f"{C_DIM}STOPPED{C_RESET}"
            print(f"LaunchAgent ({st['label']}): {state_str}")
            print(f"  Installed: {st['installed']} ({st['plist_path']})")
            if st.get("interval_seconds"):
                print(f"  Interval:  {int(st['interval_seconds']) // 60} min")
        return 0

    if args.daemon_action == "install":
        mode = args.mode
        watch_paths = (
            [str(Path(f.path).expanduser()) for f in cfg.folders if f.enabled]
            if args.watch
            else None
        )
        cfg.automation.mode = mode
        cfg.automation.schedule_interval_minutes = args.interval
        cfg.automation.watch_enabled = bool(args.watch)
        save_config(cfg, cfg_path)
        st = install_launch_agent(interval_minutes=args.interval, watch_paths=watch_paths, mode=mode)
        print(json.dumps(st, indent=2) if args.json else f"{C_GREEN}✓ Installed LaunchAgent{C_RESET} (mode={mode}, every {args.interval}m)")
        return 0

    if args.daemon_action == "uninstall":
        cfg.automation.mode = "manual"
        cfg.automation.watch_enabled = False
        save_config(cfg, cfg_path)
        st = uninstall_launch_agent()
        print(json.dumps(st, indent=2) if args.json else f"{C_GREEN}✓ Uninstalled LaunchAgent{C_RESET}")
        return 0

    if args.daemon_action == "run":
        mode = args.mode or cfg.automation.mode
        journal = Journal()
        engine = DeclutterEngine(cfg, journal)
        report = engine.scan(respect_cooldown=True)
        actionable = [i for i in report.items if i.auto_apply and i.action in ("move", "trash")]
        if mode == "safe_auto":
            res = engine.apply(actionable, mode="scheduled_auto", dry_run=False, safe_only=True)
            if (res["moved"] or res["trashed"]) and cfg.automation.notify_on_run:
                send_notification(
                    "Declutter Scheduled Run",
                    f"{res['moved']} sorted · {res['trashed']} trashed",
                    f"Reclaimed {format_size(res['reclaimed_bytes'])} (Undo available)",
                )
        else:
            trash_bytes = sum(i.size_bytes for i in actionable if i.action == "trash")
            if actionable and cfg.automation.notify_on_run:
                send_notification(
                    "Declutter Preview Ready",
                    f"{len(actionable)} items ready to tidy",
                    f"{format_size(trash_bytes)} reclaimable — open Declutter to review",
                )
        return 0
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    if args.app and APP_BUNDLE_PATH.exists():
        subprocess.run(["open", str(APP_BUNDLE_PATH)], check=False)
        return 0
    serve_forever(
        port=args.port,
        open_browser=not args.no_open,
        emit_ready_banner=args.ready_banner,
        config_path=Path(args.config) if args.config else None,
    )
    return 0


def cmd_screenshots(args: argparse.Namespace) -> int:
    if not args.set:
        print(f"Current macOS screenshot save folder: {get_screenshot_location()}")
        print("To redirect screenshots off Desktop, run: declutter screenshots --set ~/Pictures/Screenshots")
        return 0
    forbidden, reason = is_forbidden_path(args.set)
    if forbidden:
        print(f"{C_RED}Blocked:{C_RESET} {reason}", file=sys.stderr)
        return 1
    ok, info = set_screenshot_location(args.set)
    if ok:
        print(f"{C_GREEN}✓ macOS screenshots will now save to:{C_RESET} {info}")
        return 0
    print(f"{C_RED}Failed:{C_RESET} {info}", file=sys.stderr)
    return 1


def cmd_rename(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    journal = Journal()
    lm = LicenseManager(cfg.license)
    sr = SmartRenameEngine(cfg, journal, lm)
    preview = sr.preview(
        paths=args.paths or None,
        folder_ids=args.folder or None,
        auto_file=not args.in_place,
        provider=args.provider,
        limit=args.limit,
    )
    proposals = preview["proposals"]
    if args.json and (not args.apply or args.dry_run):
        print(json.dumps(preview, indent=2))
        return 0

    if not args.json:
        print(f"\n{C_BOLD}Smart Rename & Auto-File Preview{C_RESET} ({len(proposals)} proposals)")
        for b in preview.get("blocked", []):
            print(f"  {C_MAGENTA}[BLOCKED]{C_RESET} {b['name']}: {b['reason']}")
        for err in preview.get("errors", []):
            print(f"  {C_YELLOW}[SKIP]{C_RESET}    {err['name']}: {err['error']}")
        for pr in proposals:
            print(
                f"  {C_BLUE}{pr['original_name']}{C_RESET} -> {C_GREEN}{pr['proposed_name']}{C_RESET}\n"
                f"     {C_DIM}{_shorten(pr['collision_resolved_path'])} [{pr['provider']}] · {pr['reason']}{C_RESET}"
            )

    if not proposals:
        return 0

    if args.dry_run or not args.apply:
        if not args.json:
            print(f"\n{C_CYAN}[DRY RUN]{C_RESET} No files modified. Pass --apply to execute (1-click Undo recorded).")
        return 0

    if not args.yes:
        ans = input(f"\nRename & file {len(proposals)} files? [y/N] ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted — no files were modified.")
            return 1

    res = sr.apply(proposals, dry_run=False)
    if args.json:
        print(json.dumps(res, indent=2))
    elif not res.get("ok"):
        print(f"{C_RED}✗ Smart Rename failed:{C_RESET} {res.get('error', 'Unknown error')}", file=sys.stderr)
        return 1
    else:
        print(f"{C_GREEN}✓ Renamed & filed {res['renamed']} files{C_RESET} (run_id={res['run_id']})")
        print(f"  To reverse: {C_BOLD}declutter undo --run {res['run_id']}{C_RESET}")
    return 0


def cmd_license(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    journal = Journal()
    lm = LicenseManager(cfg.license)
    if args.license_action == "status":
        ent = lm.entitlements(journal)
        if args.json:
            print(json.dumps(ent, indent=2))
        else:
            lic = ent["license"]
            print(f"\n{C_BOLD}Declutter Pro License{C_RESET}")
            print(f"  Tier:        {ent['tier'].upper()} ({lic['plan']})")
            print(f"  Status:      {lic['status']}")
            if lic.get("key_masked"):
                print(f"  Key:         {lic['key_masked']}")
            if ent["smart_rename_unlimited"]:
                print("  SmartRename: Unlimited")
            else:
                print(
                    f"  SmartRename: {ent['smart_rename_remaining']}/{ent['smart_rename_free_limit']} "
                    "free remaining (Core Declutter is always free)"
                )
        return 0

    if args.license_action == "activate":
        res = lm.activate(args.key)
        if args.json:
            print(json.dumps(res, indent=2))
        elif res.get("ok"):
            print(f"{C_GREEN}✓ License activated{C_RESET} ({res['license']['plan']})")
        else:
            print(f"{C_RED}✗ Activation failed:{C_RESET} {res.get('error')}", file=sys.stderr)
            return 1
        return 0

    if args.license_action == "validate":
        res = lm.validate(force_online=True)
        print(json.dumps(res, indent=2) if args.json else f"Status: {res['license']['status']}")
        return 0 if res.get("ok") else 1

    if args.license_action == "deactivate":
        res = lm.deactivate()
        print(json.dumps(res, indent=2) if args.json else f"{C_GREEN}✓ License deactivated — reverted to Local Free mode{C_RESET}")
        return 0
    return 0


def cmd_site(args: argparse.Namespace) -> int:
    if args.site_action == "build":
        res = build_site(
            Path(args.output).expanduser() if args.output else DEFAULT_SITE_OUT,
            domain=args.domain,
        )
        print(json.dumps(res, indent=2) if args.json else f"{C_GREEN}✓ Built static GEO/SEO site in {res['output_dir']}{C_RESET}")
        return 0
    if args.site_action == "serve":
        serve_site(
            Path(args.dir).expanduser() if args.dir else DEFAULT_SITE_OUT,
            port=args.port,
        )
        return 0
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="declutter",
        description="Declutter — Smart macOS file classification, safe cleanup & transactional undo.",
    )
    p.add_argument("--version", action="version", version=f"declutter {__version__}")
    p.add_argument("--config", help="Optional custom config JSON path")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    sub = p.add_subparsers(dest="command", required=True)

    # scan & preview
    for cmd_name, help_txt in (
        ("scan", "Read-only scan & clutter summary (modifies nothing)"),
        ("preview", "Detailed dry-run list of every planned move/trash action"),
    ):
        sp = sub.add_parser(cmd_name, help=help_txt)
        sp.add_argument("-f", "--folder", action="append", help="Filter to specific folder id (e.g. downloads, desktop)")
        sp.add_argument("-v", "--verbose", action="store_true", help="Show individual planned items")
        sp.add_argument("--action", choices=["all", "trash", "move", "review", "keep"], default="all")
        sp.add_argument("--limit", type=int, default=120)
        sp.set_defaults(func=cmd_scan)

    # apply
    ap = sub.add_parser("apply", help="Execute planned classification & safe Trash cleanup")
    ap.add_argument("-f", "--folder", action="append", help="Limit to folder id")
    ap.add_argument("-c", "--category", action="append", help="Limit to specific category name")
    ap.add_argument("--dry-run", action="store_true", help="Simulate without moving or trashing files")
    ap.add_argument("--safe-only", action="store_true", help="Only apply rules marked auto_apply=true (skips review/protected)")
    ap.add_argument("--trash-only", action="store_true", help="Only execute Trash rules")
    ap.add_argument("--move-only", action="store_true", help="Only execute Move/Classify rules")
    ap.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation prompt")
    ap.set_defaults(func=cmd_apply)

    # undo
    up = sub.add_parser("undo", help="Reverse a previous run or single operation (even from macOS Trash)")
    up.add_argument("--run", help="Specific run_id to undo (defaults to most recent undoable run)")
    up.add_argument("--op", help="Specific op_id to undo")
    up.set_defaults(func=cmd_undo)

    # history
    hp = sub.add_parser("history", help="Show past runs and undo availability")
    hp.add_argument("--limit", type=int, default=20)
    hp.add_argument("--all", action="store_true", help="Include dry runs")
    hp.set_defaults(func=cmd_history)

    # explain
    ep = sub.add_parser("explain", help="Explain how Declutter classifies a specific file path")
    ep.add_argument("path", help="File path or hypothetical filename")
    ep.set_defaults(func=cmd_explain)

    # rules
    rp = sub.add_parser("rules", help="List configured classification and cleanup rules")
    rp.set_defaults(func=cmd_rules)

    # folders
    fp = sub.add_parser("folders", help="Manage watched folders")
    fsub = fp.add_subparsers(dest="folders_action", required=True)
    fsub.add_parser("list", help="List watched folders")
    fadd = fsub.add_parser("add", help="Add a watched folder")
    fadd.add_argument("path", help="Path to folder")
    fadd.add_argument("--id", help="Folder identifier")
    fadd.add_argument("--name", help="Display name")
    fadd.add_argument("--dest", help="Optional custom sorted destination root")
    frem = fsub.add_parser("remove", help="Remove a watched folder by id")
    frem.add_argument("id", help="Folder id")
    fp.set_defaults(func=cmd_folders)

    # watch
    wp = sub.add_parser("watch", help="Continuously watch configured folders")
    wp.add_argument("--interval", type=int, default=30, help="Poll interval seconds")
    wp.add_argument("--apply", action="store_true", help="Auto-apply safe rules (default is dry-run)")
    wp.set_defaults(func=cmd_watch)

    # daemon
    dp = sub.add_parser("daemon", help="Manage macOS launchd background agent")
    dsub = dp.add_subparsers(dest="daemon_action", required=True)
    dsub.add_parser("status", help="Show LaunchAgent status")
    dinst = dsub.add_parser("install", help="Install & enable LaunchAgent")
    dinst.add_argument("--mode", choices=["dry_run", "safe_auto"], default="dry_run")
    dinst.add_argument("--interval", type=int, default=60, help="Schedule interval in minutes")
    dinst.add_argument("--watch", action="store_true", help="Also trigger via macOS WatchPaths")
    dsub.add_parser("uninstall", help="Unload and remove LaunchAgent")
    drun = dsub.add_parser("run", help="Execute one background run (invoked by launchd)")
    drun.add_argument("--mode", choices=["dry_run", "safe_auto"])
    dp.set_defaults(func=cmd_daemon)

    # ui
    uip = sub.add_parser("ui", help="Launch the interactive Declutter dashboard")
    uip.add_argument("--port", type=int, default=0, help="Loopback port (0 = automatic)")
    uip.add_argument("--no-open", action="store_true", help="Do not auto-open browser")
    uip.add_argument("--ready-banner", action="store_true", help=argparse.SUPPRESS)
    uip.add_argument("--app", action="store_true", help="Open native Declutter.app instead of browser")
    uip.set_defaults(func=cmd_ui)

    # screenshots
    scp = sub.add_parser("screenshots", help="Inspect or change macOS default screenshot folder")
    scp.add_argument("--set", help="Set macOS screenshot destination (e.g. ~/Pictures/Screenshots)")
    scp.set_defaults(func=cmd_screenshots)

    # rename (Smart Rename & Auto-File)
    rnp = sub.add_parser("rename", help="Preview or apply Smart Rename & Auto-File on messy PDFs/screenshots")
    rnp.add_argument("paths", nargs="*", help="Optional explicit PDF/image paths to inspect")
    rnp.add_argument("-f", "--folder", action="append", help="Filter to folder id")
    rnp.add_argument("--provider", choices=["auto", "anthropic", "pro_relay", "local"], default=None)
    rnp.add_argument("--in-place", action="store_true", help="Rename in place instead of auto-filing into category folders")
    rnp.add_argument("--dry-run", action="store_true", help="Preview only (default unless --apply is passed)")
    rnp.add_argument("--apply", action="store_true", help="Execute renames and record 1-click Undo in SQLite")
    rnp.add_argument("--limit", type=int, default=20)
    rnp.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    rnp.set_defaults(func=cmd_rename)

    # license
    lp = sub.add_parser("license", help="Manage Declutter Pro Paddle license activation")
    lsub = lp.add_subparsers(dest="license_action", required=True)
    lsub.add_parser("status", help="Show license tier and Free Smart Rename quota")
    lact = lsub.add_parser("activate", help="Activate a Paddle license key")
    lact.add_argument("key", help="Paddle license key")
    lsub.add_parser("validate", help="Re-validate active license online")
    lsub.add_parser("deactivate", help="Deactivate license from this Mac")
    lp.set_defaults(func=cmd_license)

    # site (GEO/SEO SSR static site)
    sp_site = sub.add_parser("site", help="Build or preview the static GEO/SEO marketing site")
    ssub = sp_site.add_subparsers(dest="site_action", required=True)
    sbld = ssub.add_parser("build", help="Generate static HTML, robots.txt, sitemap.xml, and llms.txt")
    sbld.add_argument("--output", help="Output directory (defaults to repo site/)")
    sbld.add_argument("--domain", default=DEFAULT_DOMAIN, help="Canonical site origin URL")
    ssrv = ssub.add_parser("serve", help="Serve the generated site locally with clean URLs")
    ssrv.add_argument("--dir", help="Site directory to serve")
    ssrv.add_argument("--port", type=int, default=8787)
    sp_site.set_defaults(func=cmd_site)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
