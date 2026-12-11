"""Tests for Declutter's localhost HTTP API security and endpoints (stdlib unittest)."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from declutter.config import default_config, save_config
from declutter.models import WatchedFolder
from declutter.server import create_server


def _req(url: str, *, method: str = "GET", token: str | None = None, body: dict | None = None, headers: dict | None = None):
    hdrs = dict(headers or {})
    if token is not None:
        hdrs["X-Declutter-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        with exc:
            raw = exc.read().decode("utf-8")
            return exc.code, (json.loads(raw) if raw.strip() else {})


class TestDeclutterServer(unittest.TestCase):
    def test_api_security_and_scan_apply_undo_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dl = tmp_path / "Downloads"
            trash = tmp_path / "Trash"
            dl.mkdir()
            trash.mkdir()

            f = dl / "OldInstaller.exe"
            f.write_bytes(b"installer-payload")
            old_t = os.path.getmtime(f) - (5 * 86400)
            os.utime(f, (old_t, old_t))

            cfg = default_config()
            cfg.automation.notify_on_run = False
            cfg.folders = [
                WatchedFolder(
                    id="downloads",
                    name="Downloads",
                    path=str(dl),
                    destination_root=str(dl / "_Sorted"),
                )
            ]
            cfg_path = tmp_path / "config.json"
            save_config(cfg, cfg_path)

            server, state = create_server(
                host="127.0.0.1",
                port=0,
                config_path=cfg_path,
                journal_path=tmp_path / "journal.sqlite3",
                trash_dir_override=trash,
                token="test-secret-token",
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"

            try:
                code, _ = _req(f"{base}/api/scan")
                self.assertEqual(code, 401)

                code, _ = _req(f"{base}/api/scan", token=state.token, headers={"Origin": "https://evil.example.com"})
                self.assertEqual(code, 403)

                bad_cfg = cfg.to_dict()
                bad_cfg["folders"].append({"id": "od", "name": "OD", "path": "/Users/sampleuser/OneDrive/Test"})
                code, err = _req(f"{base}/api/config", method="PUT", token=state.token, body=bad_cfg)
                self.assertEqual(code, 400)
                self.assertIn("OneDrive", err["error"])

                code, scan = _req(f"{base}/api/scan", token=state.token)
                self.assertEqual(code, 200)
                self.assertEqual(scan["summary"]["counts"]["trash"], 1)
                item_id = scan["items"][0]["id"]

                code, applied = _req(
                    f"{base}/api/apply",
                    method="POST",
                    token=state.token,
                    body={"selected_ids": [item_id]},
                )
                self.assertEqual(code, 200)
                self.assertEqual(applied["trashed"], 1)
                self.assertFalse(f.exists())
                self.assertTrue((trash / "OldInstaller.exe").exists())

                code, hist = _req(f"{base}/api/history", token=state.token)
                self.assertEqual(code, 200)
                self.assertEqual(len(hist["runs"]), 1)

                code, undone = _req(
                    f"{base}/api/undo",
                    method="POST",
                    token=state.token,
                    body={"run_id": applied["run_id"]},
                )
                self.assertEqual(code, 200)
                self.assertEqual(undone["restored"], 1)
                self.assertTrue(f.exists())

                code, explained = _req(
                    f"{base}/api/explain",
                    method="POST",
                    token=state.token,
                    body={"path": str(dl / "SamplePassport.pdf")},
                )
                self.assertEqual(code, 200)
                self.assertTrue(explained["decision"]["protected"])
            finally:
                server.shutdown()
                server.server_close()

    def test_license_and_smart_rename_endpoints_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dl = tmp_path / "Downloads"
            trash = tmp_path / "Trash"
            dl.mkdir()
            trash.mkdir()

            messy = dl / "IMG_4021.pdf"
            messy.write_bytes(b"%PDF-1.4 messy scan")
            passport = dl / "SamplePassport.pdf"
            passport.write_bytes(b"%PDF-1.4 passport")

            cfg = default_config()
            cfg.automation.notify_on_run = False
            cfg.smart_rename.use_keychain = False
            cfg.folders = [
                WatchedFolder(
                    id="downloads",
                    name="Downloads",
                    path=str(dl),
                    destination_root=str(dl / "_Sorted"),
                )
            ]
            cfg_path = tmp_path / "config.json"
            save_config(cfg, cfg_path)

            def mock_license_transport(url: str, payload: dict):
                if url.endswith("/activate"):
                    return 200, {"valid": True, "status": "active", "plan": "pro_lifetime", "activation_id": "act_srv"}
                if url.endswith("/deactivate"):
                    return 200, {"ok": True}
                return 200, {"valid": True, "status": "active"}

            def mock_extractor(path: Path, mac_meta: dict, mtime: float):
                return {
                    "date": "2026-12-09",
                    "vendor": "Stripe",
                    "doc_type": "Invoice",
                    "amount": "USD49.00",
                    "confidence": 0.98,
                    "summary": "Stripe invoice extracted",
                    "provider": "claude_vision",
                }

            server, state = create_server(
                host="127.0.0.1",
                port=0,
                config_path=cfg_path,
                journal_path=tmp_path / "journal.sqlite3",
                trash_dir_override=trash,
                token="srv-token",
                license_path=tmp_path / "license.json",
                license_transport=mock_license_transport,
                smart_rename_extractor=mock_extractor,
                use_keychain=False,
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"

            try:
                code, lic0 = _req(f"{base}/api/license", token=state.token)
                self.assertEqual(code, 200)
                self.assertEqual(lic0["tier"], "free")
                self.assertEqual(lic0["smart_rename_remaining"], 10)

                code, act = _req(
                    f"{base}/api/license/activate",
                    method="POST",
                    token=state.token,
                    body={"license_key": "DPRO-TEST-KEY1-2345"},
                )
                self.assertEqual(code, 200)
                self.assertTrue(act["ok"])
                self.assertEqual(act["entitlements"]["tier"], "pro")

                code, prev = _req(
                    f"{base}/api/smart-rename/preview",
                    method="POST",
                    token=state.token,
                    body={"paths": [str(messy), str(passport)]},
                )
                self.assertEqual(code, 200)
                self.assertEqual(len(prev["proposals"]), 1)
                self.assertEqual(len(prev["blocked"]), 1)
                prop = prev["proposals"][0]
                self.assertEqual(prop["proposed_name"], "2026-12-09_Stripe_Invoice_USD49.00.pdf")

                code, applied = _req(
                    f"{base}/api/smart-rename/apply",
                    method="POST",
                    token=state.token,
                    body={"selected_ids": [prop["proposal_id"]], "dry_run": False},
                )
                self.assertEqual(code, 200)
                self.assertEqual(applied["renamed"], 1)
                self.assertFalse(messy.exists())
                filed = dl / "_Sorted" / "Finance & Receipts" / "2026" / "2026-12-09_Stripe_Invoice_USD49.00.pdf"
                self.assertTrue(filed.exists())

                code, undone = _req(
                    f"{base}/api/undo",
                    method="POST",
                    token=state.token,
                    body={"run_id": applied["run_id"]},
                )
                self.assertEqual(code, 200)
                self.assertEqual(undone["restored"], 1)
                self.assertTrue(messy.exists())

                code, deact = _req(
                    f"{base}/api/license/deactivate",
                    method="POST",
                    token=state.token,
                    body={},
                )
                self.assertEqual(code, 200)
                self.assertEqual(deact["entitlements"]["tier"], "free")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
