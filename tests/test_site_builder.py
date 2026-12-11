"""Tests for static SSR marketing site and /vs-hazel + /vs-cleanmymac GEO/SEO output."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from declutter.site_builder import build_site


class TestSiteBuilder(unittest.TestCase):
    def test_builds_static_ssr_site_with_geo_artifacts_and_zero_ai_slop(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "site"
            res = build_site(out, domain="https://declutterpro.app")
            self.assertTrue(res["ok"])

            expected = [
                "index.html",
                "vs-hazel.html",
                "vs-cleanmymac.html",
                "styles.css",
                "simulator.js",
                "robots.txt",
                "sitemap.xml",
                "llms.txt",
                "_headers",
            ]
            for fn in expected:
                self.assertTrue((out / fn).exists(), f"Missing generated file: {fn}")

            robots = (out / "robots.txt").read_text(encoding="utf-8")
            for bot in ("OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "ClaudeBot", "Googlebot"):
                self.assertIn(bot, robots)
            self.assertIn("Sitemap: https://declutterpro.app/sitemap.xml", robots)

            sitemap = (out / "sitemap.xml").read_text(encoding="utf-8")
            for loc in (
                "https://declutterpro.app/",
                "https://declutterpro.app/vs-hazel",
                "https://declutterpro.app/vs-cleanmymac",
            ):
                self.assertIn(loc, sitemap)

            llms = (out / "llms.txt").read_text(encoding="utf-8")
            self.assertIn("# Declutter", llms)
            self.assertIn("YYYY-MM-DD_Vendor_DocType_Amount.pdf", llms)
            self.assertIn("https://declutterpro.app/vs-hazel", llms)
            self.assertIn("https://declutterpro.app/vs-cleanmymac", llms)

            for page_name in ("index.html", "vs-hazel.html", "vs-cleanmymac.html"):
                html_text = (out / page_name).read_text(encoding="utf-8")
                self.assertNotIn("✨", html_text)
                self.assertNotIn("Supercharge your workflow", html_text)
                self.assertIn("<table>", html_text)
                ld_blocks = re.findall(
                    r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
                    html_text,
                    re.DOTALL,
                )
                self.assertGreaterEqual(len(ld_blocks), 2, f"Missing JSON-LD on {page_name}")
                types = [json.loads(b)["@type"] for b in ld_blocks]
                self.assertIn("SoftwareApplication", types)
                self.assertIn("FAQPage", types)

            home = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("sim-input", home)
            self.assertIn("MIT License", home)
            self.assertIn("github.com/IzNawtThere/declutter", home)

            vs_hazel = (out / "vs-hazel.html").read_text(encoding="utf-8")
            self.assertIn("Hazel 6", vs_hazel)
            self.assertIn("1-click Undo", vs_hazel)

            vs_cmm = (out / "vs-cleanmymac.html").read_text(encoding="utf-8")
            self.assertIn("CleanMyMac", vs_cmm)
            self.assertIn("Protected Vault", vs_cmm)


if __name__ == "__main__":
    unittest.main()
