"""Core scanning, multi-signal classification, dedup, version-chain, execution, and undo engine."""
from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import os
import re
import shutil
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from .config import is_forbidden_path
from .journal import Journal, JournalOperation
from .macos import (
    add_finder_tag,
    is_file_in_use,
    move_to_trash,
    read_macos_metadata,
    unique_path,
)
from .models import (
    AppConfig,
    DuplicateGroup,
    PlannedAction,
    Rule,
    ScanReport,
    VersionChain,
    WatchedFolder,
)

# Suffixes browsers/macOS append to duplicate downloads
_DUP_SUFFIX_RE = re.compile(
    r"(\s*\(\d+\)|\s+copy(\s+\d+)?|\s*-\s*copy(\s+\d+)?|\s*-\s*test\s*\d*)$",
    re.IGNORECASE,
)

# Version patterns for Version Chain detection (e.g. _v5.4, v1.1.1, _2.1)
_VERSION_RE = re.compile(
    r"^(?P<base>.+?)[_\s-]+v(?P<ver>\d+(?:\.\d+)*)(?P<extra>[_\s-][a-z]+|\s*\(\d+\))?$",
    re.IGNORECASE,
)

ARCHIVE_EXTENSIONS = {".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".7z", ".rar"}


def format_size(num_bytes: int) -> str:
    n = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def _dir_size(path: Path, max_files: int = 5000) -> int:
    total = 0
    seen = 0
    for root, _, files in os.walk(path):
        for fn in files:
            seen += 1
            if seen > max_files:
                return total
            try:
                total += (Path(root) / fn).lstat().st_size
            except OSError:
                pass
    return total


def _is_git_repo(path: Path) -> bool:
    return path.is_dir() and (path / ".git").exists()


def _dir_is_non_empty(path: Path) -> bool:
    try:
        for child in path.iterdir():
            if child.name not in (".DS_Store", ".localized", "__MACOSX"):
                return True
    except OSError:
        return False
    return False


def _sha256_file(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _matches_any_regex(patterns: list[str], text: str) -> str | None:
    for pat in patterns:
        try:
            if re.search(pat, text):
                return pat
        except re.error:
            continue
    return None


def _matches_any_glob(globs: list[str], text: str) -> bool:
    lower = text.lower()
    for g in globs:
        if fnmatch.fnmatch(lower, g.lower()):
            return True
    return False


def _expand_destination(template: str, folder: WatchedFolder, mtime: float) -> Path:
    t = dt.datetime.fromtimestamp(mtime)
    rendered = (
        template.replace("{YYYY-MM}", t.strftime("%Y-%m"))
        .replace("{YYYY}", t.strftime("%Y"))
        .replace("{MM}", t.strftime("%m"))
        .replace("{DD}", t.strftime("%d"))
    )
    if rendered.startswith("~") or rendered.startswith("/"):
        return Path(rendered).expanduser()
    root = Path(folder.destination_root).expanduser() if folder.destination_root else (
        Path(folder.path).expanduser() / "_Sorted"
    )
    return root / rendered


def _canonical_dup_rank(path: Path, mtime: float) -> tuple[int, int, float, str]:
    """Lower tuple = more canonical (the file we KEEP in an exact duplicate group)."""
    stem = path.stem
    has_dup_suffix = 1 if _DUP_SUFFIX_RE.search(stem) else 0
    return (has_dup_suffix, len(path.name), mtime, path.name.lower())


def _parse_version_tuple(ver_str: str) -> tuple[int, ...]:
    parts: list[int] = []
    for p in ver_str.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


class DeclutterEngine:
    def __init__(
        self,
        config: AppConfig,
        journal: Journal | None = None,
        *,
        trash_dir_override: Path | None = None,
        now_fn: Callable[[], float] | None = None,
    ):
        self.config = config
        self.journal = journal
        self.trash_dir_override = trash_dir_override
        self._now = now_fn or time.time

    def is_protected_name(self, name: str) -> tuple[bool, str | None]:
        matched = _matches_any_regex(self.config.protected_patterns, name)
        return (matched is not None), matched

    def is_ignored_entry(self, path: Path, folder: WatchedFolder) -> bool:
        name = path.name
        if name in (".DS_Store", ".localized"):
            return True
        if path.is_dir() and name in folder.skip_dirs:
            return True
        # Never scan destination root itself if it resides inside the watched folder
        if folder.destination_root:
            try:
                if path.resolve() == Path(folder.destination_root).expanduser().resolve():
                    return True
            except OSError:
                pass
        # Ignore dot-files and in-progress download/Office lock globs
        # Exception: desktop.ini and ~BROMIUM are NOT hidden dot-files, they're handled by junk rule
        if _matches_any_glob(self.config.ignore_globs, name):
            return True
        return False

    def _rule_matches(
        self,
        rule: Rule,
        *,
        folder: WatchedFolder,
        name: str,
        ext: str,
        is_dir: bool,
        size_bytes: int,
        age_days: float,
        mac_meta: dict[str, Any],
    ) -> tuple[bool, list[str]]:
        if not rule.enabled:
            return False, []
        if rule.folders and folder.id not in rule.folders:
            return False, []
        if rule.target_kind == "file" and is_dir:
            return False, []
        if rule.target_kind == "dir" and not is_dir:
            return False, []
        if rule.min_age_days > 0 and age_days < rule.min_age_days:
            return False, []
        if rule.max_age_days is not None and age_days > rule.max_age_days:
            return False, []
        if rule.min_size_mb is not None and (size_bytes / (1024 * 1024)) < rule.min_size_mb:
            return False, []
        if rule.exclude_patterns and _matches_any_regex(rule.exclude_patterns, name):
            return False, []
        if rule.require_screen_capture_xattr and not mac_meta.get("is_screen_capture"):
            return False, []

        signals: list[str] = []
        checks: list[bool] = []

        if rule.extensions:
            ext_ok = (not is_dir) and (ext in rule.extensions)
            checks.append(ext_ok)
            if ext_ok:
                signals.append(f"ext:{ext}")

        if rule.name_patterns:
            pat = _matches_any_regex(rule.name_patterns, name)
            # For screenshot rules, macOS kMDItemIsScreenCapture xattr also satisfies name pattern
            xattr_screen = bool(mac_meta.get("is_screen_capture")) and ("screenshot" in rule.id)
            pat_ok = (pat is not None) or xattr_screen
            checks.append(pat_ok)
            if pat is not None:
                signals.append(f"pattern:{pat}")
            elif xattr_screen:
                signals.append("xattr:kMDItemIsScreenCapture")

        if rule.glob_patterns:
            glob_ok = _matches_any_glob(rule.glob_patterns, name)
            checks.append(glob_ok)
            if glob_ok:
                signals.append("glob_match")

        if not checks:
            return False, []

        matched = any(checks) if rule.match_mode == "any" else all(checks)
        return matched, signals

    def scan(
        self,
        folder_ids: list[str] | None = None,
        *,
        respect_cooldown: bool = False,
    ) -> ScanReport:
        t0 = time.monotonic()
        now = self._now()
        cooldown = self.config.automation.cooldown_seconds if respect_cooldown else 0

        items: list[PlannedAction] = []
        dup_groups: list[DuplicateGroup] = []
        version_chains: list[VersionChain] = []
        folders_scanned: list[dict[str, Any]] = []
        warnings: list[str] = []

        sorted_rules = sorted(self.config.rules, key=lambda r: (r.priority, r.id))

        for folder in self.config.folders:
            if not folder.enabled:
                continue
            if folder_ids and folder.id not in folder_ids:
                continue

            forbidden, f_reason = is_forbidden_path(folder.path)
            if forbidden:
                warnings.append(f"Skipped '{folder.name}': {f_reason}")
                continue

            fpath = Path(folder.path).expanduser()
            if not fpath.exists():
                warnings.append(f"Folder does not exist or is inaccessible: {fpath}")
                continue

            try:
                raw_entries = sorted(fpath.iterdir(), key=lambda p: p.name.lower())
            except PermissionError:
                warnings.append(
                    f"macOS privacy permission required to access {fpath}. "
                    f"Grant Files & Folders permission in System Settings > Privacy & Security."
                )
                continue
            except OSError as exc:
                warnings.append(f"Error listing {fpath}: {exc}")
                continue

            entries: list[dict[str, Any]] = []
            dirs_by_lower: dict[str, Path] = {}
            by_size: dict[int, list[dict[str, Any]]] = defaultdict(list)

            for p in raw_entries:
                if p.is_symlink():
                    continue
                if self.is_ignored_entry(p, folder):
                    continue
                try:
                    st = p.lstat()
                except OSError:
                    continue

                is_dir = p.is_dir()
                size_bytes = _dir_size(p) if is_dir else st.st_size
                age_sec = max(0.0, now - st.st_mtime)
                age_days = age_sec / 86400.0
                ext = "" if is_dir else p.suffix.lower()
                is_prot, prot_pat = self.is_protected_name(p.name)
                mac_meta = read_macos_metadata(p)
                pin_tags_lower = {t.lower() for t in self.config.pin_tags}
                is_pinned = any(t.lower() in pin_tags_lower for t in mac_meta.get("finder_tags", []))

                entry = {
                    "path": p,
                    "name": p.name,
                    "is_dir": is_dir,
                    "ext": ext,
                    "size_bytes": size_bytes,
                    "mtime": st.st_mtime,
                    "age_sec": age_sec,
                    "age_days": age_days,
                    "protected_by_name": is_prot,
                    "protected_pattern": prot_pat,
                    "pinned": is_pinned,
                    "mac_meta": mac_meta,
                    "is_git_repo": _is_git_repo(p) if is_dir else False,
                    "sha256": None,
                }
                entries.append(entry)
                if is_dir:
                    dirs_by_lower[p.name.lower()] = p
                elif size_bytes > 0 and not is_prot and not is_pinned:
                    by_size[size_bytes].append(entry)

            # Pass 1: Content-based SHA-256 exact duplicate detection (non-protected files only!)
            dup_trash_map: dict[str, tuple[str, str]] = {}  # src_path -> (keep_path, sha256)
            if self.config.dedup_enabled:
                for sz, same_size in by_size.items():
                    if len(same_size) < 2:
                        continue
                    by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    for e in same_size:
                        digest = _sha256_file(e["path"])
                        if digest:
                            e["sha256"] = digest
                            by_hash[digest].append(e)
                    for digest, group in by_hash.items():
                        if len(group) < 2:
                            continue
                        ranked = sorted(
                            group,
                            key=lambda x: _canonical_dup_rank(x["path"], x["mtime"]),
                        )
                        keeper = ranked[0]
                        dups = ranked[1:]
                        dup_groups.append(
                            DuplicateGroup(
                                sha256=digest,
                                folder_id=folder.id,
                                size_bytes=sz,
                                keep_path=str(keeper["path"]),
                                keep_name=keeper["name"],
                                duplicate_paths=[str(d["path"]) for d in dups],
                                wasted_bytes=sz * len(dups),
                            )
                        )
                        for d in dups:
                            dup_trash_map[str(d["path"])] = (str(keeper["path"]), digest)

            # Pass 2: Version chain detection (advisory — surfaces superseded decks/zips for review!)
            if self.config.version_chain_detection:
                version_chains.extend(self._detect_version_chains(entries, folder.id))

            # Pass 3: Classify each entry
            folder_bytes = 0
            for e in entries:
                p: Path = e["path"]
                folder_bytes += e["size_bytes"]
                item = self._classify_entry(
                    e,
                    folder=folder,
                    sorted_rules=sorted_rules,
                    dirs_by_lower=dirs_by_lower,
                    dup_trash_map=dup_trash_map,
                    cooldown=cooldown,
                )
                items.append(item)

            folders_scanned.append(
                {
                    "id": folder.id,
                    "name": folder.name,
                    "path": str(fpath),
                    "destination_root": folder.destination_root or str(fpath / "_Sorted"),
                    "item_count": len(entries),
                    "total_bytes": folder_bytes,
                }
            )

        summary = self._build_summary(items, dup_groups, version_chains)
        duration_ms = int((time.monotonic() - t0) * 1000)
        return ScanReport(
            scanned_at=now,
            duration_ms=duration_ms,
            folders_scanned=folders_scanned,
            items=items,
            duplicate_groups=dup_groups,
            version_chains=version_chains,
            warnings=warnings,
            summary=summary,
        )

    def _classify_entry(
        self,
        e: dict[str, Any],
        *,
        folder: WatchedFolder,
        sorted_rules: list[Rule],
        dirs_by_lower: dict[str, Path],
        dup_trash_map: dict[str, tuple[str, str]],
        cooldown: int,
    ) -> PlannedAction:
        p: Path = e["path"]
        src_str = str(p)
        item_id = hashlib.blake2b(src_str.encode("utf-8"), digest_size=8).hexdigest()

        # Cooldown guard (watch / background mode never touches freshly modified files)
        if cooldown > 0 and e["age_sec"] < cooldown:
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=e["is_dir"],
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="keep",
                category="Recent (Cooldown)",
                rule_id="cooldown_guard",
                rule_name="Recent File Cooldown",
                reason=f"Modified {int(e['age_sec'])}s ago (< {cooldown}s settle window)",
                auto_apply=False,
                signals=["cooldown"],
            )

        # Tier-0a: User-pinned via macOS Finder tag
        if e["pinned"]:
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=e["is_dir"],
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="keep",
                category="Pinned",
                rule_id="pinned_finder_tag",
                rule_name="Pinned Finder Tag",
                reason=f"Pinned by Finder tag ({', '.join(e['mac_meta'].get('finder_tags', []))})",
                protected=True,
                auto_apply=False,
                signals=["finder_tag:pinned"],
            )

        # Tier-0b: Git repositories in watched folders are NEVER touched automatically
        if e["is_git_repo"]:
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=True,
                extension="",
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="keep",
                category="Git Repository",
                rule_id="git_repo_guard",
                rule_name="Git Repository Guard",
                reason="Folder contains .git repository — protected from auto-organization",
                protected=True,
                auto_apply=False,
                signals=["git_repo"],
            )

        # Tier-1: Exact SHA-256 duplicate (never runs on protected files)
        if src_str in dup_trash_map and not e["protected_by_name"]:
            keeper_path, digest = dup_trash_map[src_str]
            keeper_name = Path(keeper_path).name
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=False,
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="trash",
                category="Exact Duplicates",
                rule_id="exact_duplicates",
                rule_name="Exact Duplicate (SHA-256)",
                reason=f"Byte-identical copy of '{keeper_name}' (SHA-256: {digest[:12]})",
                protected=False,
                auto_apply=True,
                duplicate_of=keeper_path,
                sha256=digest,
                signals=[f"sha256:{digest[:12]}"],
            )

        # Tier-2: Already-extracted archive paired with non-empty matching folder
        if (
            self.config.extracted_archive_cleanup_enabled
            and not e["is_dir"]
            and not e["protected_by_name"]
            and e["ext"] in ARCHIVE_EXTENSIONS
            and e["age_days"] >= self.config.extracted_archive_min_age_days
        ):
            stem_lower = p.stem.lower()
            if p.name.lower().endswith(".tar.gz"):
                stem_lower = p.name[:-7].lower()
            matching_dir = dirs_by_lower.get(stem_lower)
            if matching_dir is not None and _dir_is_non_empty(matching_dir):
                return PlannedAction(
                    id=item_id,
                    folder_id=folder.id,
                    folder_name=folder.name,
                    source_path=src_str,
                    name=e["name"],
                    is_dir=False,
                    extension=e["ext"],
                    size_bytes=e["size_bytes"],
                    age_days=round(e["age_days"], 2),
                    mtime=e["mtime"],
                    action="trash",
                    category="Extracted Archives",
                    rule_id="extracted_archives",
                    rule_name="Already-Extracted Archive",
                    reason=f"Archive already extracted into '{matching_dir.name}/'",
                    protected=False,
                    auto_apply=True,
                    signals=[f"extracted_dir:{matching_dir.name}"],
                )

        # Tier-2b: Desktop 24h active workspace grace period (fresh screenshots/recordings stay visible on Desktop!)
        if folder.id == "desktop" and not e["is_dir"] and e["age_days"] < 1.0 and not e["protected_by_name"]:
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=False,
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="keep",
                category="Recent on Desktop",
                rule_id="desktop_grace_period",
                rule_name="Desktop 24h Grace Period",
                reason=f"Fresh file ({e['age_days'] * 24:.1f}h old) — stays on Desktop for 24h before moving",
                auto_apply=False,
                signals=["grace_period"],
            )

        # Tier-3: Priority-ordered rules
        for rule in sorted_rules:
            matched, signals = self._rule_matches(
                rule,
                folder=folder,
                name=e["name"],
                ext=e["ext"],
                is_dir=e["is_dir"],
                size_bytes=e["size_bytes"],
                age_days=e["age_days"],
                mac_meta=e["mac_meta"],
            )
            if not matched:
                continue

            effective_protected = rule.protected or e["protected_by_name"]
            effective_action = rule.action
            reason_parts = [f"Matched '{rule.name}'"]

            # Age-based upgrade from move -> trash (ONLY if NOT protected!)
            if (
                effective_action == "move"
                and rule.trash_after_days is not None
                and e["age_days"] >= rule.trash_after_days
                and not effective_protected
            ):
                effective_action = "trash"
                reason_parts.append(f"aged {e['age_days']:.0f}d >= {rule.trash_after_days:.0f}d trash threshold")
                signals.append(f"age>={int(rule.trash_after_days)}d")

            # Hard safety guard: protected files can NEVER be auto-trashed
            if effective_protected and effective_action == "trash":
                effective_action = "review"
                reason_parts.append("blocked from auto-trash by Protected Guard")
                signals.append("protected_guard")

            # Large archive advisory review flag
            auto_apply = rule.auto_apply
            if (
                rule.id == "archives_and_zips"
                and self.config.large_archive_review_mb > 0
                and (e["size_bytes"] / (1024 * 1024)) >= self.config.large_archive_review_mb
            ):
                signals.append(f"large_archive>={int(self.config.large_archive_review_mb)}MB")
                reason_parts.append(f"large archive ({format_size(e['size_bytes'])})")

            dst_path: str | None = None
            if effective_action == "move":
                dest_dir = _expand_destination(rule.destination or rule.category, folder, e["mtime"])
                dst_path = str(dest_dir / e["name"])
                reason_parts.append(f"-> {dest_dir}")
            elif effective_action == "trash":
                reason_parts.append("-> macOS Trash (reversible)")
            elif effective_action == "review" and rule.destination:
                dest_dir = _expand_destination(rule.destination, folder, e["mtime"])
                dst_path = str(dest_dir / e["name"])

            if e["mac_meta"].get("quarantine_agent"):
                signals.append(f"from:{e['mac_meta']['quarantine_agent']}")

            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=e["is_dir"],
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action=effective_action,
                category=rule.category,
                rule_id=rule.id,
                rule_name=rule.name,
                reason=" · ".join(reason_parts),
                destination_path=dst_path,
                protected=effective_protected,
                auto_apply=auto_apply and not (effective_protected and effective_action == "trash"),
                sha256=e["sha256"],
                finder_tag=rule.finder_tag,
                signals=signals,
            )

        # Tier-4: Unmatched items
        if e["protected_by_name"]:
            dest_dir = _expand_destination("Personal & Vault", folder, e["mtime"])
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=e["is_dir"],
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="review",
                category="Personal & Vault",
                rule_id="protected_fallback",
                rule_name="Protected File Guard",
                reason=f"Matched protected pattern '{e['protected_pattern']}' — kept safe for review",
                destination_path=str(dest_dir / e["name"]),
                protected=True,
                auto_apply=False,
                signals=["protected_guard"],
            )

        # Directories that aren't installer/junk folders are kept safe in place by default
        if e["is_dir"]:
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=True,
                extension="",
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="keep",
                category="Folders",
                rule_id="keep_user_folders",
                rule_name="Keep User Folders",
                reason="User subfolder left intact (not an installer or junk directory)",
                auto_apply=False,
                signals=["folder"],
            )

        # Desktop recent files waiting for age gate (e.g., <1d screenshots/recordings)
        if folder.id == "desktop" and e["age_days"] < 1.0:
            return PlannedAction(
                id=item_id,
                folder_id=folder.id,
                folder_name=folder.name,
                source_path=src_str,
                name=e["name"],
                is_dir=False,
                extension=e["ext"],
                size_bytes=e["size_bytes"],
                age_days=round(e["age_days"], 2),
                mtime=e["mtime"],
                action="keep",
                category="Recent on Desktop",
                rule_id="desktop_grace_period",
                rule_name="Desktop 24h Grace Period",
                reason=f"Fresh file ({e['age_days'] * 24:.1f}h old) — stays on Desktop for 24h before moving",
                auto_apply=False,
                signals=["grace_period"],
            )

        return PlannedAction(
            id=item_id,
            folder_id=folder.id,
            folder_name=folder.name,
            source_path=src_str,
            name=e["name"],
            is_dir=False,
            extension=e["ext"],
            size_bytes=e["size_bytes"],
            age_days=round(e["age_days"], 2),
            mtime=e["mtime"],
            action="keep",
            category="Uncategorized",
            rule_id="unmatched_keep",
            rule_name="No Rule Matched",
            reason="No rule matched — left in place safely",
            auto_apply=False,
            signals=[],
        )

    def _detect_version_chains(self, entries: list[dict[str, Any]], folder_id: str) -> list[VersionChain]:
        families: dict[tuple[str, str], list[tuple[tuple[int, ...], float, dict[str, Any]]]] = defaultdict(list)
        for e in entries:
            if e["is_dir"] or e["protected_by_name"]:
                continue
            stem = e["path"].stem
            m = _VERSION_RE.match(stem)
            if not m:
                continue
            base = re.sub(r"[\s_-]+", "_", m.group("base").strip()).lower()
            ver = _parse_version_tuple(m.group("ver"))
            families[(base, e["ext"])].append((ver, e["mtime"], e))

        chains: list[VersionChain] = []
        for (base, ext), members in families.items():
            if len(members) < 2:
                continue
            members.sort(key=lambda t: (t[0], t[1]))
            latest = members[-1][2]
            older = [m[2] for m in members[:-1]]
            reclaimable = sum(o["size_bytes"] for o in older)
            chains.append(
                VersionChain(
                    family=f"{base}*{ext}",
                    folder_id=folder_id,
                    latest_path=str(latest["path"]),
                    latest_name=latest["name"],
                    older_items=[
                        {
                            "path": str(o["path"]),
                            "name": o["name"],
                            "size_bytes": o["size_bytes"],
                            "age_days": round(o["age_days"], 2),
                        }
                        for o in older
                    ],
                    reclaimable_bytes=reclaimable,
                )
            )
        chains.sort(key=lambda c: -c.reclaimable_bytes)
        return chains

    def _build_summary(
        self,
        items: list[PlannedAction],
        dup_groups: list[DuplicateGroup],
        version_chains: list[VersionChain],
    ) -> dict[str, Any]:
        counts: dict[str, int] = {"move": 0, "trash": 0, "keep": 0, "review": 0}
        bytes_by_action: dict[str, int] = {"move": 0, "trash": 0, "keep": 0, "review": 0}
        by_category: dict[str, dict[str, Any]] = {}
        protected_count = 0
        auto_apply_count = 0

        for it in items:
            counts[it.action] = counts.get(it.action, 0) + 1
            bytes_by_action[it.action] = bytes_by_action.get(it.action, 0) + it.size_bytes
            if it.protected:
                protected_count += 1
            if it.auto_apply and it.action in ("move", "trash"):
                auto_apply_count += 1
            cat = by_category.setdefault(
                it.category,
                {"category": it.category, "count": 0, "size_bytes": 0, "actions": defaultdict(int)},
            )
            cat["count"] += 1
            cat["size_bytes"] += it.size_bytes
            cat["actions"][it.action] += 1

        categories_list = sorted(
            [
                {
                    "category": v["category"],
                    "count": v["count"],
                    "size_bytes": v["size_bytes"],
                    "actions": dict(v["actions"]),
                }
                for v in by_category.values()
            ],
            key=lambda x: (-x["size_bytes"], -x["count"]),
        )

        return {
            "total_items": len(items),
            "total_bytes": sum(i.size_bytes for i in items),
            "counts": counts,
            "bytes_by_action": bytes_by_action,
            "reclaimable_bytes": bytes_by_action["trash"],
            "version_chain_reclaimable_bytes": sum(v.reclaimable_bytes for v in version_chains),
            "duplicate_groups_count": len(dup_groups),
            "duplicate_wasted_bytes": sum(d.wasted_bytes for d in dup_groups),
            "version_chains_count": len(version_chains),
            "protected_count": protected_count,
            "auto_apply_count": auto_apply_count,
            "categories": categories_list,
        }

    def explain_path(self, target_path: str | Path) -> dict[str, Any]:
        """Explain exactly how Declutter classifies a given file path (or hypothetical filename)."""
        p = Path(target_path).expanduser()
        folder = next(
            (
                f
                for f in self.config.folders
                if str(p.parent.resolve() if p.parent.exists() else p.parent)
                == str(Path(f.path).expanduser().resolve() if Path(f.path).expanduser().exists() else Path(f.path).expanduser())
            ),
            self.config.folders[0] if self.config.folders else WatchedFolder(id="downloads", name="Downloads", path=str(p.parent)),
        )
        now = self._now()
        exists = p.exists()
        st = p.lstat() if exists else None
        is_dir = p.is_dir() if exists else False
        size_bytes = (_dir_size(p) if is_dir else st.st_size) if st else 0
        mtime = st.st_mtime if st else now - (5 * 86400)
        age_days = max(0.0, (now - mtime) / 86400.0)
        ext = "" if is_dir else p.suffix.lower()
        is_prot, prot_pat = self.is_protected_name(p.name)
        mac_meta = read_macos_metadata(p) if exists else {
            "is_screen_capture": False,
            "finder_tags": [],
            "quarantine_agent": None,
            "where_froms": [],
        }

        entry = {
            "path": p,
            "name": p.name,
            "is_dir": is_dir,
            "ext": ext,
            "size_bytes": size_bytes,
            "mtime": mtime,
            "age_sec": age_days * 86400.0,
            "age_days": age_days,
            "protected_by_name": is_prot,
            "protected_pattern": prot_pat,
            "pinned": any(t.lower() in {x.lower() for x in self.config.pin_tags} for t in mac_meta.get("finder_tags", [])),
            "mac_meta": mac_meta,
            "is_git_repo": _is_git_repo(p) if is_dir else False,
            "sha256": None,
        }
        sorted_rules = sorted(self.config.rules, key=lambda r: (r.priority, r.id))
        plan = self._classify_entry(
            entry,
            folder=folder,
            sorted_rules=sorted_rules,
            dirs_by_lower={},
            dup_trash_map={},
            cooldown=0,
        )
        return {
            "exists": exists,
            "protected_by_name": is_prot,
            "protected_pattern": prot_pat,
            "macos_metadata": mac_meta,
            "decision": plan.to_dict(),
        }

    def apply(
        self,
        items: list[PlannedAction],
        *,
        mode: str = "manual",
        dry_run: bool = False,
        safe_only: bool = False,
        selected_ids: set[str] | None = None,
        action_overrides: dict[str, str] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Execute planned moves/trashing safely with full SQLite undo journal.

        NEVER permanently deletes any file — all deletions go through macOS Trash.
        """
        overrides = action_overrides or {}
        run_id = self.journal.start_run(mode=mode, dry_run=dry_run, notes=notes) if self.journal else f"dry_{uuid.uuid4().hex[:8]}"

        moved = 0
        trashed = 0
        skipped = 0
        failed = 0
        reclaimed = 0
        results: list[dict[str, Any]] = []
        seq = 0

        for item in items:
            if selected_ids is not None and item.id not in selected_ids:
                continue

            action = overrides.get(item.id, item.action)

            # Enforce hard safety guard: protected items cannot be trashed in safe_only/auto mode
            if safe_only and (not item.auto_apply or (item.protected and action == "trash")):
                skipped += 1
                continue

            if action in ("keep", "review", "skip"):
                skipped += 1
                continue

            src = Path(item.source_path)
            forbidden_src, f_reason = is_forbidden_path(src)
            if forbidden_src:
                failed += 1
                results.append({"id": item.id, "src": str(src), "status": "failed", "error": f_reason})
                continue

            if not src.exists() and not src.is_symlink():
                skipped += 1
                results.append({"id": item.id, "src": str(src), "status": "skipped", "error": "Source missing"})
                continue

            # Guard against touching actively written files (< 5 min old)
            if not dry_run and item.age_days < (5.0 / 1440.0) and is_file_in_use(src):
                skipped += 1
                results.append({"id": item.id, "src": str(src), "status": "skipped", "error": "File is currently open"})
                continue

            seq += 1
            op_id = f"op_{uuid.uuid4().hex[:12]}"

            if action == "trash":
                if dry_run:
                    trashed += 1
                    reclaimed += item.size_bytes
                    results.append({"id": item.id, "action": "trash", "src": str(src), "dst": "~/.Trash", "status": "dry_run"})
                    continue

                ok, trashed_path, err = move_to_trash(src, trash_dir_override=self.trash_dir_override)
                status = "applied" if ok else "failed"
                if ok:
                    trashed += 1
                    reclaimed += item.size_bytes
                else:
                    failed += 1

                op = JournalOperation(
                    op_id=op_id,
                    run_id=run_id,
                    seq=seq,
                    timestamp=self._now(),
                    action="trash",
                    folder_id=item.folder_id,
                    rule_id=item.rule_id,
                    category=item.category,
                    src_path=str(src),
                    dst_path=trashed_path,
                    size_bytes=item.size_bytes,
                    sha256=None if item.protected else item.sha256,
                    status=status,
                    error=err,
                )
                if self.journal:
                    self.journal.record_operation(op)
                results.append(op.to_dict())

            elif action == "move":
                if not item.destination_path:
                    skipped += 1
                    continue
                raw_dst = Path(item.destination_path)
                forbidden_dst, fd_reason = is_forbidden_path(raw_dst)
                if forbidden_dst:
                    failed += 1
                    results.append({"id": item.id, "src": str(src), "status": "failed", "error": fd_reason})
                    continue

                if dry_run:
                    moved += 1
                    results.append({"id": item.id, "action": "move", "src": str(src), "dst": str(raw_dst), "status": "dry_run"})
                    continue

                try:
                    raw_dst.parent.mkdir(parents=True, exist_ok=True)
                    final_dst = unique_path(raw_dst)
                    shutil.move(str(src), str(final_dst))
                    if self.config.automation.apply_finder_tags and item.finder_tag:
                        add_finder_tag(final_dst, item.finder_tag)
                    moved += 1
                    op = JournalOperation(
                        op_id=op_id,
                        run_id=run_id,
                        seq=seq,
                        timestamp=self._now(),
                        action="move",
                        folder_id=item.folder_id,
                        rule_id=item.rule_id,
                        category=item.category,
                        src_path=str(src),
                        dst_path=str(final_dst),
                        size_bytes=item.size_bytes,
                        sha256=None if item.protected else item.sha256,
                        status="applied",
                    )
                except OSError as exc:
                    failed += 1
                    op = JournalOperation(
                        op_id=op_id,
                        run_id=run_id,
                        seq=seq,
                        timestamp=self._now(),
                        action="move",
                        folder_id=item.folder_id,
                        rule_id=item.rule_id,
                        category=item.category,
                        src_path=str(src),
                        dst_path=str(raw_dst),
                        size_bytes=item.size_bytes,
                        sha256=None if item.protected else item.sha256,
                        status="failed",
                        error=str(exc),
                    )
                if self.journal:
                    self.journal.record_operation(op)
                results.append(op.to_dict())

        summary = {
            "run_id": run_id,
            "mode": mode,
            "dry_run": dry_run,
            "moved": moved,
            "trashed": trashed,
            "skipped": skipped,
            "failed": failed,
            "reclaimed_bytes": reclaimed,
        }
        if self.journal:
            self.journal.finish_run(
                run_id,
                moved_count=moved,
                trashed_count=trashed,
                skipped_count=skipped,
                failed_count=failed,
                reclaimed_bytes=reclaimed,
                summary=summary,
            )
        return {**summary, "operations": results}

    def undo_run(self, run_id: str | None = None) -> dict[str, Any]:
        """Reverse all applied operations from a run (including pulling items back from Trash)."""
        if self.journal is None:
            return {"ok": False, "error": "Journal is not configured"}

        target_run_id = run_id or self.journal.get_latest_undoable_run_id()
        if not target_run_id:
            return {"ok": False, "error": "No undoable runs found"}

        run = self.journal.get_run(target_run_id)
        if not run:
            return {"ok": False, "error": f"Run not found: {target_run_id}"}

        ops = [o for o in run["operations"] if o["status"] == "applied"]
        ops.reverse()

        restored = 0
        failed = 0
        details: list[dict[str, Any]] = []

        for op in ops:
            res = self._undo_single_op(op)
            details.append(res)
            if res["ok"]:
                restored += 1
            else:
                failed += 1

        return {
            "ok": failed == 0,
            "run_id": target_run_id,
            "restored": restored,
            "failed": failed,
            "details": details,
        }

    def undo_operation(self, op_id: str) -> dict[str, Any]:
        if self.journal is None:
            return {"ok": False, "error": "Journal is not configured"}
        op = self.journal.get_operation(op_id)
        if not op:
            return {"ok": False, "error": f"Operation not found: {op_id}"}
        if op["status"] != "applied":
            return {"ok": False, "error": f"Operation cannot be undone (status={op['status']})"}
        return self._undo_single_op(op)

    def _undo_single_op(self, op: dict[str, Any]) -> dict[str, Any]:
        assert self.journal is not None
        src = Path(op["src_path"])
        dst = Path(op["dst_path"]) if op.get("dst_path") else None

        if dst is None or (not dst.exists() and not dst.is_symlink()):
            return {
                "ok": False,
                "op_id": op["op_id"],
                "src_path": str(src),
                "dst_path": str(dst) if dst else None,
                "error": "Current file missing at recorded destination (may have been moved or emptied from Trash)",
            }

        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            restore_target = unique_path(src)
            shutil.move(str(dst), str(restore_target))
            self.journal.mark_undone(op["op_id"])

            # Clean up empty created parent directories inside _Sorted (never remove Trash or root folders!)
            if op["action"] in ("move", "smart_rename"):
                self._cleanup_empty_sorted_dirs(dst.parent)

            return {
                "ok": True,
                "op_id": op["op_id"],
                "restored_to": str(restore_target),
                "from_path": str(dst),
            }
        except OSError as exc:
            return {
                "ok": False,
                "op_id": op["op_id"],
                "src_path": str(src),
                "dst_path": str(dst),
                "error": str(exc),
            }

    def _cleanup_empty_sorted_dirs(self, directory: Path) -> None:
        protected_roots = {
            Path(f.path).expanduser().resolve()
            for f in self.config.folders
            if Path(f.path).expanduser().exists()
        }
        protected_roots.add(Path.home().resolve())
        current = directory
        for _ in range(4):
            try:
                resolved = current.resolve()
            except OSError:
                break
            if resolved in protected_roots or "_Sorted" not in str(resolved) and "Screenshots" not in str(resolved) and "Screen Recordings" not in str(resolved):
                break
            try:
                remaining = [c for c in current.iterdir() if c.name != ".DS_Store"]
                if remaining:
                    break
                ds = current / ".DS_Store"
                if ds.exists():
                    ds.unlink()
                current.rmdir()
                current = current.parent
            except OSError:
                break
