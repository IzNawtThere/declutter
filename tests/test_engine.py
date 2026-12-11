"""Comprehensive unit & integration tests for the Declutter core engine (stdlib unittest)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from declutter.config import default_config, is_forbidden_path, validate_folders
from declutter.engine import DeclutterEngine
from declutter.journal import Journal
from declutter.models import WatchedFolder

NOW = 1_800_000_000.0
DAY = 86400.0


def _touch(path: Path, content: bytes = b"sample", age_days: float = 5.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    mtime = NOW - (age_days * DAY)
    os.utime(path, (mtime, mtime))
    return path


class TestDeclutterEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.downloads = self.tmp_path / "Downloads"
        self.desktop = self.tmp_path / "Desktop"
        self.trash = self.tmp_path / "MockTrash"
        self.downloads.mkdir()
        self.desktop.mkdir()
        self.trash.mkdir()

        self.cfg = default_config()
        self.cfg.folders = [
            WatchedFolder(
                id="downloads",
                name="Downloads",
                path=str(self.downloads),
                destination_root=str(self.downloads / "_Sorted"),
            ),
            WatchedFolder(
                id="desktop",
                name="Desktop",
                path=str(self.desktop),
                destination_root=str(self.desktop / "_Sorted"),
            ),
        ]
        for r in self.cfg.rules:
            if r.id == "desktop_screenshots":
                r.destination = str(self.tmp_path / "Pictures" / "Screenshots" / "{YYYY-MM}")
            elif r.id == "desktop_screen_recordings":
                r.destination = str(self.tmp_path / "Movies" / "Screen Recordings" / "{YYYY-MM}")

        self.journal = Journal(self.tmp_path / "journal.sqlite3")
        self.engine = DeclutterEngine(
            self.cfg,
            self.journal,
            trash_dir_override=self.trash,
            now_fn=lambda: NOW,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_forbidden_paths_block_onedrive_cloudstorage_and_home(self):
        bad_paths = [
            str(Path.home()),
            "/",
            "/Users/sampleuser/Library/CloudStorage/OneDrive-AcmeCorp",
            "/Users/sampleuser/OneDrive - Acme Corp/Docs",
            "/System/Library",
        ]
        for p in bad_paths:
            blocked, reason = is_forbidden_path(p)
            self.assertTrue(blocked, f"Expected forbidden path: {p}")
            self.assertTrue(bool(reason))

        errs = validate_folders([WatchedFolder(id="od", name="OneDrive", path="/Users/sampleuser/OneDrive/Test")])
        self.assertEqual(len(errs), 1)

    def test_protected_vault_files_never_auto_trashed_or_deduped(self):
        _touch(self.downloads / "SamplePassport.pdf", b"passport-bytes", age_days=90)
        _touch(self.downloads / "Sample Passport Back.pdf", b"passport-back", age_days=90)
        _touch(self.downloads / "Fast Track Immigration.pdf", b"imm", age_days=90)
        _touch(self.downloads / "Jane_Doe_Resume_Analyst.pdf", b"cv", age_days=90)
        _touch(self.downloads / "github-recovery-codes.txt", b"SAME-SECRET-DO-NOT-READ", age_days=90)
        _touch(self.downloads / "github-recovery-codes (1).txt", b"SAME-SECRET-DO-NOT-READ", age_days=90)

        report = self.engine.scan()
        by_name = {i.name: i for i in report.items}
        self.assertEqual(len(report.duplicate_groups), 0)

        for name in (
            "SamplePassport.pdf",
            "Sample Passport Back.pdf",
            "Fast Track Immigration.pdf",
            "Jane_Doe_Resume_Analyst.pdf",
            "github-recovery-codes.txt",
            "github-recovery-codes (1).txt",
        ):
            it = by_name[name]
            self.assertTrue(it.protected, f"{name} must be protected")
            self.assertNotEqual(it.action, "trash", f"{name} must never be trashed")
            self.assertIsNone(it.sha256, f"{name} must never be read/hashed")
            self.assertFalse(it.auto_apply, f"{name} must require manual approval")

    def test_classification_matches_real_world_patterns(self):
        _touch(self.downloads / "Microsoft_365_Installer.pkg", b"pkg" * 100, age_days=7)
        _touch(self.downloads / "Antigravity-x64.exe", b"exe" * 100, age_days=2)
        _touch(self.downloads / "Firefox 161.0.dmg", b"dmg" * 100, age_days=5)
        _touch(self.downloads / "fresh_today.dmg", b"dmg", age_days=0.5)
        _touch(self.downloads / "desktop.ini", b"[.ShellClassInfo]", age_days=1)
        _touch(self.downloads / "dummy-1-page.pdf", b"%PDF", age_days=1)
        (self.downloads / "SophosInstall").mkdir()
        _touch(self.downloads / "SophosInstall" / "setup.bin", b"bin", age_days=5)
        os.utime(self.downloads / "SophosInstall", (NOW - 5 * DAY, NOW - 5 * DAY))

        _touch(self.downloads / "CB-5_Cashbook_Engine_Contract.md", b"# contract", age_days=5)
        _touch(self.downloads / "LDG-1_G2_RESUME_GO.md", b"# resume runbook", age_days=5)
        _touch(self.downloads / "R-SDU3-20_GO-G1b-G2.txt", b"run", age_days=5)
        _touch(self.downloads / "AIP_2027_CEO_Deck_v5.4.pptx", b"pptx", age_days=5)
        _touch(self.downloads / "Vietnam Daily Sales - Stakeholder Presentation.html", b"<html>", age_days=5)
        _touch(self.downloads / "NAS.xlsx", b"xlsx", age_days=5)
        _touch(self.downloads / "1 - Documents.txt", b"dtw", age_days=5)
        _touch(self.downloads / "Mail - Abhiraj Singh - Outlook.pdf", b"pdf", age_days=5)
        _touch(self.downloads / "Receipt 1.PDF", b"receipt", age_days=45)
        _touch(self.downloads / "Legal_AI_First_Review_24Nov2026.docx", b"legal", age_days=45)
        _touch(self.downloads / "measure_claude_usage.py", b"print(1)", age_days=5)
        _touch(self.downloads / "fields", b"json-dump", age_days=10)

        _touch(self.downloads / "image (12).png", b"png1", age_days=5)
        _touch(self.downloads / "image (1).png", b"png2", age_days=40)
        _touch(self.downloads / "company-logo.png", b"logo", age_days=40)

        _touch(self.desktop / "Screenshot 2026-12-09 at 11.18.16 AM.png", b"s1", age_days=0.1)
        _touch(self.desktop / "Screenshot 2026-12-07 at 11.13.03 AM.png", b"s2", age_days=2.0)
        _touch(self.desktop / "Screenshot 2026-10-01 at 10.00.00 AM.png", b"s3", age_days=45.0)
        _touch(self.desktop / "Screen Recording 2026-12-07 at 10.18.45 AM.mov", b"mov", age_days=2.0)

        _touch(self.downloads / "downloading.crdownload", b"partial", age_days=0.1)
        git_dir = self.downloads / "my-repo"
        (git_dir / ".git").mkdir(parents=True)

        report = self.engine.scan()
        by_name = {i.name: i for i in report.items}

        self.assertNotIn("downloading.crdownload", by_name)
        self.assertEqual(by_name["my-repo"].action, "keep")
        self.assertTrue(by_name["my-repo"].protected)

        self.assertEqual(by_name["Microsoft_365_Installer.pkg"].action, "trash")
        self.assertEqual(by_name["Antigravity-x64.exe"].action, "trash")
        self.assertEqual(by_name["Firefox 161.0.dmg"].action, "trash")
        self.assertNotEqual(by_name["fresh_today.dmg"].action, "trash")
        self.assertEqual(by_name["desktop.ini"].action, "trash")
        self.assertEqual(by_name["dummy-1-page.pdf"].action, "trash")
        self.assertEqual(by_name["SophosInstall"].action, "trash")

        self.assertEqual(by_name["CB-5_Cashbook_Engine_Contract.md"].category, "Work / Contracts & Runbooks")
        self.assertEqual(by_name["LDG-1_G2_RESUME_GO.md"].category, "Work / Contracts & Runbooks")
        self.assertFalse(by_name["LDG-1_G2_RESUME_GO.md"].protected)
        self.assertEqual(by_name["R-SDU3-20_GO-G1b-G2.txt"].category, "Work / Contracts & Runbooks")
        self.assertEqual(by_name["AIP_2027_CEO_Deck_v5.4.pptx"].category, "Work / Presentations")
        self.assertEqual(by_name["Vietnam Daily Sales - Stakeholder Presentation.html"].category, "Work / Presentations")
        self.assertEqual(by_name["NAS.xlsx"].category, "Work / Spreadsheets & Data")
        self.assertEqual(by_name["1 - Documents.txt"].category, "Work / Spreadsheets & Data")
        self.assertEqual(by_name["Mail - Abhiraj Singh - Outlook.pdf"].category, "Documents / Emails")
        self.assertEqual(by_name["Receipt 1.PDF"].category, "Finance & Receipts")
        self.assertTrue(by_name["Receipt 1.PDF"].protected)
        self.assertEqual(by_name["Legal_AI_First_Review_24Nov2026.docx"].category, "Legal & Agreements")
        self.assertTrue(by_name["Legal_AI_First_Review_24Nov2026.docx"].protected)
        self.assertEqual(by_name["measure_claude_usage.py"].category, "Code & Scripts")
        self.assertEqual(by_name["fields"].action, "review")

        self.assertEqual(by_name["image (12).png"].action, "move")
        self.assertEqual(by_name["image (1).png"].action, "trash")
        self.assertEqual(by_name["company-logo.png"].action, "move")
        self.assertEqual(by_name["company-logo.png"].category, "Media / Images")

        self.assertEqual(by_name["Screenshot 2026-12-09 at 11.18.16 AM.png"].action, "keep")
        self.assertEqual(by_name["Screenshot 2026-12-07 at 11.13.03 AM.png"].action, "move")
        self.assertIn("Pictures/Screenshots/", by_name["Screenshot 2026-12-07 at 11.13.03 AM.png"].destination_path or "")
        self.assertEqual(by_name["Screenshot 2026-10-01 at 10.00.00 AM.png"].action, "trash")
        self.assertEqual(by_name["Screen Recording 2026-12-07 at 10.18.45 AM.mov"].action, "move")

    def test_sha256_dedup_distinguishes_identical_vs_distinct_numbered_files(self):
        _touch(self.downloads / "NAS.xlsx", b"IDENTICAL-DATA" * 1000, age_days=10)
        _touch(self.downloads / "NAS(1).xlsx", b"IDENTICAL-DATA" * 1000, age_days=9)
        _touch(self.downloads / "DESIGN.md", b"# Project Alpha design", age_days=10)
        _touch(self.downloads / "DESIGN(1).md", b"# Project Beta completely different design", age_days=9)

        report = self.engine.scan()
        by_name = {i.name: i for i in report.items}

        self.assertEqual(len(report.duplicate_groups), 1)
        self.assertEqual(report.duplicate_groups[0].keep_name, "NAS.xlsx")
        self.assertEqual(by_name["NAS.xlsx"].action, "move")
        self.assertEqual(by_name["NAS(1).xlsx"].action, "trash")
        self.assertEqual(by_name["NAS(1).xlsx"].rule_id, "exact_duplicates")
        self.assertEqual(by_name["DESIGN.md"].action, "move")
        self.assertEqual(by_name["DESIGN(1).md"].action, "move")

    def test_extracted_archives_and_version_chains(self):
        _touch(self.downloads / "Goods Receipt PO.zip", b"zipbytes", age_days=3)
        _touch(self.downloads / "Goods Receipt PO" / "file1.xlsx", b"x", age_days=3)
        _touch(self.downloads / "EmptyExtract.zip", b"zipbytes2", age_days=3)
        (self.downloads / "EmptyExtract").mkdir()

        _touch(self.downloads / "AIP_2027_CEO_Deck_v1.0.pptx", b"v1" * 100, age_days=30)
        _touch(self.downloads / "AIP_2027_CEO_Deck_v5.0.pptx", b"v5" * 200, age_days=15)
        _touch(self.downloads / "AIP_2027_CEO_Deck_v5.4.pptx", b"v54" * 300, age_days=2)

        report = self.engine.scan()
        by_name = {i.name: i for i in report.items}

        self.assertEqual(by_name["Goods Receipt PO.zip"].action, "trash")
        self.assertEqual(by_name["Goods Receipt PO.zip"].rule_id, "extracted_archives")
        self.assertEqual(by_name["EmptyExtract.zip"].action, "move")

        self.assertEqual(len(report.version_chains), 1)
        chain = report.version_chains[0]
        self.assertEqual(chain.latest_name, "AIP_2027_CEO_Deck_v5.4.pptx")
        self.assertEqual(len(chain.older_items), 2)

    def test_apply_collision_safety_and_full_undo_roundtrip(self):
        f_move = _touch(self.downloads / "Report.pdf", b"new-report-content", age_days=5)
        existing_dest = _touch(
            self.downloads / "_Sorted" / "Documents" / "Report.pdf",
            b"existing-different-content",
            age_days=20,
        )
        f_trash = _touch(self.downloads / "OldSetup.exe", b"win-installer", age_days=5)
        f_screen = _touch(self.desktop / "Screenshot 2026-12-07 at 10.00.00 AM.png", b"png-shot", age_days=2)
        f_prot = _touch(self.downloads / "SamplePassport.pdf", b"passport", age_days=30)

        report = self.engine.scan()
        res = self.engine.apply(report.items, mode="test", dry_run=False, safe_only=True)

        self.assertEqual(res["failed"], 0)
        self.assertEqual(res["moved"], 2)
        self.assertEqual(res["trashed"], 1)

        self.assertTrue(f_prot.exists())
        self.assertEqual(existing_dest.read_bytes(), b"existing-different-content")
        collided = self.downloads / "_Sorted" / "Documents" / "Report (2).pdf"
        self.assertTrue(collided.exists())
        self.assertEqual(collided.read_bytes(), b"new-report-content")
        self.assertFalse(f_move.exists())
        self.assertFalse(f_trash.exists())
        self.assertTrue((self.trash / "OldSetup.exe").exists())
        self.assertFalse(f_screen.exists())

        undo_res = self.engine.undo_run(res["run_id"])
        self.assertTrue(undo_res["ok"])
        self.assertEqual(undo_res["restored"], 3)

        self.assertTrue(f_move.exists() and f_move.read_bytes() == b"new-report-content")
        self.assertTrue(f_trash.exists() and f_trash.read_bytes() == b"win-installer")
        self.assertTrue(f_screen.exists() and f_screen.read_bytes() == b"png-shot")
        self.assertEqual(existing_dest.read_bytes(), b"existing-different-content")

        runs = self.journal.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["undoable_count"], 0)
        self.assertEqual(runs[0]["undone_count"], 3)


if __name__ == "__main__":
    unittest.main()
