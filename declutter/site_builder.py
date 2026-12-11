"""Static SSR landing site + /vs-hazel and /vs-cleanmymac GEO/SEO generator powered by geo_kit.py."""
from __future__ import annotations

import html
import importlib.util
import json
import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__

DEFAULT_DOMAIN = "https://declutterpro.app"
DEFAULT_SITE_OUT = Path(__file__).resolve().parent.parent / "site"


def _load_geo_kit():
    candidates = []
    env_path = os.environ.get("DECLUTTER_GEO_KIT_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.extend(
        [
            Path(__file__).resolve().parent.parent.parent / "studio" / "templates" / "geo_kit.py",
        ]
    )
    for cand in candidates:
        if cand.exists():
            spec = importlib.util.spec_from_file_location("studio_geo_kit", str(cand))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules["studio_geo_kit"] = mod
                spec.loader.exec_module(mod)
                return mod
    raise FileNotFoundError(
        "Could not locate geo_kit.py (checked DECLUTTER_GEO_KIT_PATH and ~/projects/studio/templates/geo_kit.py)"
    )


def build_declutter_profile(domain: str = DEFAULT_DOMAIN):
    geo_kit = _load_geo_kit()
    base = domain.rstrip("/")
    return geo_kit.GeoAppProfile(
        name="Declutter",
        domain=base,
        tagline="Open-source macOS file hygiene, semantic document naming, and 1-click SQLite undo.",
        direct_answer_summary=(
            "Declutter is a free, MIT-licensed open-source macOS file organizer and cleanup utility "
            "for Downloads, Desktop, and custom folders. Every cleanup uses "
            "native FileManager.trashItem with Finder Put Back (0 permanent deletes) and SQLite transactional "
            "1-click undo, blocks Protected Vault files and OneDrive paths, and optionally renames messy PDFs "
            "and screenshots into YYYY-MM-DD_Vendor_DocType_Amount.pdf after a dry-run preview."
        ),
        category="UtilitiesApplication",
        operating_system="macOS 14+",
        pricing_tiers=[
            {
                "name": "Open Source (MIT)",
                "price": "0",
                "currency": "USD",
                "billing": " forever (100% free & self-hosted on GitHub)",
            },
        ],
        features=[
            "Zero permanent deletes: native Swift FileManager.trashItem preserves Finder Put Back",
            "1-click SQLite transactional undo for entire runs or individual files (including Trash items)",
            "Protected Vault guard shields passports, resumes, recovery codes, .env, private keys, and tax/bank files",
            "OneDrive and ~/Library/CloudStorage blocklist prevents accidental cloud sync deletions",
            "Exact SHA-256 duplicate detection and advisory version-chain grouping",
            "24-hour Desktop grace period and 120-second active-download cooldown",
            "Optional Smart Rename & Auto-File converts IMG_4021.pdf and Scan001.pdf into YYYY-MM-DD_Vendor_DocType_Amount.pdf via Claude Vision/PDF",
        ],
        key_stats=[
            "0 permanent deletes across all automated and manual cleanup runs",
            "20+ built-in macOS classification rules active in under 60 seconds",
            "24-hour Desktop grace period + 120-second settle window before background launchd acts",
            "10 free Smart Rename actions included locally before paying; $29/yr or $49 lifetime Pro via Paddle MoR",
            "30-day offline license grace cache with 2-click self-serve deactivation and 14-day refund window",
        ],
        pages=["/", "/vs-hazel", "/vs-cleanmymac"],
        faqs=[
            (
                "Does Declutter Pro ever permanently delete files?",
                "No. Every deletion calls macOS FileManager.trashItem(at:resultingItemURL:) so Finder Put Back stays intact and the SQLite journal records the exact Trash path for 1-click undo.",
            ),
            (
                "How does Protected Vault keep passports, keys, and OneDrive safe?",
                "Files matching Protected Vault patterns (passports, visas, recovery codes, .pem/.key/.env, tax and bank statements) are never auto-trashed, never hashed, and blocked from Smart Rename uploads. OneDrive and ~/Library/CloudStorage paths are permanently rejected.",
            ),
            (
                "How does Smart Rename & Auto-File work on IMG_4021.pdf or Scan001.pdf?",
                "Using your Anthropic API key (stored in macOS Keychain) or a Pro license, Claude Vision/PDF inspects selected non-protected scans and proposes YYYY-MM-DD_Vendor_DocType_Amount.pdf in a dry-run table you can edit before applying and undo in 1 click.",
            ),
            (
                "What is included in Free Mode vs Pro?",
                "Local Free ($0 forever) includes unlimited scanning, 20+ rules, SHA-256 deduplication, version-chain detection, Protected Vault, native Trash Put Back, SQLite undo, and 10 Smart Rename actions. Pro ($29/yr or $49 one-time via Paddle) unlocks unlimited Smart Rename & Auto-File.",
            ),
            (
                "How does Declutter Pro compare to Hazel 6?",
                "Hazel excels at bespoke multi-level AppleScript folder workflows you build from scratch. Declutter Pro ships ready for Downloads and Desktop with Protected Vault guards, SHA-256 duplicate detection, SQLite run-level undo, and semantic PDF renaming.",
            ),
            (
                "How does Declutter Pro compare to CleanMyMac?",
                "CleanMyMac focuses on system caches, app uninstallers, and malware scans. Declutter Pro focuses strictly on non-destructive Downloads, Desktop, and document organization with zero permanent deletes and semantic PDF/screenshot renaming.",
            ),
        ],
    )


_SITE_CSS = """\
:root {
  --bg: #f6f6f4;
  --surface: #ffffff;
  --surface-muted: #efefec;
  --ink: #141413;
  --ink-muted: #5c5c57;
  --border: #e2e2dc;
  --border-strong: #cbc9c0;
  --accent: #0071e3;
  --accent-hover: #0062c4;
  --accent-soft: #eef5fd;
  --green: #16794c;
  --green-soft: #eaf6ef;
  --amber: #9c5b00;
  --amber-soft: #fdf4e4;
  --red: #b92b36;
  --red-soft: #fdecef;
  --dark-card: #161618;
  --dark-border: #2a2a2f;
  --dark-ink: #f4f4f6;
  --dark-muted: #a1a1aa;
  --radius: 12px;
  --font: -apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "Segoe UI", sans-serif;
  --mono: "SF Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font);
  font-size: 16px;
  line-height: 1.58;
  -webkit-font-smoothing: antialiased;
}

a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code, .mono {
  font-family: var(--mono);
  font-size: 0.88em;
}
.num { font-variant-numeric: tabular-nums; }

.wrap {
  max-width: 1080px;
  margin: 0 auto;
  padding: 0 24px;
}

/* Header */
.site-header {
  position: sticky;
  top: 0;
  z-index: 40;
  background: rgba(246, 246, 244, 0.9);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}
.nav-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  height: 60px;
}
.brand-link {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--ink);
  font-weight: 700;
  font-size: 15.5px;
  letter-spacing: -0.02em;
}
.brand-link:hover { text-decoration: none; }
.brand-mark {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: #18181b;
  border: 1px solid rgba(0, 0, 0, 0.16);
  display: grid;
  place-items: center;
  color: #f4f4f5;
}
.brand-mark svg { width: 16px; height: 16px; }
.nav-links {
  display: flex;
  align-items: center;
  gap: 20px;
  font-size: 14px;
}
.nav-links a { color: var(--ink-muted); font-weight: 500; }
.nav-links a:hover, .nav-links a.active { color: var(--ink); text-decoration: none; }
.nav-cta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--ink);
  color: #ffffff !important;
  padding: 7px 14px;
  border-radius: 8px;
  font-weight: 600;
  font-size: 13.5px;
}
.nav-cta:hover { background: #2c2c2a; }

/* Hero */
.hero { padding: 64px 0 48px; }
.hero-grid {
  display: grid;
  grid-template-columns: 1.05fr 0.95fr;
  gap: 36px;
  align-items: center;
}
.eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink-muted);
  background: var(--surface);
  border: 1px solid var(--border);
  padding: 4px 11px;
  border-radius: 999px;
  margin-bottom: 16px;
}
h1 {
  margin: 0 0 16px;
  font-size: clamp(32px, 4.4vw, 46px);
  line-height: 1.12;
  letter-spacing: -0.03em;
  font-weight: 700;
}
.lead {
  font-size: 17.5px;
  color: var(--ink-muted);
  margin: 0 0 24px;
  max-width: 58ch;
}
.cta-row {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  align-items: center;
  margin-bottom: 14px;
}
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 11px 18px;
  border-radius: 9px;
  font-size: 14.5px;
  font-weight: 600;
  border: 1px solid transparent;
  cursor: pointer;
  font-family: inherit;
}
.btn-primary { background: var(--accent); color: #ffffff; }
.btn-primary:hover { background: var(--accent-hover); text-decoration: none; }
.btn-secondary {
  background: var(--surface);
  color: var(--ink);
  border-color: var(--border-strong);
}
.btn-secondary:hover { background: var(--surface-muted); text-decoration: none; }
.meta-caption {
  font-size: 13px;
  color: var(--ink-muted);
}

/* Raycast-inspired dark window preview */
.mac-window {
  background: var(--dark-card);
  color: var(--dark-ink);
  border: 1px solid var(--dark-border);
  border-radius: 14px;
  box-shadow: 0 22px 50px rgba(20, 20, 19, 0.14);
  overflow: hidden;
}
.mac-titlebar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border-bottom: 1px solid var(--dark-border);
  background: #1c1c1f;
  font-size: 12px;
  color: var(--dark-muted);
}
.traffic { display: flex; gap: 6px; }
.traffic span { width: 10px; height: 10px; border-radius: 50%; background: #3a3a40; }
.mac-body { padding: 14px; display: flex; flex-direction: column; gap: 8px; font-size: 12.5px; }
.preview-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 11px;
  border-radius: 8px;
  background: #1f1f23;
  border: 1px solid #2b2b31;
}
.preview-row .src { color: var(--dark-muted); font-family: var(--mono); font-size: 11.5px; }
.preview-row .dst { color: #ffffff; font-family: var(--mono); font-size: 11.5px; font-weight: 600; }
.tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
}
.tag-move { background: rgba(10, 132, 255, 0.18); color: #6bb5ff; }
.tag-trash { background: rgba(229, 72, 77, 0.18); color: #ff8589; }
.tag-vault { background: rgba(48, 164, 108, 0.18); color: #67d69e; }
.tag-light-move { background: var(--accent-soft); color: var(--accent); }
.tag-light-trash { background: var(--red-soft); color: var(--red); }
.tag-light-vault { background: var(--green-soft); color: var(--green); }
.tag-light-review { background: var(--amber-soft); color: var(--amber); }

/* Sections */
.section { padding: 48px 0; border-top: 1px solid var(--border); }
.section h2 {
  margin: 0 0 10px;
  font-size: 26px;
  letter-spacing: -0.02em;
}
.section-sub {
  margin: 0 0 26px;
  color: var(--ink-muted);
  max-width: 66ch;
}

.guarantees-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 20px;
}
.card h3 { margin: 0 0 6px; font-size: 16px; letter-spacing: -0.01em; }
.card p { margin: 0; font-size: 14px; color: var(--ink-muted); }

/* Interactive Simulator */
.sim-box {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 22px;
}
.sim-controls {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.sim-controls input[type="text"] {
  flex: 1;
  min-width: 240px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--border-strong);
  font-family: var(--mono);
  font-size: 13.5px;
  background: var(--bg);
  color: var(--ink);
}
.sample-chips {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.sample-chip {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 12px;
  font-family: var(--mono);
  color: var(--ink-muted);
  cursor: pointer;
}
.sample-chip:hover { border-color: var(--ink); color: var(--ink); }
.sim-result {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.sim-kv strong { display: block; font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--ink-muted); margin-bottom: 3px; }

/* Tables */
.table-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow-x: auto;
}
table { width: 100%; border-collapse: collapse; font-size: 14.5px; }
th, td { padding: 13px 16px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
th { background: var(--surface-muted); font-size: 12.5px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--ink-muted); }
tr:last-child td { border-bottom: none; }

/* Pricing */
.pricing-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}
.price-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 22px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.price-card.featured { border-color: var(--ink); box-shadow: 0 8px 24px rgba(20, 20, 19, 0.06); }
.price-fig { font-size: 32px; font-weight: 700; letter-spacing: -0.03em; }
.price-fig span { font-size: 14px; font-weight: 500; color: var(--ink-muted); }
.price-list { margin: 0; padding-left: 18px; color: var(--ink-muted); font-size: 14px; display: flex; flex-direction: column; gap: 6px; }
.trust-strip {
  margin-top: 18px;
  padding: 16px 20px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  font-size: 13.5px;
  color: var(--ink-muted);
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.trust-strip strong { display: block; color: var(--ink); margin-bottom: 2px; }

/* FAQ */
.faq-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.faq-item { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; }
.faq-item h3 { margin: 0 0 6px; font-size: 15.5px; }
.faq-item p { margin: 0; font-size: 14px; color: var(--ink-muted); }

/* Footer */
.site-footer {
  border-top: 1px solid var(--border);
  padding: 32px 0 48px;
  font-size: 13.5px;
  color: var(--ink-muted);
}
.footer-flex { display: flex; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.footer-links { display: flex; gap: 18px; flex-wrap: wrap; }

@media (max-width: 860px) {
  .hero-grid, .guarantees-grid, .pricing-grid, .faq-list, .trust-strip, .sim-result {
    grid-template-columns: 1fr;
  }
  .nav-links { gap: 12px; }
  .nav-links .hide-sm { display: none; }
}
"""


_SIMULATOR_JS = """\
(() => {
  "use strict";

  const SAMPLES = {
    "IMG_4021.pdf": {
      action: "Smart Rename + Move",
      badge: "tag-light-move",
      category: "Finance & Receipts",
      rule: "Smart Rename (Claude Vision/PDF)",
      destination: "~/Downloads/_Sorted/Finance & Receipts/2026/2026-12-09_Stripe_Invoice_USD49.00.pdf",
      safety: "Dry-run preview shown first; SQLite journal records original IMG_4021.pdf for 1-click Undo.",
      protected: "No"
    },
    "Scan001.pdf": {
      action: "Smart Rename + Move",
      badge: "tag-light-move",
      category: "Finance & Receipts",
      rule: "Smart Rename (Claude Vision/PDF)",
      destination: "~/Downloads/_Sorted/Finance & Receipts/2026/2026-12-04_AWS_Receipt_USD18.40.pdf",
      safety: "Dry-run preview shown first; collision-safe unique_path prevents overwriting existing files.",
      protected: "No"
    },
    "SamplePassport.pdf": {
      action: "Review (Protected Vault)",
      badge: "tag-light-vault",
      category: "Personal & Vault",
      rule: "protected_personal_vault",
      destination: "~/Downloads/_Sorted/Personal & Vault/SamplePassport.pdf",
      safety: "Hard Guard: NEVER auto-trashed, NEVER hashed, NEVER uploaded to Claude Vision or external APIs.",
      protected: "Yes — Protected Vault"
    },
    "Screenshot 2026-12-09 at 11.18.16 AM.png": {
      action: "Move (after 24h Desktop grace)",
      badge: "tag-light-move",
      category: "Screenshots",
      rule: "desktop_screenshots",
      destination: "~/Pictures/Screenshots/2026-12/Screenshot 2026-12-09 at 11.18.16 AM.png",
      safety: "Fresh Desktop files wait 24h before moving; optional Smart Rename turns into 2026-12-09_Raycast_Screenshot.png.",
      protected: "No"
    },
    "Firefox 161.0.dmg": {
      action: "Move to macOS Trash (>= 3d old)",
      badge: "tag-light-trash",
      category: "Installers",
      rule: "macos_installers",
      destination: "macOS Trash via FileManager.trashItem (Put Back preserved)",
      safety: "0 permanent deletes. Finder Put Back and 1-click SQLite Undo both restore the .dmg.",
      protected: "No"
    },
    "NAS(1).xlsx": {
      action: "Trash Exact Copy / Move Distinct",
      badge: "tag-light-trash",
      category: "Exact Duplicates",
      rule: "exact_duplicates",
      destination: "macOS Trash only if SHA-256 matches NAS.xlsx byte-for-byte",
      safety: "Size + SHA-256 digest checked before flagging. Distinct (1) files are never deleted.",
      protected: "No"
    },
    "/Users/name/OneDrive/Contract.pdf": {
      action: "Blocked by Safety Guard",
      badge: "tag-light-vault",
      category: "Blocked Boundary",
      rule: "is_forbidden_path",
      destination: "Untouched (refused to watch or modify)",
      safety: "OneDrive, ~/Library/CloudStorage, /System, and ~ root are permanently blocked.",
      protected: "Yes — Forbidden Boundary"
    }
  };

  function classify(raw) {
    const input = (raw || "").trim();
    if (!input) return SAMPLES["IMG_4021.pdf"];
    if (SAMPLES[input]) return SAMPLES[input];

    const lower = input.toLowerCase();
    const base = input.split("/").pop() || input;

    if (lower.includes("onedrive") || lower.includes("/library/cloudstorage") || lower.startsWith("/system")) {
      return {
        action: "Blocked by Safety Guard",
        badge: "tag-light-vault",
        category: "Blocked Boundary",
        rule: "is_forbidden_path",
        destination: "Untouched (refused to watch or write)",
        safety: "OneDrive, ~/Library/CloudStorage, and system directories are permanently blocked.",
        protected: "Yes — Forbidden Boundary"
      };
    }

    if (/passport|immigration|visa|resume|recovery.?code|2fa|seed.?phrase|\\.pem$|\\.key$|\\.env|bank.?statement|payslip|tax.?return/.test(lower)) {
      return {
        action: "Review (Protected Vault)",
        badge: "tag-light-vault",
        category: "Personal & Vault",
        rule: "protected_personal_vault",
        destination: "~/Downloads/_Sorted/Personal & Vault/" + base,
        safety: "Protected Vault: never auto-trashed, never hashed, and never sent to Smart Rename APIs.",
        protected: "Yes — Protected Vault"
      };
    }

    if (/\\.(dmg|pkg|exe|msi)$/.test(lower)) {
      return {
        action: "Move to macOS Trash",
        badge: "tag-light-trash",
        category: "Installers",
        rule: lower.endsWith(".exe") || lower.endsWith(".msi") ? "windows_installers_on_mac" : "macos_installers",
        destination: "macOS Trash via FileManager.trashItem (Put Back preserved)",
        safety: "Reversible via Finder Put Back or Declutter Undo.",
        protected: "No"
      };
    }

    if (/^(img|scan|document|untitled|image|screenshot|cleanshot)/i.test(base) && /\\.(pdf|png|jpe?g|webp|heic)$/i.test(base)) {
      const ext = base.slice(base.lastIndexOf(".")).toLowerCase();
      return {
        action: "Smart Rename + Move",
        badge: "tag-light-move",
        category: "Documents",
        rule: "Smart Rename (Claude Vision/PDF)",
        destination: "~/Downloads/_Sorted/Documents/2026-12-09_Vendor_Document" + ext,
        safety: "Dry-run preview shown first; 1-click SQLite Undo restores " + base + ".",
        protected: "No"
      };
    }

    if (/\\.(pdf|docx?|md|txt)$/.test(lower)) {
      return {
        action: "Move / Classify",
        badge: "tag-light-move",
        category: "Documents",
        rule: "documents_general",
        destination: "~/Downloads/_Sorted/Documents/" + base,
        safety: "Collision-safe unique_path move; recorded in SQLite journal for 1-click Undo.",
        protected: "No"
      };
    }

    return {
      action: "Keep in Place",
      badge: "tag-light-review",
      category: "Uncategorized",
      rule: "unmatched_keep",
      destination: base + " (left untouched)",
      safety: "Files that do not match a rule are never touched.",
      protected: "No"
    };
  }

  function render(raw) {
    const r = classify(raw);
    const out = document.getElementById("sim-result");
    if (!out) return;
    document.getElementById("sim-action").innerHTML = `<span class="tag ${r.badge}">${r.action}</span>`;
    document.getElementById("sim-rule").textContent = `${r.rule} (${r.category})`;
    document.getElementById("sim-dest").textContent = r.destination;
    document.getElementById("sim-safety").textContent = `${r.protected} · ${r.safety}`;
  }

  const input = document.getElementById("sim-input");
  const btn = document.getElementById("sim-run");
  if (input && btn) {
    btn.addEventListener("click", () => render(input.value));
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") render(input.value);
    });
    document.querySelectorAll(".sample-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        input.value = chip.dataset.sample || "";
        render(input.value);
      });
    });
  }
})();
"""


def _render_shell(
    *,
    title: str,
    description: str,
    canonical_url: str,
    active_nav: str,
    json_ld_html: str,
    body_html: str,
    include_simulator_js: bool = False,
) -> str:
    def nav_cls(key: str) -> str:
        return "active" if active_nav == key else ""

    sim_script = '<script src="/simulator.js" defer></script>' if include_simulator_js else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title)}</title>
  <meta name="description" content="{html.escape(description)}" />
  <link rel="canonical" href="{html.escape(canonical_url)}" />
  <meta property="og:title" content="{html.escape(title)}" />
  <meta property="og:description" content="{html.escape(description)}" />
  <meta property="og:type" content="website" />
  <meta property="og:url" content="{html.escape(canonical_url)}" />
  <link rel="stylesheet" href="/styles.css" />
  {json_ld_html}
</head>
<body>
  <header class="site-header">
    <div class="wrap nav-bar">
      <a href="/" class="brand-link">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
            <path d="M4 7h16"/><path d="M7 12h10"/><path d="M10 17h4"/>
          </svg>
        </span>
        <span>Declutter Pro</span>
      </a>
      <nav class="nav-links" aria-label="Primary">
        <a href="/#simulator" class="hide-sm">Live Simulator</a>
        <a href="/vs-hazel" class="{nav_cls('vs-hazel')}">vs Hazel</a>
        <a href="/vs-cleanmymac" class="{nav_cls('vs-cleanmymac')}">vs CleanMyMac</a>
        <a href="https://github.com/IzNawtThere/declutter" class="nav-cta" target="_blank" rel="noopener">GitHub (MIT)</a>
      </nav>
    </div>
  </header>

  <main>
    {body_html}
  </main>

  <footer class="site-footer">
    <div class="wrap footer-flex">
      <div>
        <strong>Declutter {html.escape(__version__)}</strong> · Open-source macOS 14+ file organizer &amp; semantic document renamer.
        Zero permanent deletes · MIT License.
      </div>
      <div class="footer-links">
        <a href="/">Home</a>
        <a href="/vs-hazel">Declutter Pro vs Hazel</a>
        <a href="/vs-cleanmymac">Declutter Pro vs CleanMyMac</a>
        <a href="/llms.txt">llms.txt</a>
        <a href="/sitemap.xml">sitemap.xml</a>
      </div>
    </div>
  </footer>
  {sim_script}
</body>
</html>
"""


def _render_home_page(profile: Any, geo_kit: Any) -> str:
    base = profile.domain.rstrip("/")
    org_ld = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "name": "Declutter Pro",
        "url": base,
    }
    json_ld = geo_kit.generate_json_ld_scripts(profile) + (
        '\n<script type="application/ld+json">\n' + json.dumps(org_ld, indent=2) + "\n</script>"
    )

    overview_table = geo_kit.render_comparison_table_html(
        ["Capability", "Declutter Pro", "Hazel 6", "CleanMyMac"],
        [
            ["Primary Job", "Downloads/Desktop hygiene + semantic PDF renaming", "DIY folder rules + AppleScript automation", "System cache cleaning + app uninstaller"],
            ["Zero Permanent Deletes", "Yes — 100% FileManager.trashItem (Put Back)", "Optional Trash action per rule", "Permanent system/cache deletions"],
            ["1-Click SQLite Run Undo", "Yes — full run or single-file undo from Trash", "No built-in run journal undo", "No run-level file move undo"],
            ["Protected Vault + OneDrive Guard", "Yes — built-in regex + CloudStorage blocklist", "Manual exclude conditions", "None for user documents"],
            ["Smart PDF/Scan Renaming", "YYYY-MM-DD_Vendor_DocType_Amount.pdf (dry-run)", "Manual regex + AppleScript tokens", "Not included"],
            ["Pricing", "$0 core forever · $29/yr or $49 lifetime", "$42 single license + paid upgrades", "~$39.95/yr subscription or ~$119.95 once"],
        ],
    )

    faq_html = "\n".join(
        f'<article class="faq-item"><h3>{html.escape(q)}</h3><p>{html.escape(a)}</p></article>'
        for q, a in profile.faqs
    )

    body = f"""
    <section class="hero">
      <div class="wrap hero-grid">
        <div>
          <div class="eyebrow">macOS 14+ Native Menu Bar &amp; CLI · Zero Permanent Deletes</div>
          <h1>Calm Downloads &amp; Desktop cleanup with 1-click SQLite undo.</h1>
          <p class="lead">
            <strong>Declutter Pro</strong> is a native macOS file organizer and semantic renamer ($0 local core forever; $29/yr or $49 lifetime) built for messy <code>~/Downloads</code> and <code>~/Desktop</code> folders. Every deletion uses macOS Trash Put Back, every move is reversible in SQLite, and messy scans like <code>IMG_4021.pdf</code> become <code>2026-12-09_Stripe_Invoice_USD49.00.pdf</code> after a dry-run diff.
          </p>
          <div class="cta-row">
            <a class="btn btn-primary" href="#pricing">Download Free for macOS</a>
            <a class="btn btn-secondary" href="#simulator">Test Filename Rules Live</a>
          </div>
          <div class="meta-caption num">
            Notarized universal/Apple Silicon <code>.dmg</code> · 10 free Smart Renames included · No account required for Free Mode.
          </div>
        </div>

        <div class="mac-window" aria-label="Dry-run preview example">
          <div class="mac-titlebar">
            <div class="traffic"><span></span><span></span><span></span></div>
            <div>Declutter Pro — Dry-Run Preview (0 files modified)</div>
            <div class="mono">⌘R</div>
          </div>
          <div class="mac-body">
            <div class="preview-row">
              <div>
                <div class="src">IMG_4021.pdf</div>
                <div class="dst">→ Finance &amp; Receipts/2026/2026-12-09_Stripe_Invoice_USD49.00.pdf</div>
              </div>
              <span class="tag tag-move">Smart Rename</span>
            </div>
            <div class="preview-row">
              <div>
                <div class="src">Scan001.pdf</div>
                <div class="dst">→ Finance &amp; Receipts/2026/2026-12-04_AWS_Receipt_USD18.40.pdf</div>
              </div>
              <span class="tag tag-move">Auto-File</span>
            </div>
            <div class="preview-row">
              <div>
                <div class="src">Firefox 161.0.dmg (198 MB · 9d old)</div>
                <div class="dst">→ macOS Trash (FileManager.trashItem · Put Back intact)</div>
              </div>
              <span class="tag tag-trash">Trash</span>
            </div>
            <div class="preview-row">
              <div>
                <div class="src">SamplePassport.pdf</div>
                <div class="dst">→ Shielded by Protected Vault (never hashed, never sent externally)</div>
              </div>
              <span class="tag tag-vault">Protected</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="wrap">
        <h2>Built around five non-negotiable macOS safety guarantees</h2>
        <p class="section-sub">Clean defaults first, quiet background automation second. Every operation writes an audit row in SQLite before files settle.</p>
        <div class="guarantees-grid">
          <div class="card">
            <h3>1. Zero Permanent Deletes</h3>
            <p>All cleanup goes through native Swift <code>FileManager.trashItem(at:resultingItemURL:)</code>, preserving macOS Finder Put Back and recording the Trash URL.</p>
          </div>
          <div class="card">
            <h3>2. 1-Click Transactional Undo</h3>
            <p>Reverse an entire run or a single file with <code>declutter undo</code> or from History, even pulling items straight back out of macOS Trash.</p>
          </div>
          <div class="card">
            <h3>3. Protected Vault Guard</h3>
            <p>Passports, immigration PDFs, resumes, recovery codes, <code>.env</code>, private keys, and bank/tax docs are shielded from auto-trash and external Vision APIs.</p>
          </div>
          <div class="card">
            <h3>4. OneDrive &amp; CloudStorage Guard</h3>
            <p>Permanently refuses to watch or write into OneDrive, <code>~/Library/CloudStorage</code>, system folders, or <code>~</code> root directly.</p>
          </div>
          <div class="card">
            <h3>5. Collision-Safe &amp; SHA-256 Verified</h3>
            <p>Never overwrites an existing destination file (appends <code>(2)</code>), ignores active <code>.crdownload</code> transfers, and verifies duplicates by full SHA-256 digest.</p>
          </div>
          <div class="card">
            <h3>6. Smart Rename &amp; Auto-File</h3>
            <p>Optional Claude Vision/PDF inspector turns <code>IMG_4021.pdf</code> into <code>YYYY-MM-DD_Vendor_DocType_Amount.pdf</code> with an editable dry-run table.</p>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="simulator">
      <div class="wrap">
        <h2>Interactive Rule &amp; Smart Rename Simulator</h2>
        <p class="section-sub">Test how Declutter Pro classifies any filename or path locally in your browser before downloading or activating a key.</p>
        <div class="sim-box">
          <div class="sim-controls">
            <input id="sim-input" type="text" value="IMG_4021.pdf" aria-label="Filename or path to test" />
            <button id="sim-run" class="btn btn-primary" type="button">Explain Rule &amp; Preview</button>
          </div>
          <div class="sample-chips">
            <button type="button" class="sample-chip" data-sample="IMG_4021.pdf">IMG_4021.pdf</button>
            <button type="button" class="sample-chip" data-sample="Scan001.pdf">Scan001.pdf</button>
            <button type="button" class="sample-chip" data-sample="SamplePassport.pdf">SamplePassport.pdf</button>
            <button type="button" class="sample-chip" data-sample="Screenshot 2026-12-09 at 11.18.16 AM.png">Screenshot 2026-12-09...</button>
            <button type="button" class="sample-chip" data-sample="Firefox 161.0.dmg">Firefox 161.0.dmg</button>
            <button type="button" class="sample-chip" data-sample="NAS(1).xlsx">NAS(1).xlsx</button>
            <button type="button" class="sample-chip" data-sample="/Users/name/OneDrive/Contract.pdf">OneDrive/Contract.pdf</button>
          </div>
          <div id="sim-result" class="sim-result">
            <div class="sim-kv">
              <strong>Planned Action</strong>
              <div id="sim-action"><span class="tag tag-light-move">Smart Rename + Move</span></div>
            </div>
            <div class="sim-kv">
              <strong>Matched Rule &amp; Category</strong>
              <div id="sim-rule">Smart Rename (Claude Vision/PDF) (Finance &amp; Receipts)</div>
            </div>
            <div class="sim-kv">
              <strong>Destination Preview</strong>
              <div id="sim-dest" class="mono">~/Downloads/_Sorted/Finance &amp; Receipts/2026/2026-12-09_Stripe_Invoice_USD49.00.pdf</div>
            </div>
            <div class="sim-kv">
              <strong>Safety &amp; Protected Status</strong>
              <div id="sim-safety">No · Dry-run preview shown first; SQLite journal records original IMG_4021.pdf for 1-click Undo.</div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="wrap">
        <h2>How Declutter Pro compares</h2>
        <p class="section-sub">Honest breakdown against rule-automation and system-cleaner tools. Read full guides for <a href="/vs-hazel">Hazel 6</a> and <a href="/vs-cleanmymac">CleanMyMac</a>.</p>
        <div class="table-card">
          {overview_table}
        </div>
      </div>
    </section>

    <section class="section" id="open-source">
      <div class="wrap">
        <h2>100% Free &amp; Open Source (MIT License)</h2>
        <p class="section-sub">Run locally on macOS with zero subscriptions, zero telemetry, and full source visibility on GitHub.</p>
        <div class="cta-row">
          <a class="btn btn-primary" href="https://github.com/IzNawtThere/declutter" target="_blank" rel="noopener">Clone on GitHub (MIT)</a>
          <a class="btn btn-secondary" href="#simulator">Test Rules in Browser</a>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="wrap">
        <h2>Frequently asked questions</h2>
        <p class="section-sub">Straight technical answers on file safety, Claude Vision usage, and licensing.</p>
        <div class="faq-list">
          {faq_html}
        </div>
      </div>
    </section>
    """

    return _render_shell(
        title="Declutter Pro — Calm macOS File Organizer & Semantic Document Renamer",
        description=profile.direct_answer_summary,
        canonical_url=f"{base}/",
        active_nav="home",
        json_ld_html=json_ld,
        body_html=body,
        include_simulator_js=True,
    )


def _render_vs_hazel_page(profile: Any, geo_kit: Any) -> str:
    base = profile.domain.rstrip("/")
    vs_faqs = [
        (
            "Can Declutter Pro replace Hazel for Downloads and Desktop?",
            "Yes. Declutter Pro ships with 20+ pre-tuned macOS rules (installers, screenshots, receipts, legal docs, archives), SHA-256 duplicate detection, and 1-click SQLite undo out of the box.",
        ),
        (
            "When should I still choose Hazel 6 instead of Declutter Pro?",
            "Choose Hazel 6 if you need deeply nested multi-subfolder automation with custom AppleScript, shell scripts, or Automator workflows that you prefer writing manually.",
        ),
    ]
    sub_profile = geo_kit.GeoAppProfile(
        name="Declutter Pro vs Hazel 6",
        domain=base,
        tagline=profile.tagline,
        direct_answer_summary=(
            "Declutter Pro ($0 free core; $29/yr or $49 lifetime) vs Hazel 6 ($42 single license): "
            "Declutter Pro ships ready for macOS Downloads and Desktop with SQLite 1-click undo, Protected Vault, "
            "SHA-256 duplicate detection, and Claude Vision PDF renaming, while Hazel excels at DIY multi-level AppleScript rules."
        ),
        category=profile.category,
        operating_system=profile.operating_system,
        pricing_tiers=profile.pricing_tiers,
        features=profile.features,
        faqs=vs_faqs,
    )
    json_ld = geo_kit.generate_json_ld_scripts(sub_profile)
    table_html = geo_kit.render_comparison_table_html(
        ["Dimension", "Declutter Pro (v2.0)", "Hazel 6 (Noodlesoft)"],
        [
            ["Time to First Tidy", "< 60 seconds (20+ built-in macOS rules + live preview)", "15–60 minutes building custom rules from scratch"],
            ["Deletion Safety", "100% FileManager.trashItem (Put Back) + zero permanent delete", "Trash action per rule (user must avoid rm/shell pitfalls)"],
            ["Transactional Undo", "SQLite run & per-op 1-click Undo (even from macOS Trash)", "No run-level SQLite rollback journal"],
            ["Protected Vault Guard", "Built-in shields for passports, keys, .env, bank/tax files", "Manual condition rules per folder"],
            ["OneDrive / CloudStorage Guard", "Hard-blocked by default so cloud sync stays untouched", "Allowed unless manually excluded"],
            ["Exact Duplicate Detection", "Built-in size + SHA-256 digest deduplication", "Not built-in"],
            ["Superseded Version Chains", "Groups _v1, _v5.4 decks for advisory cleanup", "Not built-in"],
            ["Semantic PDF/Scan Naming", "IMG_4021.pdf -> YYYY-MM-DD_Vendor_DocType_Amount.pdf", "Manual OCR/token regex or AppleScript"],
            ["Deep Subfolder Scripting", "Top-level watched folders + custom destination templates", "Recursive subfolder rules + embedded AppleScript/shell"],
            ["Pricing", "$0 Local Free forever · $29/yr or $49 lifetime Pro", "$42 single license (paid major upgrades)"],
        ],
    )
    body = f"""
    <section class="hero" style="padding-bottom: 28px;">
      <div class="wrap">
        <div class="eyebrow">macOS File Automation Comparison · Updated 2026</div>
        <h1>Declutter Pro vs Hazel 6</h1>
        <p class="lead">
          <strong>Short answer:</strong> Hazel 6 ($42) is a general-purpose folder scripting toolkit for DIY power users. <strong>Declutter Pro</strong> ($0 local core forever; $29/yr or $49 lifetime) is a calm, dry-run-first organizer engineered specifically for Downloads, Desktop, and messy PDFs with SQLite 1-click undo, Protected Vault guards, and SHA-256 deduplication.
        </p>
        <div class="cta-row">
          <a class="btn btn-primary" href="/#pricing">Try Declutter Pro Free</a>
          <a class="btn btn-secondary" href="/#simulator">Test Rules in Browser</a>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="wrap">
        <h2>Side-by-Side Technical Comparison</h2>
        <p class="section-sub">Exact capabilities verified across local filesystem safety, undo architecture, and document renaming.</p>
        <div class="table-card">{table_html}</div>
      </div>
    </section>

    <section class="section">
      <div class="wrap guarantees-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr));">
        <div class="card">
          <h3>Choose Declutter Pro if…</h3>
          <p>You want safe Downloads &amp; Desktop hygiene in 60 seconds, dry-run diff previews before moving files, 1-click SQLite undo from macOS Trash, automatic SHA-256 duplicate cleanup, and semantic <code>YYYY-MM-DD_Vendor_DocType_Amount.pdf</code> renaming for scans.</p>
        </div>
        <div class="card">
          <h3>Choose Hazel 6 if…</h3>
          <p>You enjoy authoring deep nested folder hierarchies, want custom AppleScript/JavaScript triggers on file attributes, and already maintain your own regex extraction rules.</p>
        </div>
      </div>
    </section>
    """
    return _render_shell(
        title="Declutter Pro vs Hazel 6 — Honest macOS File Organizer Comparison",
        description=sub_profile.direct_answer_summary,
        canonical_url=f"{base}/vs-hazel",
        active_nav="vs-hazel",
        json_ld_html=json_ld,
        body_html=body,
    )


def _render_vs_cleanmymac_page(profile: Any, geo_kit: Any) -> str:
    base = profile.domain.rstrip("/")
    vs_faqs = [
        (
            "Is Declutter Pro a system cleaner like CleanMyMac?",
            "No. CleanMyMac cleans system caches, app binaries, and runs malware scans. Declutter Pro strictly organizes user files in Downloads, Desktop, and custom folders with zero permanent deletions.",
        ),
        (
            "Why does Declutter Pro avoid permanent deletes?",
            "User documents and installers are easy to misclassify in bulk. Using FileManager.trashItem plus a SQLite journal guarantees every action can be reversed in one click.",
        ),
    ]
    sub_profile = geo_kit.GeoAppProfile(
        name="Declutter Pro vs CleanMyMac",
        domain=base,
        tagline=profile.tagline,
        direct_answer_summary=(
            "Declutter Pro ($0 free core; $29/yr or $49 lifetime) vs CleanMyMac (~$39.95/yr or ~$119.95 one-time): "
            "CleanMyMac removes macOS system caches, apps, and malware, whereas Declutter Pro organizes Downloads, Desktop, "
            "and messy PDFs with zero permanent deletes, SQLite 1-click undo, Protected Vault, and semantic document renaming."
        ),
        category=profile.category,
        operating_system=profile.operating_system,
        pricing_tiers=profile.pricing_tiers,
        features=profile.features,
        faqs=vs_faqs,
    )
    json_ld = geo_kit.generate_json_ld_scripts(sub_profile)
    table_html = geo_kit.render_comparison_table_html(
        ["Dimension", "Declutter Pro (v2.0)", "CleanMyMac (MacPaw)"],
        [
            ["Primary Purpose", "Downloads/Desktop file organization, dedup & PDF renaming", "System cache cleaning, malware scan & app uninstaller"],
            ["Permanent Deletions", "0% — 100% macOS Trash Put Back", "Permanent deletion for system caches & junk"],
            ["1-Click File Move Undo", "Full SQLite run & per-file undo (restores from Trash)", "Not designed for file-move undo"],
            ["Sensitive Document Vault", "Passports, resumes, .env, keys, tax/bank docs shielded", "No document-level Protected Vault"],
            ["OneDrive / CloudStorage Guard", "Hard-blocked by default", "User must avoid cloud folders manually"],
            ["Semantic PDF/Scan Renaming", "YYYY-MM-DD_Vendor_DocType_Amount.pdf with dry-run", "Not included"],
            ["Background Footprint", "Lightweight macOS launchd + Menu Bar only when configured", "Menu app + background health/protection monitors"],
            ["Pricing", "$0 Local Free forever · $29/yr or $49 lifetime", "~$39.95–$47.40/yr or ~$119.95 one-time"],
        ],
    )
    body = f"""
    <section class="hero" style="padding-bottom: 28px;">
      <div class="wrap">
        <div class="eyebrow">macOS Utility Comparison · Updated 2026</div>
        <h1>Declutter Pro vs CleanMyMac</h1>
        <p class="lead">
          <strong>Short answer:</strong> CleanMyMac is an all-in-one Mac maintenance and uninstaller suite. <strong>Declutter Pro</strong> is a focused, non-destructive workspace organizer for Downloads, Desktop, and messy PDFs ($0 core forever; $29/yr or $49 lifetime) with zero permanent deletes and 1-click SQLite undo.
        </p>
        <div class="cta-row">
          <a class="btn btn-primary" href="/#pricing">Try Declutter Pro Free</a>
          <a class="btn btn-secondary" href="/#simulator">Test Filename Rules</a>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="wrap">
        <h2>Side-by-Side Technical Comparison</h2>
        <p class="section-sub">Where each tool fits in a calm macOS stack — and why many Mac owners don't need a heavy system cleaner for Downloads clutter.</p>
        <div class="table-card">{table_html}</div>
      </div>
    </section>

    <section class="section">
      <div class="wrap guarantees-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr));">
        <div class="card">
          <h3>Choose Declutter Pro if…</h3>
          <p>Your clutter lives in <code>~/Downloads</code>, <code>~/Desktop</code>, and unscanned PDFs like <code>IMG_4021.pdf</code>, and you want zero permanent deletes, Protected Vault safety, exact SHA-256 deduplication, and 1-click undo.</p>
        </div>
        <div class="card">
          <h3>Choose CleanMyMac if…</h3>
          <p>You specifically want Xcode/browser system cache purging, a GUI app uninstaller, and real-time malware scanning across macOS.</p>
        </div>
      </div>
    </section>
    """
    return _render_shell(
        title="Declutter Pro vs CleanMyMac — Honest macOS Utility Comparison",
        description=sub_profile.direct_answer_summary,
        canonical_url=f"{base}/vs-cleanmymac",
        active_nav="vs-cleanmymac",
        json_ld_html=json_ld,
        body_html=body,
    )


def build_site(
    output_dir: Path | None = None,
    *,
    domain: str = DEFAULT_DOMAIN,
) -> dict[str, Any]:
    """Generate the complete static SSR site + GEO/SEO artifacts into `output_dir`."""
    geo_kit = _load_geo_kit()
    out = Path(output_dir or DEFAULT_SITE_OUT)
    out.mkdir(parents=True, exist_ok=True)
    profile = build_declutter_profile(domain=domain)

    files: dict[str, str] = {
        "index.html": _render_home_page(profile, geo_kit),
        "vs-hazel.html": _render_vs_hazel_page(profile, geo_kit),
        "vs-cleanmymac.html": _render_vs_cleanmymac_page(profile, geo_kit),
        "styles.css": _SITE_CSS,
        "simulator.js": _SIMULATOR_JS,
        "robots.txt": geo_kit.generate_robots_txt(profile.domain),
        "sitemap.xml": geo_kit.generate_sitemap_xml(profile.domain, profile.pages),
        "llms.txt": geo_kit.generate_llms_txt(profile),
        "_headers": "\n".join(
            [
                "/*",
                "  X-Content-Type-Options: nosniff",
                "  X-Frame-Options: DENY",
                "  Referrer-Policy: strict-origin-when-cross-origin",
                "",
                "/llms.txt",
                "  Content-Type: text/plain; charset=utf-8",
                "",
                "/robots.txt",
                "  Content-Type: text/plain; charset=utf-8",
                "",
            ]
        ),
    }

    written: list[str] = []
    for name, content in files.items():
        target = out / name
        target.write_text(content, encoding="utf-8")
        written.append(str(target))

    return {
        "ok": True,
        "output_dir": str(out),
        "domain": profile.domain,
        "files": written,
    }


def serve_site(site_dir: Path | None = None, *, host: str = "127.0.0.1", port: int = 8787) -> None:
    root = Path(site_dir or DEFAULT_SITE_OUT)
    if not (root / "index.html").exists():
        build_site(root)

    class PrettySiteHandler(SimpleHTTPRequestHandler):
        def translate_path(self, path: str) -> str:
            clean = path.split("?", 1)[0].split("#", 1)[0]
            if clean in ("/vs-hazel", "/vs-hazel/"):
                return str(root / "vs-hazel.html")
            if clean in ("/vs-cleanmymac", "/vs-cleanmymac/"):
                return str(root / "vs-cleanmymac.html")
            return super().translate_path(path)

    handler = partial(PrettySiteHandler, directory=str(root))
    srv = ThreadingHTTPServer((host, port), handler)
    print(f"Serving Declutter Pro static site at http://{host}:{srv.server_address[1]}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
