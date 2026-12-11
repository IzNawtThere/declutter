# Declutter

**Open-source macOS file organizer, safe cleanup engine, and semantic document renamer with 1-click SQLite undo (MIT License).**

Calm, non-destructive cleanup for `~/Downloads`, `~/Desktop`, and any custom folders you add. Zero permanent deletes, zero subscriptions, 100% local-first.

## Five Non-Negotiable Safety Guarantees

1. **Zero Permanent Deletes:** Every cleanup action moves items to **macOS Trash** via native `FileManager.trashItem(at:resultingItemURL:)` (preserving Finder's *Put Back*) and records the exact resulting Trash path in SQLite.
2. **1-Click Transactional Undo:** Any run or individual file operation can be reversed (`declutter undo` or via the **History & Undo** tab), including pulling files straight back out of macOS Trash.
3. **Protected Vault Guard:** Passports, immigration docs, resumes, recovery codes, private keys, `.env` files, receipts, bank statements, and legal agreements are shielded from auto-trashing, never hashed, and never sent to external APIs.
4. **OneDrive & CloudStorage Guard:** Permanently refuses to watch or write into OneDrive, `~/Library/CloudStorage`, system folders, or `~` root directly.
5. **Collision-Safe Moves & Active-File Protection:** Never overwrites an existing file (appends `(2)` if content differs), verifies duplicates by exact SHA-256 digest, ignores `.crdownload`/`.part`/`~$*` temp downloads, respects Finder `Keep`/`Pinned` tags, and gives fresh Desktop files a 24h grace period.

## Optional Smart Rename & Auto-File (BYO Claude API Key)

Turn messy scans like `IMG_4021.pdf` or `Scan001.pdf` into clean semantic filenames (`2026-12-09_Vendor_Invoice_USD49.00.pdf`) using your own Anthropic API key, always shown in an editable dry-run preview first and backed by 1-click SQLite undo. Protected Vault files are hard-blocked from ever leaving your Mac.

## Quick Start

```bash
git clone https://github.com/IzNawtThere/declutter.git
cd declutter
python3 -m declutter scan
```

### Common CLI Commands

```bash
# 100% read-only clutter & classification report
python3 -m declutter scan

# Detailed dry-run preview of every planned action
python3 -m declutter preview
python3 -m declutter preview --action trash
python3 -m declutter preview --folder desktop

# Explain exactly why a specific file gets classified the way it does
python3 -m declutter explain ~/Downloads/SamplePassport.pdf

# Simulate applying safe rules (no files touched)
python3 -m declutter apply --safe-only --dry-run

# Apply safe auto-tidy rules (asks for confirmation unless -y)
python3 -m declutter apply --safe-only

# Reverse the entire last run (even items sent to Trash!)
python3 -m declutter undo

# Launch the local web dashboard
python3 -m declutter ui

# Build the static docs/comparison site (includes /vs-hazel and /vs-cleanmymac)
python3 -m declutter site-build
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT License — see [LICENSE](LICENSE).
