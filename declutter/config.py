"""Configuration, safety blocklists, and default ruleset for Declutter."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable

from .models import AppConfig, AutomationSettings, LicenseSettings, Rule, SmartRenameSettings, WatchedFolder

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "Declutter"
LOGS_DIR = Path.home() / "Library" / "Logs" / "Declutter"
DEFAULT_CONFIG_PATH = APP_SUPPORT_DIR / "config.json"
DEFAULT_JOURNAL_PATH = APP_SUPPORT_DIR / "journal.sqlite3"
DEFAULT_LICENSE_PATH = APP_SUPPORT_DIR / "license.json"

# Safety guard: NEVER watch, scan, or touch OneDrive / CloudStorage / System / Home root directly.
FORBIDDEN_PATH_SUBSTRINGS = (
    "/library/cloudstorage",
    "onedrive",
    "/.trash",
)

FORBIDDEN_SYSTEM_PREFIXES = (
    Path("/System"),
    Path("/usr"),
    Path("/bin"),
    Path("/sbin"),
    Path("/etc"),
    Path("/private/etc"),
    Path("/Library"),
    Path("/Applications"),
)

DEFAULT_IGNORE_GLOBS = [
    ".DS_Store",
    ".localized",
    ".*",
    "~$*",
    "*.crdownload",
    "*.download",
    "*.part",
    "*.partial",
    "*.tmp",
    "*.opdownload",
    "*.filepart",
    "*.app",
    "*.photoslibrary",
]

# Files matching these regexes are NEVER auto-trashed, NEVER auto-deleted by age or dedup,
# and NEVER hashed/opened by Declutter.
DEFAULT_PROTECTED_PATTERNS = [
    r"(?i)passport",
    r"(?i)(^|[^a-z])immigration([^a-z]|$)",
    r"(?i)(^|[^a-z])visa([^a-z]|$)",
    r"(?i)(^|[^a-z])nric([^a-z]|$)",
    r"(?i)(^|[^a-z])resume([^a-z]|$).*\.(pdf|docx?|pages|rtf)$",
    r"(?i)curriculum[_\s-]?vitae",
    r"(?i)recovery[_\s-]?codes?",
    r"(?i)backup[_\s-]?codes?",
    r"(?i)(^|[^a-z])(2fa|mfa|totp)([^a-z]|$)",
    r"(?i)seed[_\s-]?phrase",
    r"(?i)private[_\s-]?key",
    r"(?i)\.(pem|p12|pfx|key|kdbx)$",
    r"(?i)(^|[._-])\.env($|[._-])",
    r"(?i)local\.settings\.json$",
    r"(?i)(^|[^a-z])(payslip|tax[_\s-]?return|iras|cpf)([^a-z]|$)",
    r"(?i)(^|[^a-z])(bank[_\s-]?statement|ocbc|dbs|uob)([^a-z]|$)",
]


def is_forbidden_path(path: str | Path) -> tuple[bool, str]:
    """Check whether a path is unsafe/forbidden (OneDrive, CloudStorage, system dirs, home root)."""
    raw = str(path)
    expanded = Path(raw).expanduser()
    try:
        resolved = expanded.resolve()
    except OSError:
        resolved = expanded

    home = Path.home().resolve()
    if resolved == home or resolved == Path("/"):
        return True, f"Refusing to target root or home directory directly: {resolved}"

    for candidate in (raw, str(expanded), str(resolved)):
        lowered = candidate.lower()
        for bad in FORBIDDEN_PATH_SUBSTRINGS:
            if bad in lowered:
                return True, f"Protected boundary: '{candidate}' matches restricted location '{bad}'"

    for sys_prefix in FORBIDDEN_SYSTEM_PREFIXES:
        if resolved == sys_prefix or resolved.is_relative_to(sys_prefix):
            return True, f"Protected system path: '{resolved}' is inside '{sys_prefix}'"

    return False, ""


def default_folders() -> list[WatchedFolder]:
    return [
        WatchedFolder(
            id="downloads",
            name="Downloads",
            path=str(Path.home() / "Downloads"),
            enabled=True,
            destination_root=str(Path.home() / "Downloads" / "_Sorted"),
            include_subfolders=False,
            skip_dirs=["_Sorted"],
        ),
        WatchedFolder(
            id="desktop",
            name="Desktop",
            path=str(Path.home() / "Desktop"),
            enabled=True,
            destination_root=str(Path.home() / "Desktop" / "_Sorted"),
            include_subfolders=False,
            skip_dirs=["_Sorted"],
        ),
    ]


def default_rules() -> list[Rule]:
    """Smart, priority-ordered rules tailored for macOS & real-world work/personal files."""
    return [
        Rule(
            id="protected_personal_vault",
            name="Personal, Identity & Security Vault",
            description=(
                "Passports, immigration documents, resumes, recovery codes, keys, and banking statements. "
                "Protected from auto-deletion; safely grouped in Personal & Vault."
            ),
            priority=10,
            action="move",
            category="Personal & Vault",
            destination="Personal & Vault",
            name_patterns=[
                r"(?i)passport",
                r"(?i)(^|[^a-z])immigration([^a-z]|$)",
                r"(?i)(^|[^a-z])visa([^a-z]|$)",
                r"(?i)(^|[^a-z])resume([^a-z]|$).*\.(pdf|docx?|pages|rtf)$",
                r"(?i)curriculum[_\s-]?vitae",
                r"(?i)recovery[_\s-]?codes?",
                r"(?i)backup[_\s-]?codes?",
                r"(?i)\.(pem|p12|pfx|kdbx)$",
                r"(?i)(^|[^a-z])(payslip|iras|tax[_\s-]?return)([^a-z]|$)",
            ],
            target_kind="file",
            min_age_days=0,
            protected=True,
            auto_apply=False,  # User reviews before moving sensitive files
            finder_tag="Purple",
        ),
        Rule(
            id="junk_os_artifacts",
            name="OS & Migration Junk",
            description="Windows leftovers (desktop.ini, Thumbs.db, ~BROMIUM) and dummy test files.",
            priority=15,
            action="trash",
            category="Junk & Leftovers",
            name_patterns=[
                r"(?i)^desktop\.ini$",
                r"(?i)^thumbs\.db$",
                r"(?i)^~bromium$",
                r"(?i)^dummy[-_\s].*\.pdf$",
            ],
            target_kind="any",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="windows_installers_on_mac",
            name="Windows Installers (.exe / .msi)",
            description="Windows setup binaries that cannot run natively on macOS.",
            priority=20,
            action="trash",
            category="Installers",
            extensions=[".exe", ".msi", ".msix", ".bat"],
            target_kind="file",
            min_age_days=1,
            auto_apply=True,
        ),
        Rule(
            id="macos_installers",
            name="macOS Installers (.dmg / .pkg / Setup Folders)",
            description="Disk images, package installers, and unpacked installer folders older than 3 days.",
            priority=25,
            action="trash",
            category="Installers",
            extensions=[".dmg", ".pkg", ".mpkg"],
            name_patterns=[
                r"(?i)^(sophosinstall(\s+\d+)?|agentsetup)$",
            ],
            match_mode="any",
            target_kind="any",
            min_age_days=3,
            auto_apply=True,
        ),
        Rule(
            id="desktop_screenshots",
            name="Desktop Screenshots",
            description=(
                "Moves macOS screenshots off Desktop into ~/Pictures/Screenshots/{YYYY-MM} after 1 day; "
                "trashes screenshots older than 30 days."
            ),
            priority=30,
            action="move",
            category="Screenshots",
            destination="~/Pictures/Screenshots/{YYYY-MM}",
            folders=["desktop"],
            extensions=[".png", ".jpg", ".jpeg", ".heic"],
            name_patterns=[r"(?i)^screenshot\s+\d{4}-\d{2}-\d{2}"],
            require_screen_capture_xattr=False,
            min_age_days=1,
            trash_after_days=30,
            auto_apply=True,
            finder_tag="Gray",
        ),
        Rule(
            id="desktop_screen_recordings",
            name="Desktop Screen Recordings",
            description="Moves macOS screen recordings off Desktop into ~/Movies/Screen Recordings/{YYYY-MM} after 1 day.",
            priority=32,
            action="move",
            category="Screen Recordings",
            destination="~/Movies/Screen Recordings/{YYYY-MM}",
            folders=["desktop"],
            extensions=[".mov", ".mp4"],
            name_patterns=[r"(?i)^screen\s+recording\s+\d{4}-\d{2}-\d{2}"],
            min_age_days=1,
            auto_apply=True,
            finder_tag="Gray",
        ),
        Rule(
            id="ephemeral_captures",
            name="Transient Screenshots & Pasted Images",
            description=(
                "Generic browser/chat pasted images (image (1).png), web captures, and Downloads screenshots. "
                "Sorted into Images/Captures/{YYYY-MM}, or trashed once older than 30 days."
            ),
            priority=35,
            action="move",
            category="Captures & Pastes",
            destination="Images/Captures/{YYYY-MM}",
            folders=["downloads"],
            extensions=[".png", ".jpg", ".jpeg", ".jfif", ".webp"],
            name_patterns=[
                r"(?i)^screenshot[\s_-]\d{4}-\d{2}-\d{2}",
                r"(?i)^image(\s*\(\d+\)|\d{3})?\.(png|jpe?g|jfif)$",
                r"(?i)\.azurestaticapps\.net",
            ],
            min_age_days=0,
            trash_after_days=30,
            auto_apply=True,
        ),
        Rule(
            id="finance_and_receipts",
            name="Finance, Receipts & Statements",
            description="Receipts, SOA, bank summaries, expense sheets, and cashbook files (never auto-trashed).",
            priority=40,
            action="move",
            category="Finance & Receipts",
            destination="Finance & Receipts",
            name_patterns=[
                r"(?i)^receipt[\s_-]*\d*",
                r"(?i)^soa[\s_-]+\d+",
                r"(?i)invoice\s*list",
                r"(?i)(^|[^a-z])ocbc([^a-z]|$)",
                r"(?i)cc[_\s-]?expenses",
                r"(?i)^cashbook",
                r"(?i)month-end\s+files",
            ],
            exclude_patterns=[r"(?i)(contract|desk_close|reference-v)"],
            target_kind="file",
            min_age_days=0,
            protected=True,
            auto_apply=True,
            finder_tag="Green",
        ),
        Rule(
            id="legal_and_agreements",
            name="Legal & Agreements",
            description="NDAs, distribution agreements, legal reviews, and redlined contracts (never auto-trashed).",
            priority=45,
            action="move",
            category="Legal & Agreements",
            destination="Legal & Agreements",
            name_patterns=[
                r"(?i)distribution[\s_+-]*agreement",
                r"(?i)legal[\s_-]?ai",
                r"(?i)four\s+agreements",
                r"(?i)past[_\s-]?ndas",
                r"(?i)redacted\s+copies",
            ],
            target_kind="file",
            min_age_days=0,
            protected=True,
            auto_apply=True,
            finder_tag="Blue",
        ),
        Rule(
            id="work_contracts_and_runbooks",
            name="Engineering Contracts, Runbooks & Handoffs",
            description="Project contracts, GO gates, R-* run logs, DESIGN docs, and context transfers.",
            priority=50,
            action="move",
            category="Work / Contracts & Runbooks",
            destination="Work/Contracts & Runbooks",
            extensions=[".md", ".txt"],
            name_patterns=[
                r"(?i)(^|[_-])contract([_.-]|$)",
                r"(?i)^go[_-]",
                r"(?i)^r-[a-z0-9]+-",
                r"(?i)^r\d+_",
                r"(?i)[_-](a[1-9]|r[1-9]|z|go|opener|desk_close)(\.[a-z0-9]+)?\.(md|txt)$",
                r"(?i)^design(\s*\(\d+\)|[_\s-].*)?\.md$",
                r"(?i)^(context_transfer|desk_scan|mig0_inventory|ruling-|cc_ncr|cc_oem|inv2_golive)",
                r"(?i)engine_design|daily_sales_flow",
            ],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
            finder_tag="Orange",
        ),
        Rule(
            id="work_presentations",
            name="Presentations & Interactive Decks",
            description="PowerPoint decks, Keynote files, and HTML stakeholder presentations/walkthroughs.",
            priority=55,
            action="move",
            category="Work / Presentations",
            destination="Work/Presentations",
            extensions=[".pptx", ".ppt", ".key"],
            name_patterns=[
                r"(?i)(presentation|walkthrough|showcase|direction[s]?_[abc]|blueprint|brief|console|flash|design-review).*\.html$",
            ],
            match_mode="any",
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="work_spreadsheets_sap",
            name="Spreadsheets & SAP Data Exports",
            description="Excel workbooks, CSVs, and SAP DTW text exports (Documents / Document_Lines / ORDR / RDR1).",
            priority=60,
            action="move",
            category="Work / Spreadsheets & Data",
            destination="Work/Spreadsheets & Data",
            extensions=[".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".numbers"],
            name_patterns=[
                r"(?i)^\d+\s*-\s*document(_?lines|_?speciallines|s)",
                r"(?i)^(ordr|rdr1|document_speciallines)\s*-",
                r"(?i)\(sap\s+query\)",
            ],
            match_mode="any",
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="outlook_emails",
            name="Saved Emails (Outlook PDFs)",
            description="Printed Outlook email threads saved as PDFs.",
            priority=65,
            action="move",
            category="Documents / Emails",
            destination="Documents/Emails",
            extensions=[".pdf"],
            name_patterns=[r"(?i)-\s*outlook\.pdf$", r"(?i)^mail\s*-.*\.pdf$"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="documents_general",
            name="Documents, Guides & Briefs",
            description="PDFs, Word documents, Markdown notes, text files, and saved web pages.",
            priority=70,
            action="move",
            category="Documents",
            destination="Documents",
            extensions=[".pdf", ".docx", ".doc", ".rtf", ".pages", ".md", ".txt", ".html", ".htm", ".epub"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="code_and_scripts",
            name="Code & Scripts",
            description="Python, JavaScript, TypeScript, shell, SQL, and structured data scripts.",
            priority=75,
            action="move",
            category="Code & Scripts",
            destination="Code & Scripts",
            extensions=[".py", ".js", ".ts", ".tsx", ".sh", ".zsh", ".ps1", ".sql", ".json", ".yaml", ".yml", ".toml", ".xml"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="archives_and_zips",
            name="Archives & Handoff Packages",
            description="ZIP, TAR, 7Z, and RAR packages (remaining unextracted archives).",
            priority=80,
            action="move",
            category="Archives",
            destination="Archives/{YYYY-MM}",
            extensions=[".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="media_images",
            name="Images & Graphics",
            description="Photos, logos, WhatsApp images, GIFs, and design assets.",
            priority=85,
            action="move",
            category="Media / Images",
            destination="Media/Images",
            extensions=[".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".heic", ".bmp", ".tiff", ".ico", ".jfif"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="media_videos",
            name="Videos",
            description="MP4, MOV, MKV, and other video files.",
            priority=88,
            action="move",
            category="Media / Videos",
            destination="Media/Videos",
            extensions=[".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="media_audio",
            name="Audio",
            description="Audio recordings and music files.",
            priority=89,
            action="move",
            category="Media / Audio",
            destination="Media/Audio",
            extensions=[".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg"],
            target_kind="file",
            min_age_days=0,
            auto_apply=True,
        ),
        Rule(
            id="extensionless_review",
            name="Extensionless / Unknown Downloads",
            description="Files with no extension (e.g., raw API dumps saved from browser) flagged for review.",
            priority=95,
            action="review",
            category="Needs Review",
            destination="Misc & Review",
            name_patterns=[r"^[^.]+$"],
            target_kind="file",
            min_age_days=0,
            auto_apply=False,
        ),
    ]


def default_config() -> AppConfig:
    return AppConfig(
        version=2,
        folders=default_folders(),
        rules=default_rules(),
        automation=AutomationSettings(
            mode="manual",
            schedule_interval_minutes=60,
            watch_enabled=False,
            cooldown_seconds=120,
            notify_on_run=True,
            apply_finder_tags=False,
            ai_assist_enabled=False,
        ),
        smart_rename=SmartRenameSettings(),
        license=LicenseSettings(),
        protected_patterns=list(DEFAULT_PROTECTED_PATTERNS),
        ignore_globs=list(DEFAULT_IGNORE_GLOBS),
        pin_tags=["Keep", "Pinned", "Do Not Delete"],
        dedup_enabled=True,
        extracted_archive_cleanup_enabled=True,
        extracted_archive_min_age_days=1.0,
        large_archive_review_mb=100.0,
        version_chain_detection=True,
    )


def ensure_dirs() -> None:
    APP_SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)


def load_config(config_path: Path | None = None) -> AppConfig:
    path = config_path or DEFAULT_CONFIG_PATH
    if not path.exists():
        cfg = default_config()
        if config_path is None:
            ensure_dirs()
            save_config(cfg, path)
        return cfg

    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    return AppConfig.from_dict(raw)


def save_config(cfg: AppConfig, config_path: Path | None = None) -> Path:
    path = config_path or DEFAULT_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(cfg.to_dict(), f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    return path


def validate_folders(folders: Iterable[WatchedFolder]) -> list[str]:
    errors: list[str] = []
    for folder in folders:
        forbidden, reason = is_forbidden_path(folder.path)
        if forbidden:
            errors.append(f"Folder '{folder.name}': {reason}")
        if folder.destination_root:
            f_dest, d_reason = is_forbidden_path(folder.destination_root)
            if f_dest:
                errors.append(f"Destination for '{folder.name}': {d_reason}")
    return errors
