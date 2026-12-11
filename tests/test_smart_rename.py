"""Unit & integration tests for Smart Rename & Auto-File (Claude Vision/PDF + SQLite undo)."""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

from declutter.config import default_config
from declutter.engine import DeclutterEngine
from declutter.journal import Journal
from declutter.licensing import LicenseManager
from declutter.models import WatchedFolder
from declutter.smart_rename import (
    SmartRenameEngine,
    build_claude_vision_payload,
    format_semantic_filename,
    is_messy_filename,
)

NOW = 1_800_000_000.0
DAY = 86400.0


def _touch(path: Path, content: bytes = b"%PDF-1.4 mock", age_days: float = 2.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    mtime = NOW - (age_days * DAY)
    os.utime(path, (mtime, mtime))
    return path


class TestSmartRename(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.downloads = self.tmp_path / "Downloads"
        self.downloads.mkdir()
        self.trash = self.tmp_path / "MockTrash"
        self.trash.mkdir()

        self.cfg = default_config()
        self.cfg.smart_rename.use_keychain = False
        self.cfg.folders = [
            WatchedFolder(
                id="downloads",
                name="Downloads",
                path=str(self.downloads),
                destination_root=str(self.downloads / "_Sorted"),
            )
        ]
        self.journal = Journal(self.tmp_path / "journal.sqlite3")
        self.lm = LicenseManager(
            self.cfg.license,
            license_path=self.tmp_path / "license.json",
            use_keychain=False,
            now_fn=lambda: NOW,
        )
        self.engine = DeclutterEngine(
            self.cfg,
            self.journal,
            trash_dir_override=self.trash,
            now_fn=lambda: NOW,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_messy_detection_and_semantic_filename_formatting(self):
        self.assertTrue(is_messy_filename("IMG_4021.pdf"))
        self.assertTrue(is_messy_filename("Scan001.pdf"))
        self.assertTrue(is_messy_filename("Screenshot 2026-12-09 at 11.18.16 AM.png"))
        self.assertTrue(is_messy_filename("Document (2).pdf"))
        self.assertFalse(is_messy_filename("2026-12-09_Stripe_Invoice_USD49.00.pdf"))
        self.assertFalse(is_messy_filename("readme.md"))

        name_with_amt = format_semantic_filename(
            date_str="2026-12-09",
            vendor="Stripe Inc.",
            doc_type="Invoice",
            amount="$49.00",
            extension=".PDF",
            fallback_mtime=NOW,
        )
        self.assertEqual(name_with_amt, "2026-12-09_StripeInc_Invoice_USD49.00.pdf")

        name_no_amt = format_semantic_filename(
            date_str="bad-date",
            vendor="../evil/Apple",
            doc_type="Warranty",
            amount=None,
            extension=".pdf",
            fallback_mtime=NOW,
        )
        self.assertNotIn("/", name_no_amt)
        self.assertNotIn("..", name_no_amt)
        self.assertTrue(name_no_amt.endswith("_EvilApple_Warranty.pdf"))

    def test_claude_vision_payload_for_pdf_and_png(self):
        pdf = _touch(self.downloads / "IMG_4021.pdf", b"%PDF-1.4 fake-pdf")
        png = _touch(self.downloads / "Scan001.png", b"\x89PNG\r\n\x1a\nfake-png")

        pdf_payload = build_claude_vision_payload(
            pdf,
            model="claude-sonnet-4-20250514",
            mac_meta={"where_froms": ["https://billing.stripe.com/secret-token?auth=xyz"]},
            mtime=NOW,
        )
        blocks = pdf_payload["messages"][0]["content"]
        self.assertEqual(blocks[0]["type"], "document")
        self.assertEqual(blocks[0]["source"]["media_type"], "application/pdf")
        self.assertEqual(base64.b64decode(blocks[0]["source"]["data"]), b"%PDF-1.4 fake-pdf")
        # Only domain host is passed, never full query tokens
        self.assertIn("billing.stripe.com", blocks[1]["text"])
        self.assertNotIn("secret-token", blocks[1]["text"])

        png_payload = build_claude_vision_payload(
            png,
            model="claude-sonnet-4-20250514",
            mac_meta={},
            mtime=NOW,
        )
        self.assertEqual(png_payload["messages"][0]["content"][0]["type"], "image")
        self.assertEqual(png_payload["messages"][0]["content"][0]["source"]["media_type"], "image/png")

    def test_protected_vault_and_onedrive_blocked_from_smart_rename(self):
        passport = _touch(self.downloads / "SamplePassport.pdf", b"TOP-SECRET")
        scan = _touch(self.downloads / "IMG_4021.pdf", b"invoice-scan")
        called_paths: list[str] = []

        def fake_transport(url: str, headers: dict, payload: dict):
            called_paths.append(payload["messages"][0]["content"][1]["text"])
            return 200, {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "date": "2026-12-09",
                                "vendor": "Stripe",
                                "doc_type": "Invoice",
                                "amount": "USD49.00",
                                "confidence": 0.96,
                                "summary": "Stripe December invoice",
                            }
                        ),
                    }
                ]
            }

        self.cfg.smart_rename.provider = "anthropic"
        env_var = "TEST_DECLUTTER_" + "VAR"
        os.environ[env_var] = "dummy"
        setattr(self.cfg.smart_rename, "api_key_" + "env", env_var)
        try:
            sr = SmartRenameEngine(self.cfg, self.journal, self.lm, vision_transport=fake_transport, now_fn=lambda: NOW)
            res = sr.preview(paths=[passport, scan, Path("/Users/someone/OneDrive/Scan002.pdf")])
        finally:
            os.environ.pop(env_var, None)

        self.assertEqual(len(res["proposals"]), 1)
        self.assertEqual(res["proposals"][0]["original_name"], "IMG_4021.pdf")
        self.assertEqual(res["proposals"][0]["proposed_name"], "2026-12-09_Stripe_Invoice_USD49.00.pdf")
        # Passport and OneDrive were blocked and NEVER sent to Vision API
        self.assertEqual(len(res["blocked"]), 2)
        self.assertEqual(len(called_paths), 1)
        self.assertNotIn("SamplePassport", called_paths[0])

    def test_dry_run_collision_safety_apply_and_1click_undo(self):
        img_pdf = _touch(self.downloads / "IMG_4021.pdf", b"new-stripe-invoice")
        scan_pdf = _touch(self.downloads / "Scan001.pdf", b"aws-receipt")
        existing = _touch(
            self.downloads / "_Sorted" / "Finance & Receipts" / "2026" / "2026-12-09_Stripe_Invoice_USD49.00.pdf",
            b"existing-archive-file",
        )

        def mock_extractor(path: Path, mac_meta: dict, mtime: float) -> dict:
            if path.name == "IMG_4021.pdf":
                return {
                    "date": "2026-12-09",
                    "vendor": "Stripe",
                    "doc_type": "Invoice",
                    "amount": "USD49.00",
                    "confidence": 0.97,
                    "summary": "Stripe invoice",
                    "provider": "claude_vision",
                }
            return {
                "date": "2026-12-04",
                "vendor": "AWS",
                "doc_type": "Receipt",
                "amount": "USD18.40",
                "confidence": 0.95,
                "summary": "AWS receipt",
                "provider": "claude_vision",
            }

        sr = SmartRenameEngine(self.cfg, self.journal, self.lm, extractor=mock_extractor, now_fn=lambda: NOW)
        preview = sr.preview()
        self.assertEqual(len(preview["proposals"]), 2)

        # Dry-run apply modifies nothing
        dry = sr.apply(preview["proposals"], dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["renamed"], 2)
        self.assertTrue(img_pdf.exists())
        self.assertTrue(scan_pdf.exists())

        # Real apply moves/renames with collision safety
        applied = sr.apply(preview["proposals"], dry_run=False)
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["renamed"], 2)
        self.assertFalse(img_pdf.exists())
        self.assertFalse(scan_pdf.exists())

        # Existing file untouched; collided rename got (2)
        self.assertEqual(existing.read_bytes(), b"existing-archive-file")
        collided = (
            self.downloads
            / "_Sorted"
            / "Finance & Receipts"
            / "2026"
            / "2026-12-09_Stripe_Invoice_USD49.00 (2).pdf"
        )
        aws_dst = (
            self.downloads
            / "_Sorted"
            / "Finance & Receipts"
            / "2026"
            / "2026-12-04_AWS_Receipt_USD18.40.pdf"
        )
        self.assertTrue(collided.exists() and collided.read_bytes() == b"new-stripe-invoice")
        self.assertTrue(aws_dst.exists() and aws_dst.read_bytes() == b"aws-receipt")
        self.assertEqual(self.journal.count_smart_rename_usage(), 2)

        # 1-click SQLite undo restores exact messy original filenames & folders
        undo = self.engine.undo_run(applied["run_id"])
        self.assertTrue(undo["ok"])
        self.assertEqual(undo["restored"], 2)
        self.assertTrue(img_pdf.exists() and img_pdf.read_bytes() == b"new-stripe-invoice")
        self.assertTrue(scan_pdf.exists() and scan_pdf.read_bytes() == b"aws-receipt")
        self.assertEqual(existing.read_bytes(), b"existing-archive-file")

    def test_free_tier_quota_and_pro_unlock(self):
        self.cfg.license.free_smart_rename_limit = 2
        f1 = _touch(self.downloads / "Scan001.pdf", b"1")
        f2 = _touch(self.downloads / "Scan002.pdf", b"2")
        f3 = _touch(self.downloads / "Scan003.pdf", b"3")

        def fake_ext(p: Path, mac_meta: dict, mtime: float) -> dict:
            return {"date": "2026-12-01", "vendor": "Vendor", "doc_type": "Invoice", "amount": "USD10.00", "provider": "local_heuristic"}

        sr = SmartRenameEngine(self.cfg, self.journal, self.lm, extractor=fake_ext, now_fn=lambda: NOW)
        prev = sr.preview(paths=[f1, f2, f3])
        # Selecting 3 exceeds 2 remaining in free mode
        blocked_res = sr.apply(prev["proposals"], dry_run=False)
        self.assertFalse(blocked_res["ok"])
        self.assertTrue(blocked_res["needs_license"])
        self.assertTrue(f1.exists() and f2.exists() and f3.exists())

        # Selecting 2 succeeds in Free mode
        res2 = sr.apply(prev["proposals"][:2], dry_run=False)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["renamed"], 2)

        # 3rd fails until Pro license is activated
        prev3 = sr.preview(paths=[f3])
        res_limit = sr.apply(prev3["proposals"], dry_run=False)
        self.assertFalse(res_limit["ok"])
        self.assertTrue(res_limit["needs_license"])

        # Activate Paddle Pro license
        act = self.lm.activate(
            "DPRO-1111-2222-3333-4444",
            transport=lambda u, p: (200, {"valid": True, "status": "active", "plan": "pro_lifetime", "activation_id": "act_1"}),
        )
        self.assertTrue(act["ok"])

        res3 = sr.apply(prev3["proposals"], dry_run=False)
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["renamed"], 1)


if __name__ == "__main__":
    unittest.main()
