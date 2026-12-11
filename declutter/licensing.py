"""Paddle Merchant-of-Record license activation, offline grace validation, and Free-tier entitlements."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import DEFAULT_LICENSE_PATH
from .journal import Journal
from .macos import get_hardware_uuid, keychain_delete, keychain_get, keychain_set
from .models import LicenseSettings

KEYCHAIN_LICENSE_SERVICE = "DeclutterPro-PaddleLicense"

# Transport signature: (url, json_payload) -> (http_status_code, response_dict)
TransportFn = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]


def _default_http_post(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"DeclutterPro/{__version__} (macOS)",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            body = {"error": raw.strip() or f"HTTP {exc.code}"}
        return exc.code, body
    except Exception as exc:
        raise RuntimeError(f"Could not reach Paddle license server: {exc}") from exc


def mask_license_key(key: str) -> str:
    cleaned = key.strip()
    if len(cleaned) <= 8:
        return "••••" + cleaned[-2:] if len(cleaned) >= 2 else "••••"
    return f"{cleaned[:5]}••••-••••-{cleaned[-4:]}"


def derive_device_id() -> str:
    """Return a privacy-preserving SHA-256 device fingerprint (never transmits raw hardware serials)."""
    hw = get_hardware_uuid()
    raw = hw or f"{platform.node()}:{uuid.getnode()}"
    return hashlib.sha256(f"declutter-pro-device-v1:{raw}".encode("utf-8")).hexdigest()[:32]


def derive_device_name() -> str:
    node = platform.node().split(".", 1)[0].strip()
    return node or "Mac"


@dataclass
class LicenseRecord:
    status: str = "free"  # "free", "active", "grace", "expired", "revoked"
    plan: str = "free"  # "free", "pro_annual", "pro_lifetime"
    provider: str = "paddle"
    key_masked: str = ""
    key_sha256: str = ""
    activation_id: str = ""
    device_id: str = ""
    device_name: str = ""
    customer_email: str = ""
    activated_at: float | None = None
    last_verified_at: float | None = None
    expires_at: float | None = None
    manage_url: str = ""
    last_error: str = ""
    # Used only when Keychain is disabled (e.g., isolated test environments)
    inline_key: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("inline_key", None)
        d.pop("key_sha256", None)
        return d

    def to_storage_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LicenseRecord":
        return cls(
            status=str(data.get("status", "free")),
            plan=str(data.get("plan", "free")),
            provider=str(data.get("provider", "paddle")),
            key_masked=str(data.get("key_masked", "")),
            key_sha256=str(data.get("key_sha256", "")),
            activation_id=str(data.get("activation_id", "")),
            device_id=str(data.get("device_id", "")),
            device_name=str(data.get("device_name", "")),
            customer_email=str(data.get("customer_email", "")),
            activated_at=float(data["activated_at"]) if data.get("activated_at") is not None else None,
            last_verified_at=float(data["last_verified_at"]) if data.get("last_verified_at") is not None else None,
            expires_at=float(data["expires_at"]) if data.get("expires_at") is not None else None,
            manage_url=str(data.get("manage_url", "")),
            last_error=str(data.get("last_error", "")),
            inline_key=str(data.get("inline_key", "")),
        )


def _unwrap_paddle_payload(body: dict[str, Any]) -> dict[str, Any]:
    inner = body.get("data")
    if isinstance(inner, dict):
        return {**body, **inner}
    return body


class LicenseManager:
    """Manages Paddle MoR license activation, offline grace validation, and Free tier quotas."""

    def __init__(
        self,
        settings: LicenseSettings | None = None,
        *,
        license_path: Path | None = None,
        use_keychain: bool | None = None,
        now_fn: Callable[[], float] | None = None,
    ):
        self.settings = settings or LicenseSettings()
        self.license_path = license_path or DEFAULT_LICENSE_PATH
        # Avoid modifying real user Keychain when tests pass an explicit temp license_path
        self.use_keychain = (license_path is None) if use_keychain is None else use_keychain
        self._now = now_fn or time.time

    def _api_base(self) -> str:
        env_url = os.environ.get("DECLUTTER_LICENSE_API_URL", "").strip()
        return (env_url or self.settings.api_base_url).rstrip("/")

    def load_record(self) -> LicenseRecord:
        if not self.license_path.exists():
            return LicenseRecord(device_id=derive_device_id(), device_name=derive_device_name())
        try:
            with self.license_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return LicenseRecord.from_dict(data)
        except Exception:
            return LicenseRecord(device_id=derive_device_id(), device_name=derive_device_name())

    def save_record(self, rec: LicenseRecord) -> Path:
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.license_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(rec.to_storage_dict(), f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.license_path)
        return self.license_path

    def _store_secret_key(self, rec: LicenseRecord, raw_key: str) -> None:
        if self.use_keychain:
            ok, _ = keychain_set(KEYCHAIN_LICENSE_SERVICE, raw_key)
            if ok:
                rec.inline_key = ""
                return
        rec.inline_key = raw_key

    def _read_secret_key(self, rec: LicenseRecord) -> str:
        if self.use_keychain:
            val = keychain_get(KEYCHAIN_LICENSE_SERVICE)
            if val:
                return val
        return rec.inline_key

    def _clear_secret_key(self, rec: LicenseRecord) -> None:
        if self.use_keychain:
            keychain_delete(KEYCHAIN_LICENSE_SERVICE)
        rec.inline_key = ""

    def _is_pro_effective(self, rec: LicenseRecord, now: float) -> bool:
        if rec.status not in ("active", "grace"):
            return False
        if rec.expires_at is not None and now > rec.expires_at:
            return False
        if rec.last_verified_at is not None:
            grace_sec = self.settings.offline_grace_days * 86400.0
            if (now - rec.last_verified_at) > grace_sec:
                return False
        return True

    def activate(
        self,
        license_key: str,
        *,
        transport: TransportFn | None = None,
    ) -> dict[str, Any]:
        cleaned = license_key.strip()
        if len(cleaned) < 8:
            return {"ok": False, "error": "Please enter a valid Paddle license key."}

        post = transport or _default_http_post
        device_id = derive_device_id()
        device_name = derive_device_name()
        url = f"{self._api_base()}/activate"
        payload = {
            "license_key": cleaned,
            "device_id": device_id,
            "device_name": device_name,
            "app_version": __version__,
            "vendor": "paddle",
        }
        try:
            code, raw_resp = post(url, payload)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        resp = _unwrap_paddle_payload(raw_resp)
        valid = bool(resp.get("valid") or resp.get("activated") or resp.get("status") == "active")
        if code >= 400 or not valid:
            err_msg = str(resp.get("error") or resp.get("detail") or resp.get("message") or f"Activation rejected (HTTP {code})")
            return {
                "ok": False,
                "error": err_msg,
                "manage_url": str(resp.get("manage_url") or self.settings.paddle_portal_url),
            }

        now = self._now()
        expires_raw = resp.get("expires_at")
        expires_at = float(expires_raw) if expires_raw is not None else None
        plan = str(resp.get("plan") or ("pro_annual" if expires_at else "pro_lifetime"))
        rec = LicenseRecord(
            status="active",
            plan=plan,
            provider="paddle",
            key_masked=mask_license_key(cleaned),
            key_sha256=hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
            activation_id=str(resp.get("activation_id") or resp.get("instance_id") or ""),
            device_id=device_id,
            device_name=device_name,
            customer_email=str(resp.get("customer_email") or ""),
            activated_at=now,
            last_verified_at=now,
            expires_at=expires_at,
            manage_url=str(resp.get("manage_url") or self.settings.paddle_portal_url),
            last_error="",
        )
        self._store_secret_key(rec, cleaned)
        self.save_record(rec)
        return {"ok": True, "license": rec.to_public_dict()}

    def validate(
        self,
        *,
        force_online: bool = False,
        transport: TransportFn | None = None,
    ) -> dict[str, Any]:
        rec = self.load_record()
        now = self._now()
        if rec.status == "free" or not rec.key_sha256:
            return {"ok": True, "license": rec.to_public_dict(), "refreshed": False}

        # Check expiration locally first
        if rec.expires_at is not None and now > rec.expires_at:
            rec.status = "expired"
            self.save_record(rec)
            return {"ok": True, "license": rec.to_public_dict(), "refreshed": False}

        # Refresh online at most once every 7 days unless forced
        needs_refresh = force_online or rec.last_verified_at is None or (now - rec.last_verified_at) >= (7 * 86400.0)
        if not needs_refresh:
            return {"ok": True, "license": rec.to_public_dict(), "refreshed": False}

        raw_key = self._read_secret_key(rec)
        post = transport or _default_http_post
        url = f"{self._api_base()}/validate"
        payload = {
            "license_key": raw_key,
            "key_sha256": rec.key_sha256,
            "activation_id": rec.activation_id,
            "device_id": rec.device_id or derive_device_id(),
            "app_version": __version__,
        }
        try:
            code, raw_resp = post(url, payload)
        except Exception as exc:
            grace_sec = self.settings.offline_grace_days * 86400.0
            if rec.last_verified_at is not None and (now - rec.last_verified_at) <= grace_sec:
                rec.status = "grace"
                rec.last_error = f"Offline grace active ({exc})"
                self.save_record(rec)
                return {"ok": True, "license": rec.to_public_dict(), "refreshed": False, "offline_grace": True}
            rec.status = "expired"
            rec.last_error = str(exc)
            self.save_record(rec)
            return {"ok": False, "license": rec.to_public_dict(), "error": str(exc)}

        resp = _unwrap_paddle_payload(raw_resp)
        server_status = str(resp.get("status", "")).lower()
        valid = bool(resp.get("valid") or server_status == "active")
        if code >= 400 or not valid:
            rec.status = "revoked" if server_status in ("revoked", "canceled", "cancelled", "disabled") else "expired"
            rec.last_error = str(resp.get("error") or resp.get("message") or f"License invalid ({server_status or code})")
            self.save_record(rec)
            return {"ok": False, "license": rec.to_public_dict(), "error": rec.last_error}

        rec.status = "active"
        rec.last_verified_at = now
        rec.last_error = ""
        if resp.get("expires_at") is not None:
            rec.expires_at = float(resp["expires_at"])
        if resp.get("plan"):
            rec.plan = str(resp["plan"])
        if resp.get("manage_url"):
            rec.manage_url = str(resp["manage_url"])
        self.save_record(rec)
        return {"ok": True, "license": rec.to_public_dict(), "refreshed": True}

    def deactivate(self, *, transport: TransportFn | None = None) -> dict[str, Any]:
        rec = self.load_record()
        raw_key = self._read_secret_key(rec)
        remote_deactivated = False
        if rec.status != "free" and (raw_key or rec.activation_id):
            post = transport or _default_http_post
            url = f"{self._api_base()}/deactivate"
            try:
                code, _ = post(
                    url,
                    {
                        "license_key": raw_key,
                        "activation_id": rec.activation_id,
                        "device_id": rec.device_id or derive_device_id(),
                    },
                )
                remote_deactivated = code < 400
            except Exception:
                remote_deactivated = False

        self._clear_secret_key(rec)
        reset = LicenseRecord(
            status="free",
            plan="free",
            provider="paddle",
            device_id=derive_device_id(),
            device_name=derive_device_name(),
        )
        self.save_record(reset)
        return {
            "ok": True,
            "remote_deactivated": remote_deactivated,
            "license": reset.to_public_dict(),
        }

    def entitlements(self, journal: Journal | None = None) -> dict[str, Any]:
        rec = self.load_record()
        now = self._now()
        is_pro = self._is_pro_effective(rec, now)
        used = journal.count_smart_rename_usage() if journal else 0
        limit = self.settings.free_smart_rename_limit
        remaining = None if is_pro else max(0, limit - used)

        return {
            "tier": "pro" if is_pro else "free",
            "is_pro": is_pro,
            "license": rec.to_public_dict(),
            "core_engine_unlimited": True,
            "smart_rename_unlimited": is_pro,
            "smart_rename_free_limit": limit,
            "smart_rename_used": used,
            "smart_rename_remaining": remaining,
            "can_apply_smart_rename": is_pro or (remaining is not None and remaining > 0),
            "billing_trust": {
                "mor": "Paddle",
                "statement_descriptor": "PADDLE.NET* DECLUTTERPRO",
                "refund_window_days": 14,
                "renewal_reminder_days": 5,
                "free_mode_never_expires": True,
                "manage_url": rec.manage_url or self.settings.paddle_portal_url,
                "checkout_annual_url": self.settings.paddle_checkout_annual_url,
                "checkout_lifetime_url": self.settings.paddle_checkout_lifetime_url,
                "pricing": {
                    "free": {"price_usd": 0, "billing": "forever"},
                    "pro_annual": {"price_usd": 29, "billing": "year"},
                    "pro_lifetime": {"price_usd": 49, "billing": "one-time"},
                },
            },
        }
