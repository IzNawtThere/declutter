"""Core data models for Declutter."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

ActionType = Literal["move", "trash", "keep", "review"]


@dataclass
class WatchedFolder:
    id: str
    name: str
    path: str
    enabled: bool = True
    destination_root: str = ""  # Empty means "<folder>/_Sorted"
    include_subfolders: bool = False  # Only top-level items by default (safe!)
    skip_dirs: list[str] = field(default_factory=lambda: ["_Sorted"])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WatchedFolder":
        return cls(
            id=str(data["id"]),
            name=str(data.get("name", data["id"])),
            path=str(data["path"]),
            enabled=bool(data.get("enabled", True)),
            destination_root=str(data.get("destination_root", "")),
            include_subfolders=bool(data.get("include_subfolders", False)),
            skip_dirs=list(data.get("skip_dirs", ["_Sorted"])),
        )


@dataclass
class Rule:
    id: str
    name: str
    description: str
    enabled: bool = True
    priority: int = 100
    action: ActionType = "move"
    category: str = "Uncategorized"
    destination: str = ""  # Relative to destination_root, or absolute/~ path; supports {YYYY}, {MM}, {YYYY-MM}
    folders: list[str] = field(default_factory=list)  # Empty = all watched folders
    extensions: list[str] = field(default_factory=list)  # Lowercase with dot, e.g. ".dmg"
    name_patterns: list[str] = field(default_factory=list)  # Case-insensitive regexes
    glob_patterns: list[str] = field(default_factory=list)  # Case-insensitive fnmatch globs
    exclude_patterns: list[str] = field(default_factory=list)  # Regexes that disqualify match
    match_mode: Literal["all", "any"] = "all"  # "all": AND across non-empty ext/name/glob; "any": OR
    target_kind: Literal["file", "dir", "any"] = "file"
    min_age_days: float = 0.0
    max_age_days: float | None = None
    min_size_mb: float | None = None
    require_screen_capture_xattr: bool = False
    trash_after_days: float | None = None  # If set and age >= trash_after_days, upgrades action to trash
    protected: bool = False  # Never auto-trashed; shield badge in UI
    auto_apply: bool = True  # Eligible for unattended/safe-only automation
    finder_tag: str = ""  # Optional macOS Finder tag to apply
    builtin: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Rule":
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description", "")),
            enabled=bool(data.get("enabled", True)),
            priority=int(data.get("priority", 100)),
            action=data.get("action", "move"),
            category=str(data.get("category", "Uncategorized")),
            destination=str(data.get("destination", "")),
            folders=list(data.get("folders", [])),
            extensions=[e.lower() for e in data.get("extensions", [])],
            name_patterns=list(data.get("name_patterns", [])),
            glob_patterns=list(data.get("glob_patterns", [])),
            exclude_patterns=list(data.get("exclude_patterns", [])),
            match_mode=data.get("match_mode", "all"),
            target_kind=data.get("target_kind", "file"),
            min_age_days=float(data.get("min_age_days", 0.0)),
            max_age_days=float(data["max_age_days"]) if data.get("max_age_days") is not None else None,
            min_size_mb=float(data["min_size_mb"]) if data.get("min_size_mb") is not None else None,
            require_screen_capture_xattr=bool(data.get("require_screen_capture_xattr", False)),
            trash_after_days=(
                float(data["trash_after_days"]) if data.get("trash_after_days") is not None else None
            ),
            protected=bool(data.get("protected", False)),
            auto_apply=bool(data.get("auto_apply", True)),
            finder_tag=str(data.get("finder_tag", "")),
            builtin=bool(data.get("builtin", False)),
        )


@dataclass
class AutomationSettings:
    mode: Literal["manual", "dry_run", "safe_auto"] = "manual"
    schedule_interval_minutes: int = 60
    watch_enabled: bool = False
    cooldown_seconds: int = 120
    notify_on_run: bool = True
    apply_finder_tags: bool = False
    ai_assist_enabled: bool = False
    ai_command: str = "claude"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AutomationSettings":
        return cls(
            mode=data.get("mode", "manual"),
            schedule_interval_minutes=int(data.get("schedule_interval_minutes", 60)),
            watch_enabled=bool(data.get("watch_enabled", False)),
            cooldown_seconds=int(data.get("cooldown_seconds", 120)),
            notify_on_run=bool(data.get("notify_on_run", True)),
            apply_finder_tags=bool(data.get("apply_finder_tags", False)),
            ai_assist_enabled=bool(data.get("ai_assist_enabled", False)),
            ai_command=str(data.get("ai_command", "claude")),
        )


def default_smart_rename_destinations() -> dict[str, str]:
    return {
        "Invoice": "Finance & Receipts/{YYYY}",
        "Receipt": "Finance & Receipts/{YYYY}",
        "Statement": "Finance & Receipts/{YYYY}",
        "Expense": "Finance & Receipts/{YYYY}",
        "Contract": "Legal & Agreements",
        "Agreement": "Legal & Agreements",
        "NDA": "Legal & Agreements",
        "TaxNote": "Personal & Vault",
        "Tax": "Personal & Vault",
        "Payslip": "Personal & Vault",
        "Warranty": "Documents/Reference",
        "Certificate": "Documents/Reference",
        "Manual": "Documents/Reference",
        "BoardingPass": "Documents/Travel",
        "Itinerary": "Documents/Travel",
        "Ticket": "Documents/Travel",
        "Screenshot": "Images/Captures/{YYYY-MM}",
        "Report": "Documents/Reports",
        "Letter": "Documents",
        "Document": "Documents",
    }


@dataclass
class SmartRenameSettings:
    enabled: bool = True
    auto_file: bool = True
    provider: Literal["auto", "anthropic", "pro_relay", "local"] = "auto"
    model: str = "claude-sonnet-4-20250514"
    api_key_env: str = "ANTHROPIC_API_KEY"
    use_keychain: bool = True
    pro_relay_url: str = ""
    naming_template: str = "{date}_{vendor}_{doc_type}_{amount}"
    max_file_mb: float = 18.0
    category_destinations: dict[str, str] = field(default_factory=default_smart_rename_destinations)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SmartRenameSettings":
        defaults = default_smart_rename_destinations()
        raw_dests = data.get("category_destinations")
        if isinstance(raw_dests, dict):
            merged = {**defaults, **{str(k): str(v) for k, v in raw_dests.items()}}
        else:
            merged = defaults
        provider = str(data.get("provider", "auto"))
        if provider not in ("auto", "anthropic", "pro_relay", "local"):
            provider = "auto"
        return cls(
            enabled=bool(data.get("enabled", True)),
            auto_file=bool(data.get("auto_file", True)),
            provider=provider,  # type: ignore[arg-type]
            model=str(data.get("model", "claude-sonnet-4-20250514")),
            api_key_env=str(data.get("api_key_env", "ANTHROPIC_API_KEY")),
            use_keychain=bool(data.get("use_keychain", True)),
            pro_relay_url=str(data.get("pro_relay_url", "")),
            naming_template=str(data.get("naming_template", "{date}_{vendor}_{doc_type}_{amount}")),
            max_file_mb=float(data.get("max_file_mb", 18.0)),
            category_destinations=merged,
        )


@dataclass
class LicenseSettings:
    api_base_url: str = "https://api.declutterpro.app/v1/licenses"
    paddle_checkout_annual_url: str = "https://declutterpro.app/#pricing"
    paddle_checkout_lifetime_url: str = "https://declutterpro.app/#pricing"
    paddle_portal_url: str = "https://customer-portal.paddle.com"
    free_smart_rename_limit: int = 10
    offline_grace_days: int = 30

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LicenseSettings":
        return cls(
            api_base_url=str(data.get("api_base_url", "https://api.declutterpro.app/v1/licenses")),
            paddle_checkout_annual_url=str(
                data.get("paddle_checkout_annual_url", "https://declutterpro.app/#pricing")
            ),
            paddle_checkout_lifetime_url=str(
                data.get("paddle_checkout_lifetime_url", "https://declutterpro.app/#pricing")
            ),
            paddle_portal_url=str(data.get("paddle_portal_url", "https://customer-portal.paddle.com")),
            free_smart_rename_limit=max(1, int(data.get("free_smart_rename_limit", 10))),
            offline_grace_days=max(1, int(data.get("offline_grace_days", 30))),
        )


@dataclass
class AppConfig:
    version: int = 2
    folders: list[WatchedFolder] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    automation: AutomationSettings = field(default_factory=AutomationSettings)
    smart_rename: SmartRenameSettings = field(default_factory=SmartRenameSettings)
    license: LicenseSettings = field(default_factory=LicenseSettings)
    protected_patterns: list[str] = field(default_factory=list)
    ignore_globs: list[str] = field(default_factory=list)
    pin_tags: list[str] = field(default_factory=lambda: ["Keep", "Pinned", "Do Not Delete"])
    dedup_enabled: bool = True
    extracted_archive_cleanup_enabled: bool = True
    extracted_archive_min_age_days: float = 1.0
    large_archive_review_mb: float = 100.0
    version_chain_detection: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "folders": [f.to_dict() for f in self.folders],
            "rules": [r.to_dict() for r in self.rules],
            "automation": self.automation.to_dict(),
            "smart_rename": self.smart_rename.to_dict(),
            "license": self.license.to_dict(),
            "protected_patterns": list(self.protected_patterns),
            "ignore_globs": list(self.ignore_globs),
            "pin_tags": list(self.pin_tags),
            "dedup_enabled": self.dedup_enabled,
            "extracted_archive_cleanup_enabled": self.extracted_archive_cleanup_enabled,
            "extracted_archive_min_age_days": self.extracted_archive_min_age_days,
            "large_archive_review_mb": self.large_archive_review_mb,
            "version_chain_detection": self.version_chain_detection,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        return cls(
            version=int(data.get("version", 2)),
            folders=[WatchedFolder.from_dict(f) for f in data.get("folders", [])],
            rules=[Rule.from_dict(r) for r in data.get("rules", [])],
            automation=AutomationSettings.from_dict(data.get("automation", {})),
            smart_rename=SmartRenameSettings.from_dict(data.get("smart_rename", {})),
            license=LicenseSettings.from_dict(data.get("license", {})),
            protected_patterns=list(data.get("protected_patterns", [])),
            ignore_globs=list(data.get("ignore_globs", [])),
            pin_tags=list(data.get("pin_tags", ["Keep", "Pinned", "Do Not Delete"])),
            dedup_enabled=bool(data.get("dedup_enabled", True)),
            extracted_archive_cleanup_enabled=bool(data.get("extracted_archive_cleanup_enabled", True)),
            extracted_archive_min_age_days=float(data.get("extracted_archive_min_age_days", 1.0)),
            large_archive_review_mb=float(data.get("large_archive_review_mb", 100.0)),
            version_chain_detection=bool(data.get("version_chain_detection", True)),
        )


@dataclass
class PlannedAction:
    id: str
    folder_id: str
    folder_name: str
    source_path: str
    name: str
    is_dir: bool
    extension: str
    size_bytes: int
    age_days: float
    mtime: float
    action: ActionType
    category: str
    rule_id: str
    rule_name: str
    reason: str
    destination_path: str | None = None
    protected: bool = False
    auto_apply: bool = False
    duplicate_of: str | None = None
    sha256: str | None = None
    finder_tag: str = ""
    signals: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VersionChain:
    family: str
    folder_id: str
    latest_path: str
    latest_name: str
    older_items: list[dict[str, Any]] = field(default_factory=list)
    reclaimable_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DuplicateGroup:
    sha256: str
    folder_id: str
    size_bytes: int
    keep_path: str
    keep_name: str
    duplicate_paths: list[str] = field(default_factory=list)
    wasted_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScanReport:
    scanned_at: float
    duration_ms: int
    folders_scanned: list[dict[str, Any]]
    items: list[PlannedAction]
    duplicate_groups: list[DuplicateGroup]
    version_chains: list[VersionChain]
    warnings: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned_at": self.scanned_at,
            "duration_ms": self.duration_ms,
            "folders_scanned": self.folders_scanned,
            "items": [i.to_dict() for i in self.items],
            "duplicate_groups": [d.to_dict() for d in self.duplicate_groups],
            "version_chains": [v.to_dict() for v in self.version_chains],
            "warnings": self.warnings,
            "summary": self.summary,
        }
