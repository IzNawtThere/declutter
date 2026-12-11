"""Optional Smart Rename & Auto-File module (Claude Vision/PDF + safe local preview + SQLite undo)."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import __version__
from .config import is_forbidden_path
from .journal import Journal, JournalOperation
from .licensing import LicenseManager
from .macos import (
    is_file_in_use,
    keychain_delete,
    keychain_get,
    keychain_set,
    read_macos_metadata,
    unique_path,
)
from .models import AppConfig, SmartRenameSettings, WatchedFolder

KEYCHAIN_ANTHROPIC_SERVICE = "DeclutterPro-Anthropic"
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

SUPPORTED_PDF_EXTENSIONS = {".pdf"}
SUPPORTED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".tiff"}
SUPPORTED_EXTENSIONS = SUPPORTED_PDF_EXTENSIONS | SUPPORTED_IMAGE_EXTENSIONS

_IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

# Messy scan / camera / screenshot / generic download patterns
_MESSY_STEM_PATTERNS = [
    re.compile(r"^(img|dsc|pxl|mvimg|dcim)[_-]?\d+", re.IGNORECASE),
    re.compile(r"^scan([\s_-]*\d+|\s+\d{4}[-.]\d{2}[-.]\d{2}.*|$)", re.IGNORECASE),
    re.compile(r"^(adobe\s*scan|camscanner|microsoft\s*lens|hp\s*scan)[\s_-]*", re.IGNORECASE),
    re.compile(r"^(screenshot|screen\s*shot|cleanshot)[\s_-]+\d{4}[-.]\d{2}[-.]\d{2}", re.IGNORECASE),
    re.compile(r"^(image|photo|document|doc|file|untitled|download|attachment|receipt|invoice)([\s_-]*(\(\d+\)|\d+))?$", re.IGNORECASE),
    re.compile(r"^whatsapp\s+(image|document)\s+\d{4}-\d{2}-\d{2}", re.IGNORECASE),
    re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE),
    re.compile(r"^\d{6,}$"),
]

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Transport: (url, headers, json_payload) -> (status_code, response_dict)
VisionTransportFn = Callable[[str, dict[str, str], dict[str, Any]], tuple[int, dict[str, Any]]]


def _default_vision_post(url: str, headers: dict[str, str], payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            body = {"error": {"message": raw.strip() or f"HTTP {exc.code}"}}
        return exc.code, body
    except Exception as exc:
        raise RuntimeError(f"Vision API request failed: {exc}") from exc


def mask_api_key(key: str) -> str:
    cleaned = key.strip()
    if len(cleaned) < 10:
        return "••••"
    return f"{cleaned[:7]}•••{cleaned[-4:]}"


def get_anthropic_api_key(settings: SmartRenameSettings) -> tuple[str | None, str]:
    """Return (api_key, source) checking env var first, then macOS Keychain."""
    env_name = settings.api_key_env or "ANTHROPIC_API_KEY"
    env_val = os.environ.get(env_name, "").strip()
    if env_val:
        return env_val, "env"
    if settings.use_keychain:
        kc_val = keychain_get(KEYCHAIN_ANTHROPIC_SERVICE)
        if kc_val:
            return kc_val.strip(), "keychain"
    return None, ""


def set_anthropic_api_key(api_key: str) -> tuple[bool, str]:
    cleaned = api_key.strip()
    if not cleaned:
        return False, "API key cannot be empty"
    return keychain_set(KEYCHAIN_ANTHROPIC_SERVICE, cleaned)


def clear_anthropic_api_key() -> bool:
    return keychain_delete(KEYCHAIN_ANTHROPIC_SERVICE)


def anthropic_key_status(settings: SmartRenameSettings) -> dict[str, Any]:
    key, source = get_anthropic_api_key(settings)
    return {
        "configured": bool(key),
        "source": source,
        "masked": mask_api_key(key) if key else "",
        "env_var": settings.api_key_env or "ANTHROPIC_API_KEY",
        "keychain_service": KEYCHAIN_ANTHROPIC_SERVICE if settings.use_keychain else "",
    }


def is_messy_filename(filename: str) -> bool:
    path = Path(filename)
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return False
    stem = path.stem.strip()
    if not stem:
        return False
    return any(pat.match(stem) for pat in _MESSY_STEM_PATTERNS)


def _sanitize_slug(raw: str, *, fallback: str = "Document", max_len: int = 36) -> str:
    """Sanitize a filename segment into clean PascalCase/alphanumeric+hyphen with zero path/underscore chars."""
    text = (raw or "").strip()
    # Strip path characters & control bytes first
    text = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", text)
    text = text.replace("..", " ")
    # Split on spaces, underscores, punctuation except hyphens inside words
    tokens = [t for t in re.split(r"[\s_.,;]+", text) if t]
    cleaned_tokens: list[str] = []
    for tok in tokens:
        safe = re.sub(r"[^A-Za-z0-9-]", "", tok).strip("-")
        if not safe:
            continue
        # Preserve acronyms (AWS, IBM, PDF, IRAS) or capitalize first char cleanly
        if safe.isupper() and len(safe) <= 6:
            cleaned_tokens.append(safe)
        elif safe[0].islower():
            cleaned_tokens.append(safe[0].upper() + safe[1:])
        else:
            cleaned_tokens.append(safe)
    joined = "".join(cleaned_tokens)
    if not joined:
        joined = fallback
    return joined[:max_len]


def _normalize_date(raw_date: str | None, fallback_mtime: float) -> str:
    candidate = (raw_date or "").strip()
    if _ISO_DATE_RE.match(candidate):
        try:
            dt.date.fromisoformat(candidate)
            return candidate
        except ValueError:
            pass
    return dt.datetime.fromtimestamp(fallback_mtime).strftime("%Y-%m-%d")


def _normalize_amount(raw_amount: Any) -> str:
    if raw_amount is None:
        return ""
    text = str(raw_amount).strip()
    if not text or text.lower() in ("null", "none", "n/a", "na", "-", "0", "0.00"):
        return ""
    # Normalize "$49.00" -> "USD49.00" or "SGD 128.50" -> "SGD128.50"
    sym_map = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "S$": "SGD"}
    for sym, code in sorted(sym_map.items(), key=lambda x: -len(x[0])):
        if text.startswith(sym):
            text = code + text[len(sym):]
            break
    # Extract optional 3-letter currency + numeric value
    m = re.match(r"^\s*([A-Za-z]{3})?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*([A-Za-z]{3})?\s*$", text)
    if not m:
        safe = re.sub(r"[^A-Za-z0-9.]", "", text)
        return safe[:20]
    ccy = (m.group(1) or m.group(3) or "").upper()
    num = m.group(2).replace(",", "")
    if "." in num:
        whole, frac = num.split(".", 1)
        num = f"{whole}.{frac.ljust(2, '0')[:2]}"
    return f"{ccy}{num}" if ccy else num


def format_semantic_filename(
    *,
    date_str: str | None,
    vendor: str | None,
    doc_type: str | None,
    amount: Any,
    extension: str,
    fallback_mtime: float,
    template: str = "{date}_{vendor}_{doc_type}_{amount}",
) -> str:
    """Format a safe semantic filename like `2026-12-09_Stripe_Invoice_USD49.00.pdf`."""
    ext = extension.lower()
    if ext and not ext.startswith("."):
        ext = "." + ext

    iso_date = _normalize_date(date_str, fallback_mtime)
    clean_vendor = _sanitize_slug(vendor or "", fallback="UnknownVendor", max_len=36)
    clean_type = _sanitize_slug(doc_type or "", fallback="Document", max_len=24)
    clean_amount = _normalize_amount(amount)

    rendered = (
        template.replace("{date}", iso_date)
        .replace("{vendor}", clean_vendor)
        .replace("{doc_type}", clean_type)
        .replace("{amount}", clean_amount)
    )
    # Collapse duplicate separators when amount is empty
    rendered = re.sub(r"_+", "_", rendered).strip("_- .")
    if not rendered:
        rendered = f"{iso_date}_{clean_vendor}_{clean_type}"
    max_stem = max(32, 140 - len(ext))
    rendered = rendered[:max_stem].rstrip("_- .")
    return f"{rendered}{ext}"


def sanitize_user_filename(raw_name: str, original_ext: str) -> str:
    """Sanitize a user-edited filename in the dry-run preview before execution."""
    base = Path(raw_name.strip()).name  # Strip any directory traversal attempts
    base = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "-", base)
    base = base.replace("..", "").strip(" .")
    ext = original_ext.lower()
    if ext and not base.lower().endswith(ext):
        stem = Path(base).stem or "Renamed"
        base = f"{stem}{ext}"
    if not base or base in (".", ".."):
        raise ValueError("Invalid target filename")
    return base[:140]


def _extract_safe_domain_hints(mac_meta: dict[str, Any]) -> list[str]:
    hosts: list[str] = []
    for raw_url in mac_meta.get("where_froms") or []:
        try:
            host = urlparse(str(raw_url)).hostname
            if host and host not in hosts:
                hosts.append(host)
        except Exception:
            continue
    return hosts[:3]


def _render_destination_template(
    doc_type: str,
    date_str: str,
    folder: WatchedFolder,
    settings: SmartRenameSettings,
    auto_file: bool,
    source_parent: Path,
) -> Path:
    if not auto_file:
        return source_parent

    dest_map = settings.category_destinations
    template = None
    lowered_type = (doc_type or "").lower()
    for k, v in dest_map.items():
        if k.lower() == lowered_type:
            template = v
            break
    if template is None:
        for k, v in dest_map.items():
            if k.lower() in lowered_type or lowered_type in k.lower():
                template = v
                break
    if template is None:
        template = dest_map.get("Document", "Documents")

    try:
        parsed_date = dt.date.fromisoformat(date_str)
    except ValueError:
        parsed_date = dt.date.today()

    rendered = (
        template.replace("{YYYY-MM}", parsed_date.strftime("%Y-%m"))
        .replace("{YYYY}", parsed_date.strftime("%Y"))
        .replace("{MM}", parsed_date.strftime("%m"))
        .replace("{DD}", parsed_date.strftime("%d"))
    )
    if rendered.startswith("~") or rendered.startswith("/"):
        return Path(rendered).expanduser()
    root = Path(folder.destination_root).expanduser() if folder.destination_root else (
        Path(folder.path).expanduser() / "_Sorted"
    )
    return root / rendered


def _extract_json_object(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _local_pdf_text(path: Path) -> str:
    if path.suffix.lower() != ".pdf":
        return ""
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        return ""
    try:
        proc = subprocess.run(
            [pdftotext, "-l", "2", str(path), "-"],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if proc.returncode == 0:
            return proc.stdout[:8000]
    except Exception:
        pass
    return ""


def _local_heuristic_extract(path: Path, mac_meta: dict[str, Any], mtime: float) -> dict[str, Any]:
    """Zero-network deterministic text/metadata extractor for text PDFs & screenshots."""
    ext = path.suffix.lower()
    text = _local_pdf_text(path)
    combined = f"{path.stem}\n{text}"

    # Date extraction
    date_found: str | None = None
    iso_m = re.search(r"\b(20\d{2})[-./](0[1-9]|1[0-2])[-./](0[1-9]|[12]\d|3[01])\b", combined)
    if iso_m:
        date_found = f"{iso_m.group(1)}-{iso_m.group(2)}-{iso_m.group(3)}"
    else:
        mon_m = re.search(
            r"\b(0?[1-9]|[12]\d|3[01])\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[\s,]+(20\d{2})\b",
            combined,
            re.IGNORECASE,
        )
        if mon_m:
            months = {
                "jan": "01", "feb": "02", "mar": "03", "apr": "04",
                "may": "05", "jun": "06", "jul": "07", "aug": "08",
                "sep": "09", "oct": "10", "nov": "11", "dec": "12",
            }
            date_found = f"{mon_m.group(3)}-{months[mon_m.group(2)[:3].lower()]}-{int(mon_m.group(1)):02d}"

    # DocType extraction
    lower_txt = combined.lower()
    if ext in SUPPORTED_IMAGE_EXTENSIONS and (
        mac_meta.get("is_screen_capture") or "screenshot" in path.name.lower() or "cleanshot" in path.name.lower()
    ):
        doc_type = "Screenshot"
    elif "tax invoice" in lower_txt or "invoice" in lower_txt:
        doc_type = "Invoice"
    elif "receipt" in lower_txt:
        doc_type = "Receipt"
    elif "statement" in lower_txt:
        doc_type = "Statement"
    elif "agreement" in lower_txt or "contract" in lower_txt:
        doc_type = "Contract"
    elif "warranty" in lower_txt:
        doc_type = "Warranty"
    elif ext in SUPPORTED_IMAGE_EXTENSIONS:
        doc_type = "Scan"
    else:
        doc_type = "Document"

    # Amount extraction (Total preferred)
    amount: str | None = None
    total_m = re.search(
        r"(?:total(?:\s+due|\s+paid)?|amount\s+due|grand\s+total)[^\d$€£S]{0,16}(?:(USD|SGD|EUR|GBP|AUD|MYR)\s*)?([$€£])?\s*([0-9][0-9,]*\.[0-9]{2})",
        combined,
        re.IGNORECASE,
    )
    if total_m:
        ccy = (total_m.group(1) or "").upper()
        sym = total_m.group(2) or ""
        val = total_m.group(3)
        amount = f"{ccy or sym}{val}"
    else:
        ccy_m = re.search(r"\b(USD|SGD|EUR|GBP)\s*([0-9][0-9,]*\.[0-9]{2})\b", combined)
        if ccy_m:
            amount = f"{ccy_m.group(1)}{ccy_m.group(2)}"

    # Vendor extraction: where_froms host -> first crisp uppercase/title header line -> generic
    vendor = ""
    hosts = _extract_safe_domain_hints(mac_meta)
    if hosts:
        host_parts = [p for p in hosts[0].split(".") if p not in ("www", "billing", "app", "mail", "docs", "com", "net", "org", "io", "sg", "co")]
        if host_parts:
            vendor = host_parts[0]
    if not vendor and text:
        for line in text.splitlines()[:12]:
            stripped = line.strip()
            if 3 <= len(stripped) <= 40 and not re.search(r"invoice|receipt|date|page|\d{4}", stripped, re.I):
                vendor = stripped
                break
    if not vendor:
        vendor = "ScreenCapture" if doc_type == "Screenshot" else "Scanned"

    return {
        "date": _normalize_date(date_found, mtime),
        "vendor": vendor,
        "doc_type": doc_type,
        "amount": amount,
        "confidence": 0.65 if text else 0.45,
        "summary": "Extracted locally from PDF text & file metadata" if text else "Extracted locally from filename & macOS metadata",
        "provider": "local_heuristic",
    }


def _prepare_image_bytes(path: Path) -> tuple[bytes, str]:
    ext = path.suffix.lower()
    if ext in _IMAGE_MIME_TYPES:
        return path.read_bytes(), _IMAGE_MIME_TYPES[ext]

    # Convert .heic / .tiff on macOS using native `sips`
    if sys.platform == "darwin" and shutil.which("sips"):
        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "converted.png"
            proc = subprocess.run(
                ["sips", "-s", "format", "png", str(path), "--out", str(out_png)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and out_png.exists():
                return out_png.read_bytes(), "image/png"
    raise ValueError(f"Unsupported image format for Vision inspection: {ext}")


def build_claude_vision_payload(
    path: Path,
    *,
    model: str,
    mac_meta: dict[str, Any],
    mtime: float,
) -> dict[str, Any]:
    """Build an Anthropic `/v1/messages` payload for PDF or Vision image inspection."""
    ext = path.suffix.lower()
    b64_block: dict[str, Any]
    if ext in SUPPORTED_PDF_EXTENSIONS:
        raw = path.read_bytes()
        b64_block = {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(raw).decode("ascii"),
            },
        }
    elif ext in SUPPORTED_IMAGE_EXTENSIONS:
        img_bytes, mime = _prepare_image_bytes(path)
        b64_block = {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": mime,
                "data": base64.b64encode(img_bytes).decode("ascii"),
            },
        }
    else:
        raise ValueError(f"Unsupported file extension: {ext}")

    mtime_iso = dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
    hosts = _extract_safe_domain_hints(mac_meta)
    hint_lines = [
        f"Original filename: {path.name}",
        f"File modified date: {mtime_iso}",
    ]
    if hosts:
        hint_lines.append(f"Source domains: {', '.join(hosts)}")

    prompt = (
        "Inspect this document or screenshot and extract structured naming metadata.\n"
        "Respond with ONLY a valid JSON object (no markdown fences) containing:\n"
        "{\n"
        '  "date": "YYYY-MM-DD (document date if visible, otherwise file modified date)",\n'
        '  "vendor": "Concise vendor, issuer, or app name (1-3 words, PascalCase, no underscores)",\n'
        '  "doc_type": "One of: Invoice, Receipt, Statement, Contract, Quote, TaxNote, Warranty, BoardingPass, Screenshot, Report, Letter, Document",\n'
        '  "amount": "Currency code + total amount e.g. USD49.00 or SGD128.50, or null if not a financial document",\n'
        '  "confidence": 0.0 to 1.0,\n'
        '  "summary": "Brief factual 1-sentence description of what was read"\n'
        "}\n\n"
        + "\n".join(hint_lines)
    )

    return {
        "model": model,
        "max_tokens": 350,
        "temperature": 0,
        "messages": [
            {
                "role": "user",
                "content": [
                    b64_block,
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }


def extract_with_claude_vision(
    path: Path,
    *,
    settings: SmartRenameSettings,
    mac_meta: dict[str, Any],
    mtime: float,
    api_key: str | None = None,
    pro_activation_id: str = "",
    transport: VisionTransportFn | None = None,
) -> dict[str, Any]:
    """Call Anthropic Messages API (or configured Pro Relay) for PDF/Vision extraction."""
    payload = build_claude_vision_payload(
        path,
        model=settings.model,
        mac_meta=mac_meta,
        mtime=mtime,
    )

    if api_key:
        url = ANTHROPIC_MESSAGES_URL
        headers = {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        provider_label = "claude_vision"
    elif settings.pro_relay_url.strip() and pro_activation_id:
        url = settings.pro_relay_url.strip()
        headers = {
            "Authorization": f"Bearer {pro_activation_id}",
            "content-type": "application/json",
            "User-Agent": f"DeclutterPro/{__version__} (macOS)",
        }
        provider_label = "pro_relay"
    else:
        raise RuntimeError("No Anthropic API key or Pro Vision relay configured")

    post = transport or _default_vision_post
    code, resp = post(url, headers, payload)
    if code >= 400:
        err = resp.get("error")
        msg = err.get("message") if isinstance(err, dict) else (err or resp.get("message") or f"HTTP {code}")
        raise RuntimeError(f"Claude Vision API error ({code}): {msg}")

    # Extract text from Anthropic Messages response (`content: [{"type": "text", "text": "..."}]`)
    # or direct JSON dict if relay returns extracted fields directly.
    extracted: dict[str, Any] | None = None
    if isinstance(resp.get("content"), list):
        text_parts = [
            str(block.get("text", ""))
            for block in resp["content"]
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        extracted = _extract_json_object("\n".join(text_parts))
    elif "vendor" in resp or "doc_type" in resp:
        extracted = resp

    if not extracted:
        raise RuntimeError("Claude Vision response did not contain valid JSON metadata")

    return {
        "date": _normalize_date(str(extracted.get("date") or ""), mtime),
        "vendor": str(extracted.get("vendor") or "UnknownVendor"),
        "doc_type": str(extracted.get("doc_type") or "Document"),
        "amount": extracted.get("amount"),
        "confidence": float(extracted.get("confidence", 0.9)),
        "summary": str(extracted.get("summary") or "Extracted via Claude Vision/PDF"),
        "provider": provider_label,
    }


@dataclass
class SmartRenameProposal:
    proposal_id: str
    folder_id: str
    folder_name: str
    source_path: str
    original_name: str
    proposed_name: str
    destination_dir: str
    proposed_path: str
    collision_resolved_path: str
    date: str
    vendor: str
    doc_type: str
    amount: str
    category: str
    confidence: float
    reason: str
    provider: str
    auto_file: bool
    size_bytes: int
    mtime: float
    protected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SmartRenameProposal":
        return cls(
            proposal_id=str(data["proposal_id"]),
            folder_id=str(data.get("folder_id", "manual")),
            folder_name=str(data.get("folder_name", "Selected")),
            source_path=str(data["source_path"]),
            original_name=str(data["original_name"]),
            proposed_name=str(data["proposed_name"]),
            destination_dir=str(data["destination_dir"]),
            proposed_path=str(data["proposed_path"]),
            collision_resolved_path=str(data.get("collision_resolved_path", data["proposed_path"])),
            date=str(data.get("date", "")),
            vendor=str(data.get("vendor", "")),
            doc_type=str(data.get("doc_type", "Document")),
            amount=str(data.get("amount", "")),
            category=str(data.get("category", "Documents")),
            confidence=float(data.get("confidence", 0.0)),
            reason=str(data.get("reason", "")),
            provider=str(data.get("provider", "local_heuristic")),
            auto_file=bool(data.get("auto_file", True)),
            size_bytes=int(data.get("size_bytes", 0)),
            mtime=float(data.get("mtime", 0.0)),
            protected=bool(data.get("protected", False)),
        )


ExtractorFn = Callable[[Path, dict[str, Any], float], dict[str, Any]]


class SmartRenameEngine:
    """Safe, dry-run-first Smart Rename & Auto-File orchestrator backed by SQLite undo."""

    def __init__(
        self,
        config: AppConfig,
        journal: Journal | None = None,
        license_manager: LicenseManager | None = None,
        *,
        vision_transport: VisionTransportFn | None = None,
        extractor: ExtractorFn | None = None,
        now_fn: Callable[[], float] | None = None,
    ):
        self.config = config
        self.journal = journal
        self.license_manager = license_manager or LicenseManager(config.license)
        self.vision_transport = vision_transport
        self.extractor = extractor
        self._now = now_fn or time.time

    def _is_protected(self, path: Path, mac_meta: dict[str, Any]) -> tuple[bool, str]:
        for pat in self.config.protected_patterns:
            try:
                if re.search(pat, path.name):
                    return True, f"Protected Vault pattern '{pat}' — never read or sent externally"
            except re.error:
                continue
        pin_tags_lower = {t.lower() for t in self.config.pin_tags}
        tags = mac_meta.get("finder_tags") or []
        if any(str(t).lower() in pin_tags_lower for t in tags):
            return True, "Pinned Finder tag — protected from Smart Rename"
        return False, ""

    def _find_folder_for_path(self, path: Path) -> WatchedFolder:
        try:
            parent_resolved = path.parent.resolve()
        except OSError:
            parent_resolved = path.parent
        for f in self.config.folders:
            fp = Path(f.path).expanduser()
            try:
                f_resolved = fp.resolve()
            except OSError:
                f_resolved = fp
            if parent_resolved == f_resolved or str(parent_resolved).startswith(str(f_resolved) + os.sep):
                return f
        if self.config.folders:
            return self.config.folders[0]
        return WatchedFolder(id="manual", name="Selected", path=str(path.parent))

    def discover_candidates(self, folder_ids: list[str] | None = None, *, limit: int = 30) -> tuple[list[Path], list[dict[str, Any]]]:
        candidates: list[Path] = []
        blocked: list[dict[str, Any]] = []
        for folder in self.config.folders:
            if not folder.enabled:
                continue
            if folder_ids and folder.id not in folder_ids:
                continue
            forbidden, reason = is_forbidden_path(folder.path)
            if forbidden:
                blocked.append({"path": folder.path, "name": folder.name, "reason": reason})
                continue
            fpath = Path(folder.path).expanduser()
            if not fpath.exists():
                continue
            try:
                entries = sorted(fpath.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
            except OSError:
                continue
            for p in entries:
                if p.is_symlink() or p.is_dir():
                    continue
                if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                if not is_messy_filename(p.name):
                    continue
                mac_meta = read_macos_metadata(p)
                is_prot, prot_reason = self._is_protected(p, mac_meta)
                if is_prot:
                    blocked.append({"path": str(p), "name": p.name, "reason": prot_reason, "protected": True})
                    continue
                candidates.append(p)
                if len(candidates) >= limit:
                    return candidates, blocked
        return candidates, blocked

    def _run_extractor(
        self,
        path: Path,
        *,
        mac_meta: dict[str, Any],
        mtime: float,
        provider_override: str | None = None,
        allow_local_fallback: bool = True,
    ) -> dict[str, Any]:
        if self.extractor is not None:
            return self.extractor(path, mac_meta, mtime)

        settings = self.config.smart_rename
        mode = provider_override or settings.provider
        api_key, _ = get_anthropic_api_key(settings)
        ent = self.license_manager.entitlements(self.journal)
        activation_id = ent["license"].get("activation_id", "") if ent["is_pro"] else ""

        if mode == "local":
            return _local_heuristic_extract(path, mac_meta, mtime)

        if mode == "anthropic":
            if not api_key:
                raise RuntimeError("Anthropic API key is not configured (set ANTHROPIC_API_KEY or save key in Smart Rename settings)")
            return extract_with_claude_vision(
                path,
                settings=settings,
                mac_meta=mac_meta,
                mtime=mtime,
                api_key=api_key,
                transport=self.vision_transport,
            )

        if mode == "pro_relay":
            if not (ent["is_pro"] and settings.pro_relay_url.strip() and activation_id):
                raise RuntimeError("Active Declutter Pro license and Pro Vision relay URL required for pro_relay mode")
            return extract_with_claude_vision(
                path,
                settings=settings,
                mac_meta=mac_meta,
                mtime=mtime,
                pro_activation_id=activation_id,
                transport=self.vision_transport,
            )

        # "auto": Prefer Claude Vision/PDF if user key or Pro relay is configured; else local text/metadata fallback
        if api_key or (ent["is_pro"] and settings.pro_relay_url.strip() and activation_id):
            return extract_with_claude_vision(
                path,
                settings=settings,
                mac_meta=mac_meta,
                mtime=mtime,
                api_key=api_key,
                pro_activation_id=activation_id,
                transport=self.vision_transport,
            )

        if allow_local_fallback:
            return _local_heuristic_extract(path, mac_meta, mtime)

        raise RuntimeError("No Anthropic API key configured for Claude Vision/PDF extraction")

    def preview(
        self,
        paths: list[str | Path] | None = None,
        *,
        folder_ids: list[str] | None = None,
        auto_file: bool | None = None,
        provider: str | None = None,
        allow_local_fallback: bool = True,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Inspect messy PDFs/screenshots and return dry-run rename + auto-file proposals (modifies nothing)."""
        settings = self.config.smart_rename
        use_auto_file = settings.auto_file if auto_file is None else bool(auto_file)
        blocked: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        proposals: list[SmartRenameProposal] = []

        if paths:
            candidate_paths = [Path(p).expanduser() for p in paths[:limit]]
        else:
            candidate_paths, blocked = self.discover_candidates(folder_ids=folder_ids, limit=limit)

        max_bytes = int(settings.max_file_mb * 1024 * 1024)

        for p in candidate_paths:
            forbidden, f_reason = is_forbidden_path(p)
            if forbidden:
                blocked.append({"path": str(p), "name": p.name, "reason": f_reason})
                continue
            if not p.exists() or p.is_dir() or p.is_symlink():
                errors.append({"path": str(p), "name": p.name, "error": "File does not exist or is a folder/symlink"})
                continue
            if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
                errors.append({"path": str(p), "name": p.name, "error": f"Unsupported file type: {p.suffix}"})
                continue

            mac_meta = read_macos_metadata(p)
            is_prot, prot_reason = self._is_protected(p, mac_meta)
            if is_prot:
                blocked.append({"path": str(p), "name": p.name, "reason": prot_reason, "protected": True})
                continue

            try:
                st = p.lstat()
            except OSError as exc:
                errors.append({"path": str(p), "name": p.name, "error": str(exc)})
                continue

            if st.st_size > max_bytes:
                errors.append({"path": str(p), "name": p.name, "error": f"File exceeds {settings.max_file_mb:.0f} MB limit"})
                continue

            try:
                meta = self._run_extractor(
                    p,
                    mac_meta=mac_meta,
                    mtime=st.st_mtime,
                    provider_override=provider,
                    allow_local_fallback=allow_local_fallback,
                )
            except Exception as exc:
                errors.append({"path": str(p), "name": p.name, "error": str(exc)})
                continue

            date_str = _normalize_date(str(meta.get("date") or ""), st.st_mtime)
            vendor_clean = _sanitize_slug(str(meta.get("vendor") or ""), fallback="UnknownVendor")
            doc_type_clean = _sanitize_slug(str(meta.get("doc_type") or ""), fallback="Document")
            amount_clean = _normalize_amount(meta.get("amount"))
            proposed_name = format_semantic_filename(
                date_str=date_str,
                vendor=vendor_clean,
                doc_type=doc_type_clean,
                amount=amount_clean,
                extension=p.suffix,
                fallback_mtime=st.st_mtime,
                template=settings.naming_template,
            )

            folder = self._find_folder_for_path(p)
            dest_dir = _render_destination_template(
                doc_type_clean,
                date_str,
                folder,
                settings,
                use_auto_file,
                p.parent,
            )
            forbidden_dst, fd_reason = is_forbidden_path(dest_dir)
            if forbidden_dst:
                blocked.append({"path": str(p), "name": p.name, "reason": fd_reason})
                continue

            proposed_path = dest_dir / proposed_name
            collision_path = unique_path(proposed_path)
            category_label = str(dest_dir.name) if use_auto_file else "In-Place Rename"
            pid = hashlib.blake2b(f"{p}:{proposed_name}".encode("utf-8"), digest_size=8).hexdigest()

            proposals.append(
                SmartRenameProposal(
                    proposal_id=pid,
                    folder_id=folder.id,
                    folder_name=folder.name,
                    source_path=str(p),
                    original_name=p.name,
                    proposed_name=proposed_name,
                    destination_dir=str(dest_dir),
                    proposed_path=str(proposed_path),
                    collision_resolved_path=str(collision_path),
                    date=date_str,
                    vendor=vendor_clean,
                    doc_type=doc_type_clean,
                    amount=amount_clean,
                    category=category_label,
                    confidence=round(float(meta.get("confidence", 0.8)), 2),
                    reason=str(meta.get("summary") or "Semantic document rename"),
                    provider=str(meta.get("provider") or "claude_vision"),
                    auto_file=use_auto_file,
                    size_bytes=st.st_size,
                    mtime=st.st_mtime,
                    protected=False,
                )
            )

        entitlements = self.license_manager.entitlements(self.journal)
        return {
            "ok": True,
            "dry_run": True,
            "proposals": [pr.to_dict() for pr in proposals],
            "blocked": blocked,
            "errors": errors,
            "entitlements": entitlements,
            "key_status": anthropic_key_status(settings),
        }

    def apply(
        self,
        proposals: list[SmartRenameProposal | dict[str, Any]],
        *,
        dry_run: bool = False,
        selected_ids: set[str] | None = None,
        rename_overrides: dict[str, str] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Execute Smart Rename & Auto-File proposals with dry-run support and 1-click SQLite undo."""
        normalized: list[SmartRenameProposal] = [
            p if isinstance(p, SmartRenameProposal) else SmartRenameProposal.from_dict(p)
            for p in proposals
        ]
        if selected_ids is not None:
            normalized = [p for p in normalized if p.proposal_id in selected_ids]

        ent = self.license_manager.entitlements(self.journal)
        if not dry_run and normalized and not ent["is_pro"]:
            remaining = ent["smart_rename_remaining"] or 0
            if remaining <= 0:
                return {
                    "ok": False,
                    "needs_license": True,
                    "error": (
                        f"Free tier limit reached ({ent['smart_rename_free_limit']}/"
                        f"{ent['smart_rename_free_limit']} Smart Renames used). "
                        "Core Declutter cleanup remains free forever; activate a Declutter Pro license key for unlimited Smart Rename."
                    ),
                    "entitlements": ent,
                }
            if len(normalized) > remaining:
                return {
                    "ok": False,
                    "needs_license": True,
                    "error": (
                        f"Free tier has {remaining} Smart Renames remaining, but {len(normalized)} items were selected. "
                        f"Select up to {remaining} items or activate a Declutter Pro license key."
                    ),
                    "entitlements": ent,
                }

        overrides = rename_overrides or {}
        run_id = (
            self.journal.start_run(
                mode="smart_rename_dry_run" if dry_run else "smart_rename",
                dry_run=dry_run,
                notes=notes or "Smart Rename & Auto-File",
            )
            if self.journal
            else f"sr_{uuid.uuid4().hex[:8]}"
        )

        renamed = 0
        skipped = 0
        failed = 0
        results: list[dict[str, Any]] = []
        seq = 0

        for prop in normalized:
            src = Path(prop.source_path)
            forbidden_src, fs_reason = is_forbidden_path(src)
            if forbidden_src:
                failed += 1
                results.append({"proposal_id": prop.proposal_id, "src": str(src), "status": "failed", "error": fs_reason})
                continue
            if not src.exists() or src.is_symlink() or src.is_dir():
                skipped += 1
                results.append({"proposal_id": prop.proposal_id, "src": str(src), "status": "skipped", "error": "Source missing or unsupported"})
                continue

            mac_meta = read_macos_metadata(src)
            is_prot, prot_reason = self._is_protected(src, mac_meta)
            if is_prot:
                failed += 1
                results.append({"proposal_id": prop.proposal_id, "src": str(src), "status": "failed", "error": prot_reason})
                continue

            if not dry_run and is_file_in_use(src):
                skipped += 1
                results.append({"proposal_id": prop.proposal_id, "src": str(src), "status": "skipped", "error": "File is currently open"})
                continue

            target_name = prop.proposed_name
            if prop.proposal_id in overrides and overrides[prop.proposal_id].strip():
                try:
                    target_name = sanitize_user_filename(overrides[prop.proposal_id], src.suffix)
                except ValueError as exc:
                    failed += 1
                    results.append({"proposal_id": prop.proposal_id, "src": str(src), "status": "failed", "error": str(exc)})
                    continue

            dest_dir = Path(prop.destination_dir)
            forbidden_dst, fd_reason = is_forbidden_path(dest_dir)
            if forbidden_dst:
                failed += 1
                results.append({"proposal_id": prop.proposal_id, "src": str(src), "status": "failed", "error": fd_reason})
                continue

            raw_dst = dest_dir / target_name
            if dry_run:
                renamed += 1
                results.append(
                    {
                        "proposal_id": prop.proposal_id,
                        "action": "smart_rename",
                        "src_path": str(src),
                        "dst_path": str(unique_path(raw_dst)),
                        "status": "dry_run",
                    }
                )
                continue

            seq += 1
            op_id = f"op_{uuid.uuid4().hex[:12]}"
            try:
                dest_dir.mkdir(parents=True, exist_ok=True)
                final_dst = unique_path(raw_dst)
                shutil.move(str(src), str(final_dst))
                renamed += 1
                op = JournalOperation(
                    op_id=op_id,
                    run_id=run_id,
                    seq=seq,
                    timestamp=self._now(),
                    action="smart_rename",
                    folder_id=prop.folder_id,
                    rule_id="smart_rename",
                    category=prop.category,
                    src_path=str(src),
                    dst_path=str(final_dst),
                    size_bytes=prop.size_bytes,
                    sha256=None,
                    status="applied",
                )
                if self.journal:
                    self.journal.record_operation(op)
                    self.journal.record_smart_rename_usage(
                        op_id=op_id,
                        source_name=prop.original_name,
                        proposed_name=final_dst.name,
                        provider=prop.provider,
                        billable=True,
                    )
                results.append(op.to_dict())
            except OSError as exc:
                failed += 1
                op = JournalOperation(
                    op_id=op_id,
                    run_id=run_id,
                    seq=seq,
                    timestamp=self._now(),
                    action="smart_rename",
                    folder_id=prop.folder_id,
                    rule_id="smart_rename",
                    category=prop.category,
                    src_path=str(src),
                    dst_path=str(raw_dst),
                    size_bytes=prop.size_bytes,
                    sha256=None,
                    status="failed",
                    error=str(exc),
                )
                if self.journal:
                    self.journal.record_operation(op)
                results.append(op.to_dict())

        summary = {
            "ok": failed == 0,
            "run_id": run_id,
            "dry_run": dry_run,
            "renamed": renamed,
            "moved": renamed,
            "trashed": 0,
            "skipped": skipped,
            "failed": failed,
        }
        if self.journal:
            self.journal.finish_run(
                run_id,
                moved_count=renamed,
                trashed_count=0,
                skipped_count=skipped,
                failed_count=failed,
                reclaimed_bytes=0,
                summary=summary,
            )
        return {
            **summary,
            "operations": results,
            "entitlements": self.license_manager.entitlements(self.journal),
        }
