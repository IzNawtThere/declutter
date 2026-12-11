"""Secure loopback HTTP API server & web UI host for Declutter."""
from __future__ import annotations

import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import (
    DEFAULT_CONFIG_PATH,
    default_rules,
    is_forbidden_path,
    load_config,
    save_config,
    validate_folders,
)
from .engine import DeclutterEngine, format_size
from .journal import Journal
from .licensing import LicenseManager, TransportFn
from .macos import (
    find_trash_helper,
    get_screenshot_location,
    install_launch_agent,
    launch_agent_status,
    quick_look,
    reveal_in_finder,
    send_notification,
    set_screenshot_location,
    uninstall_launch_agent,
)
from .models import AppConfig, PlannedAction, ScanReport
from .smart_rename import (
    ExtractorFn,
    SmartRenameEngine,
    SmartRenameProposal,
    VisionTransportFn,
    anthropic_key_status,
    clear_anthropic_api_key,
    set_anthropic_api_key,
)

WEB_DIR = Path(__file__).resolve().parent / "web"


class DeclutterState:
    def __init__(
        self,
        config_path: Path | None = None,
        journal_path: Path | None = None,
        trash_dir_override: Path | None = None,
        token: str | None = None,
        license_path: Path | None = None,
        license_transport: TransportFn | None = None,
        vision_transport: VisionTransportFn | None = None,
        smart_rename_extractor: ExtractorFn | None = None,
        use_keychain: bool | None = None,
    ):
        self.config_path = config_path
        self.journal = Journal(journal_path)
        self.trash_dir_override = trash_dir_override
        self.token = token or secrets.token_urlsafe(32)
        self.license_path = license_path
        self.license_transport = license_transport
        self.vision_transport = vision_transport
        self.smart_rename_extractor = smart_rename_extractor
        self.use_keychain = use_keychain
        self.lock = threading.RLock()
        self.config: AppConfig = load_config(self.config_path)
        self.last_report: ScanReport | None = None
        self.last_rename_proposals: list[SmartRenameProposal] = []

    def engine(self) -> DeclutterEngine:
        return DeclutterEngine(
            self.config,
            self.journal,
            trash_dir_override=self.trash_dir_override,
        )

    def license_manager(self) -> LicenseManager:
        return LicenseManager(
            self.config.license,
            license_path=self.license_path,
            use_keychain=self.use_keychain,
        )

    def smart_rename_engine(self) -> SmartRenameEngine:
        return SmartRenameEngine(
            self.config,
            self.journal,
            self.license_manager(),
            vision_transport=self.vision_transport,
            extractor=self.smart_rename_extractor,
        )

    def reload_config(self) -> AppConfig:
        with self.lock:
            self.config = load_config(self.config_path)
            return self.config

    def run_scan(self, folder_ids: list[str] | None = None) -> ScanReport:
        with self.lock:
            report = self.engine().scan(folder_ids=folder_ids)
            self.last_report = report
            return report


def _is_local_host(host_header: str) -> bool:
    if not host_header:
        return False
    host = host_header.split(":", 1)[0].strip().lower()
    return host in ("127.0.0.1", "localhost", "[::1]")


def _ai_suggest_metadata_only(items: list[dict[str, Any]], categories: list[str], ai_cmd: str = "claude") -> dict[str, Any]:
    """Optional opt-in AI classifier using ONLY safe metadata (never file contents, never protected files)."""
    exe = shutil.which(ai_cmd)
    if not exe:
        return {"ok": False, "error": f"AI CLI '{ai_cmd}' not found on PATH"}

    safe_batch = []
    for it in items[:25]:
        if it.get("protected"):
            continue
        safe_batch.append(
            {
                "id": it.get("id"),
                "name": it.get("name"),
                "extension": it.get("extension"),
                "size": format_size(int(it.get("size_bytes", 0))),
                "age_days": it.get("age_days"),
                "folder": it.get("folder_name"),
            }
        )

    if not safe_batch:
        return {"ok": True, "suggestions": [], "note": "No eligible non-protected items to classify"}

    prompt = (
        "You are a macOS file organizer. Based ONLY on filename/extension/size/age metadata below, "
        "suggest a clean action ('move', 'trash', or 'keep'), a category from the existing categories "
        "(or a concise new one), and a 1-sentence reason. Never suggest 'trash' for personal, legal, "
        "financial, or irreplaceable work files.\n"
        f"Existing categories: {json.dumps(categories)}\n"
        f"Files: {json.dumps(safe_batch)}\n"
        "Respond with ONLY a JSON array of objects: "
        '[{"id": "...", "action": "move|trash|keep", "category": "...", "reason": "..."}]'
    )
    try:
        proc = subprocess.run(
            [exe, "-p", prompt],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or proc.stdout).strip()[:400]}
        text = proc.stdout.strip()
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end == -1:
            return {"ok": False, "error": "AI response did not contain JSON array"}
        parsed = json.loads(text[start : end + 1])
        return {"ok": True, "suggestions": parsed}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def make_handler(state: DeclutterState):
    class DeclutterHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep stdout clean (Swift wrapper parses PORT/TOKEN from stdout)
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _check_security(self) -> bool:
            if not _is_local_host(self.headers.get("Host", "")):
                self._send_json({"error": "Invalid Host header"}, status=HTTPStatus.FORBIDDEN)
                return False
            origin = self.headers.get("Origin", "")
            if origin:
                parsed_origin = urlparse(origin)
                if parsed_origin.hostname not in ("127.0.0.1", "localhost", "::1"):
                    self._send_json({"error": "Cross-origin requests forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return False
            token = self.headers.get("X-Declutter-Token", "")
            if not secrets.compare_digest(token, state.token):
                self._send_json({"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
                return False
            return True

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            if length > 5 * 1024 * 1024:
                raise ValueError("Request body too large")
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            # Static UI routes
            if path == "/" or path == "/index.html":
                if not _is_local_host(self.headers.get("Host", "")):
                    self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                index_file = WEB_DIR / "index.html"
                html = index_file.read_text(encoding="utf-8")
                # Inject session token ONLY if caller presented matching ?token= query param
                qs = parse_qs(parsed.query)
                presented = (qs.get("token") or [""])[0]
                if presented and secrets.compare_digest(presented, state.token):
                    html = html.replace("__DECLUTTER_TOKEN__", state.token)
                else:
                    html = html.replace("__DECLUTTER_TOKEN__", "")
                self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
                return

            if path in ("/styles.css", "/app.js"):
                asset = WEB_DIR / path.lstrip("/")
                if asset.exists():
                    ctype, _ = mimetypes.guess_type(str(asset))
                    self._send_bytes(asset.read_bytes(), f"{ctype or 'application/octet-stream'}; charset=utf-8")
                    return
                self._send_json({"error": "Not found"}, status=404)
                return

            if not path.startswith("/api/"):
                self._send_json({"error": "Not found"}, status=404)
                return

            if not self._check_security():
                return

            if path == "/api/health":
                self._send_json(
                    {
                        "ok": True,
                        "product": "Declutter Pro",
                        "version": __version__,
                        "config_path": str(state.config_path or DEFAULT_CONFIG_PATH),
                        "journal_path": str(state.journal.db_path),
                        "native_trash_helper": str(find_trash_helper() or ""),
                        "screenshot_location": get_screenshot_location(),
                        "launch_agent": launch_agent_status(),
                        "license": state.license_manager().entitlements(state.journal),
                        "smart_rename_key": anthropic_key_status(state.config.smart_rename),
                    }
                )
                return

            if path == "/api/license":
                ent = state.license_manager().entitlements(state.journal)
                ent["smart_rename_key"] = anthropic_key_status(state.config.smart_rename)
                self._send_json(ent)
                return

            if path == "/api/config":
                self._send_json(state.config.to_dict())
                return

            if path == "/api/scan":
                qs = parse_qs(parsed.query)
                fids_raw = qs.get("folders", [])
                folder_ids = [x for item in fids_raw for x in item.split(",") if x] or None
                report = state.run_scan(folder_ids=folder_ids)
                self._send_json(report.to_dict())
                return

            if path == "/api/history":
                qs = parse_qs(parsed.query)
                limit = int((qs.get("limit") or ["30"])[0])
                include_dry = (qs.get("include_dry") or ["0"])[0] == "1"
                self._send_json({"runs": state.journal.list_runs(limit=limit, include_dry_runs=include_dry)})
                return

            if path.startswith("/api/history/"):
                run_id = path.split("/api/history/", 1)[1]
                run = state.journal.get_run(run_id)
                if not run:
                    self._send_json({"error": "Run not found"}, status=404)
                    return
                self._send_json(run)
                return

            if path == "/api/daemon/status":
                self._send_json(launch_agent_status())
                return

            self._send_json({"error": "Unknown endpoint"}, status=404)

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            if not self._check_security():
                return
            if parsed.path == "/api/config":
                try:
                    data = self._read_json_body()
                    cfg = AppConfig.from_dict(data)
                except Exception as exc:
                    self._send_json({"error": f"Invalid config payload: {exc}"}, status=400)
                    return
                errors = validate_folders(cfg.folders)
                if errors:
                    self._send_json({"error": "; ".join(errors), "errors": errors}, status=400)
                    return
                with state.lock:
                    state.config = cfg
                    save_config(cfg, state.config_path)
                self._send_json({"ok": True, "config": cfg.to_dict()})
                return
            self._send_json({"error": "Unknown endpoint"}, status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not self._check_security():
                return

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"error": f"Invalid JSON body: {exc}"}, status=400)
                return

            if parsed.path == "/api/apply":
                with state.lock:
                    report = state.last_report or state.run_scan()
                    dry_run = bool(body.get("dry_run", False))
                    safe_only = bool(body.get("safe_only", False))
                    selected = body.get("selected_ids")
                    selected_set = set(selected) if isinstance(selected, list) else None
                    overrides = body.get("overrides") if isinstance(body.get("overrides"), dict) else {}
                    notes = str(body.get("notes", ""))

                    # Optional direct trash_paths (e.g. from Version Chain cleanup button)
                    extra_trash_paths = body.get("trash_paths")
                    if isinstance(extra_trash_paths, list) and extra_trash_paths:
                        by_path = {it.source_path: it for it in report.items}
                        target_items: list[PlannedAction] = []
                        extra_overrides: dict[str, str] = {}
                        for pstr in extra_trash_paths:
                            if pstr in by_path and not by_path[pstr].protected:
                                target_items.append(by_path[pstr])
                                extra_overrides[by_path[pstr].id] = "trash"
                        result = state.engine().apply(
                            target_items,
                            mode="ui_version_cleanup",
                            dry_run=dry_run,
                            safe_only=False,
                            action_overrides=extra_overrides,
                            notes=notes or "Superseded version cleanup",
                        )
                    else:
                        result = state.engine().apply(
                            report.items,
                            mode="ui_safe" if safe_only else "ui_manual",
                            dry_run=dry_run,
                            safe_only=safe_only,
                            selected_ids=selected_set,
                            action_overrides=overrides,
                            notes=notes,
                        )

                    if not dry_run and state.config.automation.notify_on_run and (result["moved"] or result["trashed"]):
                        send_notification(
                            "Declutter Complete",
                            f"{result['moved']} sorted · {result['trashed']} trashed",
                            f"Reclaimed {format_size(result['reclaimed_bytes'])} (1-click Undo available)",
                        )
                self._send_json(result)
                return

            if parsed.path == "/api/undo":
                with state.lock:
                    op_id = body.get("op_id")
                    run_id = body.get("run_id")
                    if op_id:
                        res = state.engine().undo_operation(str(op_id))
                    else:
                        res = state.engine().undo_run(str(run_id) if run_id else None)
                self._send_json(res, status=200 if res.get("ok") else 400)
                return

            if parsed.path == "/api/explain":
                target = str(body.get("path", "")).strip()
                if not target:
                    self._send_json({"error": "Missing 'path'"}, status=400)
                    return
                with state.lock:
                    res = state.engine().explain_path(target)
                self._send_json(res)
                return

            if parsed.path == "/api/config/reset-rules":
                with state.lock:
                    custom_rules = [r for r in state.config.rules if not r.builtin]
                    state.config.rules = default_rules() + custom_rules
                    save_config(state.config, state.config_path)
                self._send_json({"ok": True, "config": state.config.to_dict()})
                return

            if parsed.path == "/api/ai-suggest":
                with state.lock:
                    report = state.last_report or state.run_scan()
                    ids = set(body.get("ids") or [])
                    items = [
                        it.to_dict()
                        for it in report.items
                        if (not ids or it.id in ids) and not it.protected
                    ]
                    cats = sorted({r.category for r in state.config.rules})
                    ai_cmd = state.config.automation.ai_command
                res = _ai_suggest_metadata_only(items, cats, ai_cmd=ai_cmd)
                self._send_json(res, status=200 if res.get("ok") else 400)
                return

            if parsed.path == "/api/macos/reveal":
                target = str(body.get("path", ""))
                ok = reveal_in_finder(target)
                self._send_json({"ok": ok})
                return

            if parsed.path == "/api/macos/quicklook":
                target = str(body.get("path", ""))
                ok = quick_look(target)
                self._send_json({"ok": ok})
                return

            if parsed.path == "/api/macos/screenshots":
                target = str(body.get("location", "")).strip()
                if not target:
                    self._send_json({"error": "Missing 'location'"}, status=400)
                    return
                forbidden, reason = is_forbidden_path(target)
                if forbidden:
                    self._send_json({"error": reason}, status=400)
                    return
                ok, info = set_screenshot_location(target)
                self._send_json({"ok": ok, "location": info}, status=200 if ok else 500)
                return

            if parsed.path == "/api/daemon/install":
                interval = int(body.get("interval_minutes", state.config.automation.schedule_interval_minutes))
                mode = str(body.get("mode", state.config.automation.mode))
                if mode == "manual":
                    mode = "dry_run"
                watch_enabled = bool(body.get("watch_enabled", state.config.automation.watch_enabled))
                watch_paths = [
                    str(Path(f.path).expanduser())
                    for f in state.config.folders
                    if f.enabled and Path(f.path).expanduser().exists()
                ] if watch_enabled else None

                with state.lock:
                    state.config.automation.mode = mode  # type: ignore[assignment]
                    state.config.automation.schedule_interval_minutes = interval
                    state.config.automation.watch_enabled = watch_enabled
                    save_config(state.config, state.config_path)

                status = install_launch_agent(interval_minutes=interval, watch_paths=watch_paths, mode=mode)
                self._send_json({"ok": True, "launch_agent": status})
                return

            if parsed.path == "/api/daemon/uninstall":
                with state.lock:
                    state.config.automation.mode = "manual"
                    state.config.automation.watch_enabled = False
                    save_config(state.config, state.config_path)
                status = uninstall_launch_agent()
                self._send_json({"ok": True, "launch_agent": status})
                return

            if parsed.path == "/api/license/activate":
                key = str(body.get("license_key", "")).strip()
                with state.lock:
                    lm = state.license_manager()
                    res = lm.activate(key, transport=state.license_transport)
                    if res.get("ok"):
                        res["entitlements"] = lm.entitlements(state.journal)
                self._send_json(res, status=200 if res.get("ok") else 400)
                return

            if parsed.path == "/api/license/validate":
                force_online = bool(body.get("force_online", True))
                with state.lock:
                    lm = state.license_manager()
                    res = lm.validate(force_online=force_online, transport=state.license_transport)
                    res["entitlements"] = lm.entitlements(state.journal)
                self._send_json(res, status=200 if res.get("ok") else 400)
                return

            if parsed.path == "/api/license/deactivate":
                with state.lock:
                    lm = state.license_manager()
                    res = lm.deactivate(transport=state.license_transport)
                    res["entitlements"] = lm.entitlements(state.journal)
                self._send_json(res)
                return

            if parsed.path == "/api/smart-rename/key":
                if body.get("clear"):
                    clear_anthropic_api_key()
                    self._send_json({"ok": True, "key_status": anthropic_key_status(state.config.smart_rename)})
                    return
                api_key = str(body.get("api_key", "")).strip()
                if not api_key:
                    self._send_json({"error": "Missing 'api_key'"}, status=400)
                    return
                ok, err = set_anthropic_api_key(api_key)
                if not ok:
                    self._send_json({"ok": False, "error": err}, status=400)
                    return
                self._send_json({"ok": True, "key_status": anthropic_key_status(state.config.smart_rename)})
                return

            if parsed.path == "/api/smart-rename/preview":
                with state.lock:
                    paths = body.get("paths")
                    folder_ids = body.get("folder_ids")
                    auto_file = body.get("auto_file")
                    provider = body.get("provider")
                    allow_local = bool(body.get("allow_local_fallback", True))
                    limit = int(body.get("limit", 20))
                    sr = state.smart_rename_engine()
                    res = sr.preview(
                        paths=paths,
                        folder_ids=folder_ids,
                        auto_file=auto_file,
                        provider=provider,
                        allow_local_fallback=allow_local,
                        limit=limit,
                    )
                    state.last_rename_proposals = [
                        SmartRenameProposal.from_dict(p) for p in res.get("proposals", [])
                    ]
                self._send_json(res)
                return

            if parsed.path == "/api/smart-rename/apply":
                with state.lock:
                    raw_props = body.get("proposals")
                    props = raw_props if isinstance(raw_props, list) else state.last_rename_proposals
                    selected = body.get("selected_ids")
                    selected_set = set(selected) if isinstance(selected, list) else None
                    rename_overrides = (
                        body.get("rename_overrides")
                        if isinstance(body.get("rename_overrides"), dict)
                        else {}
                    )
                    dry_run = bool(body.get("dry_run", False))
                    notes = str(body.get("notes", ""))
                    res = state.smart_rename_engine().apply(
                        props,
                        dry_run=dry_run,
                        selected_ids=selected_set,
                        rename_overrides=rename_overrides,
                        notes=notes,
                    )
                    if not dry_run and res.get("ok") and state.config.automation.notify_on_run and res.get("renamed"):
                        send_notification(
                            "Declutter Pro Smart Rename",
                            f"{res['renamed']} files renamed & filed",
                            "1-click Undo available in History",
                        )
                status_code = 200 if res.get("ok") else (402 if res.get("needs_license") else 400)
                self._send_json(res, status=status_code)
                return

            self._send_json({"error": "Unknown endpoint"}, status=404)

    return DeclutterHandler


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    config_path: Path | None = None,
    journal_path: Path | None = None,
    trash_dir_override: Path | None = None,
    token: str | None = None,
    license_path: Path | None = None,
    license_transport: TransportFn | None = None,
    vision_transport: VisionTransportFn | None = None,
    smart_rename_extractor: ExtractorFn | None = None,
    use_keychain: bool | None = None,
) -> tuple[ThreadingHTTPServer, DeclutterState]:
    state = DeclutterState(
        config_path=config_path,
        journal_path=journal_path,
        trash_dir_override=trash_dir_override,
        token=token,
        license_path=license_path,
        license_transport=license_transport,
        vision_transport=vision_transport,
        smart_rename_extractor=smart_rename_extractor,
        use_keychain=use_keychain,
    )
    server = ThreadingHTTPServer((host, port), make_handler(state))
    server.daemon_threads = True
    return server, state


def serve_forever(
    *,
    port: int = 0,
    open_browser: bool = False,
    emit_ready_banner: bool = False,
    config_path: Path | None = None,
) -> None:
    server, state = create_server(port=port, config_path=config_path)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?token={state.token}"

    if emit_ready_banner:
        print(f"DECLUTTER_READY port={actual_port} token={state.token}", flush=True)
    else:
        print(f"Declutter Dashboard running at: {url}", flush=True)
        print("Press Ctrl+C to stop.", flush=True)

    if open_browser:
        threading.Timer(0.25, lambda: subprocess.run(["open", url], check=False)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
