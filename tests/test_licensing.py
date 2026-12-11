"""Tests for Paddle MoR license activation, offline grace window, and Free mode entitlements."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from declutter.journal import Journal
from declutter.licensing import LicenseManager
from declutter.models import LicenseSettings


class TestLicensing(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.now = 1_800_000_000.0
        self.settings = LicenseSettings(
            api_base_url="https://api.declutterpro.app/v1/licenses",
            free_smart_rename_limit=10,
            offline_grace_days=30,
        )
        self.journal = Journal(self.tmp_path / "journal.sqlite3")
        self.lm = LicenseManager(
            self.settings,
            license_path=self.tmp_path / "license.json",
            use_keychain=False,
            now_fn=lambda: self.now,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_generous_free_mode_defaults(self):
        ent = self.lm.entitlements(self.journal)
        self.assertEqual(ent["tier"], "free")
        self.assertFalse(ent["is_pro"])
        self.assertTrue(ent["core_engine_unlimited"])
        self.assertEqual(ent["smart_rename_free_limit"], 10)
        self.assertEqual(ent["smart_rename_remaining"], 10)
        self.assertEqual(ent["billing_trust"]["mor"], "Paddle")
        self.assertEqual(ent["billing_trust"]["refund_window_days"], 14)

    def test_activate_validate_offline_grace_and_deactivate(self):
        calls: list[tuple[str, dict]] = []

        def mock_post(url: str, payload: dict):
            calls.append((url, payload))
            if url.endswith("/activate"):
                return 200, {
                    "valid": True,
                    "status": "active",
                    "plan": "pro_annual",
                    "activation_id": "act_paddle_99",
                    "customer_email": "maker@example.com",
                    "expires_at": self.now + (365 * 86400),
                    "manage_url": "https://customer-portal.paddle.com/test",
                }
            if url.endswith("/validate"):
                return 200, {"valid": True, "status": "active"}
            if url.endswith("/deactivate"):
                return 200, {"ok": True}
            return 404, {"error": "unknown"}

        act = self.lm.activate("DPRO-ABCD-EFGH-IJKL-MNOP", transport=mock_post)
        self.assertTrue(act["ok"])
        self.assertEqual(act["license"]["key_masked"], "DPRO-••••-••••-MNOP")

        ent = self.lm.entitlements(self.journal)
        self.assertTrue(ent["is_pro"])
        self.assertTrue(ent["smart_rename_unlimited"])
        self.assertIsNone(ent["smart_rename_remaining"])

        # Advance 10 days -> offline failure keeps Pro active in grace mode
        self.now += 10 * 86400

        def offline_post(url: str, payload: dict):
            raise RuntimeError("Network unreachable")

        val_grace = self.lm.validate(force_online=True, transport=offline_post)
        self.assertTrue(val_grace["ok"])
        self.assertTrue(val_grace.get("offline_grace"))
        self.assertTrue(self.lm.entitlements(self.journal)["is_pro"])

        # Advance past 30-day offline grace -> downgrades cleanly to Free (never locks core)
        self.now += 25 * 86400
        val_exp = self.lm.validate(force_online=True, transport=offline_post)
        self.assertFalse(val_exp["ok"])
        ent_after = self.lm.entitlements(self.journal)
        self.assertFalse(ent_after["is_pro"])
        self.assertTrue(ent_after["core_engine_unlimited"])

        # Reactivate and verify 2-click deactivation reverts cleanly
        self.lm.activate("DPRO-ABCD-EFGH-IJKL-MNOP", transport=mock_post)
        deact = self.lm.deactivate(transport=mock_post)
        self.assertTrue(deact["ok"])
        self.assertTrue(deact["remote_deactivated"])
        self.assertEqual(self.lm.entitlements(self.journal)["tier"], "free")


if __name__ == "__main__":
    unittest.main()
