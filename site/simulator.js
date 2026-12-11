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

    if (/passport|immigration|visa|resume|recovery.?code|2fa|seed.?phrase|\.pem$|\.key$|\.env|bank.?statement|payslip|tax.?return/.test(lower)) {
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

    if (/\.(dmg|pkg|exe|msi)$/.test(lower)) {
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

    if (/^(img|scan|document|untitled|image|screenshot|cleanshot)/i.test(base) && /\.(pdf|png|jpe?g|webp|heic)$/i.test(base)) {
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

    if (/\.(pdf|docx?|md|txt)$/.test(lower)) {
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
