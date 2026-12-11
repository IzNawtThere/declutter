"""Native macOS integration: xattrs, Finder tags, native Trash, QuickLook, LaunchAgent."""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import LOGS_DIR

LAUNCH_AGENT_LABEL = "io.iznawtthere.declutter"
LAUNCH_AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"
APP_BUNDLE_CANDIDATES = [
    Path.home() / "Applications" / "Declutter Pro.app",
    Path("/Applications/Declutter Pro.app"),
    Path.home() / "Applications" / "Declutter.app",
    Path("/Applications/Declutter.app"),
]
APP_BUNDLE_PATH = next((p for p in APP_BUNDLE_CANDIDATES if p.exists()), APP_BUNDLE_CANDIDATES[2])
TRASH_HELPER_CANDIDATES = [
    *(p / "Contents" / "MacOS" / "declutter-trash" for p in APP_BUNDLE_CANDIDATES),
    Path(__file__).resolve().parent.parent / "bin" / "declutter-trash",
]

# Load libc for fast in-process macOS xattr operations (no subprocess spawning during scan!)
_libc: ctypes.CDLL | None = None
if sys.platform == "darwin":
    try:
        _libc = ctypes.CDLL(ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib")
        _libc.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
        _libc.listxattr.restype = ctypes.c_ssize_t
        _libc.getxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        _libc.getxattr.restype = ctypes.c_ssize_t
        _libc.setxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        _libc.setxattr.restype = ctypes.c_int
    except Exception:
        _libc = None

XATTR_NOFOLLOW = 0x0001


def list_xattrs(path: Path) -> list[str]:
    """Return extended attribute names on macOS without following symlinks."""
    if _libc is None:
        return []
    bpath = os.fsencode(str(path))
    size = _libc.listxattr(bpath, None, 0, XATTR_NOFOLLOW)
    if size <= 0:
        return []
    buf = ctypes.create_string_buffer(size)
    res = _libc.listxattr(bpath, buf, size, XATTR_NOFOLLOW)
    if res <= 0:
        return []
    raw = buf.raw[:res]
    return [item.decode("utf-8", errors="replace") for item in raw.split(b"\x00") if item]


def get_xattr(path: Path, name: str) -> bytes | None:
    """Read a single extended attribute value on macOS."""
    if _libc is None:
        return None
    bpath = os.fsencode(str(path))
    bname = name.encode("utf-8")
    size = _libc.getxattr(bpath, bname, None, 0, 0, XATTR_NOFOLLOW)
    if size <= 0:
        return None
    buf = ctypes.create_string_buffer(size)
    res = _libc.getxattr(bpath, bname, buf, size, 0, XATTR_NOFOLLOW)
    if res < 0:
        return None
    return buf.raw[:res]


def set_xattr(path: Path, name: str, value: bytes) -> bool:
    if _libc is None:
        return False
    bpath = os.fsencode(str(path))
    bname = name.encode("utf-8")
    res = _libc.setxattr(bpath, bname, value, len(value), 0, XATTR_NOFOLLOW)
    return res == 0


def read_macos_metadata(path: Path) -> dict[str, Any]:
    """Extract safe macOS Spotlight/Finder xattr signals (screen capture, tags, quarantine app)."""
    keys = list_xattrs(path)
    key_set = set(keys)
    info: dict[str, Any] = {
        "is_screen_capture": "com.apple.metadata:kMDItemIsScreenCapture" in key_set,
        "finder_tags": [],
        "quarantine_agent": None,
        "where_froms": [],
    }

    if "com.apple.metadata:_kMDItemUserTags" in key_set:
        raw_tags = get_xattr(path, "com.apple.metadata:_kMDItemUserTags")
        if raw_tags:
            try:
                parsed = plistlib.loads(raw_tags)
                if isinstance(parsed, list):
                    info["finder_tags"] = [str(t).split("\n", 1)[0] for t in parsed if t]
            except Exception:
                pass

    if "com.apple.quarantine" in key_set:
        raw_q = get_xattr(path, "com.apple.quarantine")
        if raw_q:
            try:
                parts = raw_q.decode("utf-8", errors="replace").split(";")
                if len(parts) >= 3 and parts[2]:
                    info["quarantine_agent"] = parts[2]
            except Exception:
                pass

    if "com.apple.metadata:kMDItemWhereFroms" in key_set:
        raw_wf = get_xattr(path, "com.apple.metadata:kMDItemWhereFroms")
        if raw_wf:
            try:
                parsed = plistlib.loads(raw_wf)
                if isinstance(parsed, list):
                    info["where_froms"] = [str(u)[:200] for u in parsed[:3] if u]
            except Exception:
                pass

    return info


_FINDER_TAG_COLORS = {
    "Gray": 1,
    "Green": 2,
    "Purple": 3,
    "Blue": 4,
    "Yellow": 5,
    "Red": 6,
    "Orange": 7,
}


def add_finder_tag(path: Path, tag_name: str) -> bool:
    """Append a macOS Finder tag to a file without overwriting existing tags."""
    if not tag_name or _libc is None:
        return False
    existing_raw = get_xattr(path, "com.apple.metadata:_kMDItemUserTags")
    tags: list[str] = []
    if existing_raw:
        try:
            parsed = plistlib.loads(existing_raw)
            if isinstance(parsed, list):
                tags = [str(t) for t in parsed]
        except Exception:
            tags = []

    existing_names = {t.split("\n", 1)[0].lower() for t in tags}
    if tag_name.lower() in existing_names:
        return True

    color_code = _FINDER_TAG_COLORS.get(tag_name)
    entry = f"{tag_name}\n{color_code}" if color_code else tag_name
    tags.append(entry)
    try:
        blob = plistlib.dumps(tags, fmt=plistlib.FMT_BINARY)
        return set_xattr(path, "com.apple.metadata:_kMDItemUserTags", blob)
    except Exception:
        return False


def find_trash_helper() -> Path | None:
    env_dir = os.environ.get("DECLUTTER_BUNDLE_MACOS", "").strip()
    if env_dir:
        bundled = Path(env_dir) / "declutter-trash"
        if bundled.exists() and os.access(bundled, os.X_OK):
            return bundled
    # Also resolve relative to Resources/app/declutter -> ../../MacOS/declutter-trash inside a relocated .app bundle
    pkg_bundle_macos = Path(__file__).resolve().parent.parent.parent.parent / "MacOS" / "declutter-trash"
    if pkg_bundle_macos.exists() and os.access(pkg_bundle_macos, os.X_OK):
        return pkg_bundle_macos
    for candidate in TRASH_HELPER_CANDIDATES:
        if candidate.exists() and os.access(candidate, os.X_OK):
            return candidate
    return None


def keychain_get(service: str, account: str = "declutter") -> str | None:
    """Read a secret from macOS Keychain via `security`. Returns None if absent or unavailable."""
    if sys.platform != "darwin":
        return None
    try:
        proc = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            val = proc.stdout.rstrip("\r\n")
            return val if val else None
    except Exception:
        pass
    return None


def keychain_set(service: str, value: str, account: str = "declutter") -> tuple[bool, str]:
    """Store or update a secret in macOS Keychain via `security`."""
    if sys.platform != "darwin":
        return False, "macOS Keychain is only available on macOS"
    try:
        proc = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", value],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            return True, ""
        return False, (proc.stderr or proc.stdout).strip() or "Keychain write failed"
    except Exception as exc:
        return False, str(exc)


def keychain_delete(service: str, account: str = "declutter") -> bool:
    """Remove a secret from macOS Keychain if present."""
    if sys.platform != "darwin":
        return False
    try:
        proc = subprocess.run(
            ["security", "delete-generic-password", "-s", service, "-a", account],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False


def get_hardware_uuid() -> str | None:
    """Return macOS IOPlatformUUID (used only locally to derive an anonymized SHA-256 device hash)."""
    if sys.platform != "darwin":
        return None
    try:
        proc = subprocess.run(
            ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if "IOPlatformUUID" in line and "=" in line:
                    raw = line.split("=", 1)[1].strip().strip('"')
                    if raw:
                        return raw
    except Exception:
        pass
    return None


def unique_path(dst: Path) -> Path:
    """Generate a collision-free destination path (never overwrites existing files)."""
    if not dst.exists() and not dst.is_symlink():
        return dst
    stem = dst.stem
    suffix = dst.suffix
    # Handle multi-part archive extensions like .tar.gz
    if dst.name.lower().endswith(".tar.gz"):
        stem = dst.name[:-7]
        suffix = dst.name[-7:]
    counter = 2
    while True:
        candidate = dst.with_name(f"{stem} ({counter}){suffix}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        counter += 1


def move_to_trash(path: Path, trash_dir_override: Path | None = None) -> tuple[bool, str | None, str | None]:
    """Safely move a file or folder to macOS Trash (preserving Put Back when native helper is available).

    Returns (ok, resulting_trash_path, error_message).
    NEVER permanently deletes files.
    """
    if not path.exists() and not path.is_symlink():
        return False, None, f"Path does not exist: {path}"

    # Test/isolated mode: move to a specified mock trash directory
    if trash_dir_override is not None:
        trash_dir_override.mkdir(parents=True, exist_ok=True)
        dst = unique_path(trash_dir_override / path.name)
        try:
            shutil.move(str(path), str(dst))
            return True, str(dst), None
        except OSError as exc:
            return False, None, str(exc)

    # 1. Preferred: Native Swift helper using FileManager.default.trashItem(at:resultingItemURL:)
    helper = find_trash_helper()
    if helper is not None:
        try:
            proc = subprocess.run(
                [str(helper), str(path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                payload = json.loads(proc.stdout.strip())
                if payload.get("ok"):
                    return True, payload.get("trashed_path"), None
                return False, None, payload.get("error", "Unknown error from declutter-trash")
        except Exception:
            pass

    # 2. Fallback: AppleScript Finder delete (preserves Put Back)
    if sys.platform == "darwin":
        escaped = str(path).replace("\\", "\\\\").replace('"', '\\"')
        script = (
            f'tell application "Finder" to set t to delete (POSIX file "{escaped}" as alias)\n'
            f'return POSIX path of (t as alias)'
        )
        try:
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0:
                trashed = proc.stdout.strip() or str(Path.home() / ".Trash" / path.name)
                return True, trashed.rstrip("/"), None
        except Exception:
            pass

    # 3. Last-resort safe fallback: collision-safe move into ~/.Trash
    trash_dir = Path.home() / ".Trash"
    try:
        trash_dir.mkdir(parents=True, exist_ok=True)
        dst = unique_path(trash_dir / path.name)
        shutil.move(str(path), str(dst))
        return True, str(dst), None
    except OSError as exc:
        return False, None, str(exc)


def is_file_in_use(path: Path) -> bool:
    """Check if a file is currently opened for writing by another process."""
    if sys.platform != "darwin" or not path.exists() or path.is_dir():
        return False
    try:
        proc = subprocess.run(
            ["lsof", "-F", "f", "--", str(path)],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return True
    except Exception:
        pass
    return False


def reveal_in_finder(path: str | Path) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    try:
        subprocess.run(["open", "-R", str(p)], check=False, timeout=5)
        return True
    except Exception:
        return False


def quick_look(path: str | Path) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    try:
        subprocess.Popen(
            ["qlmanage", "-p", str(p)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def send_notification(title: str, subtitle: str, message: str) -> None:
    if sys.platform != "darwin":
        return
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{esc(message)}" with title "{esc(title)}" subtitle "{esc(subtitle)}"'
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)
    except Exception:
        pass


def get_screenshot_location() -> str:
    """Read current macOS screenshot save location (defaults to ~/Desktop)."""
    try:
        proc = subprocess.run(
            ["defaults", "read", "com.apple.screencapture", "location"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return str(Path.home() / "Desktop")


def set_screenshot_location(target_dir: str | Path) -> tuple[bool, str]:
    """Configure macOS screencapture default folder and restart SystemUIServer."""
    target = Path(target_dir).expanduser().resolve()
    try:
        target.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["defaults", "write", "com.apple.screencapture", "location", str(target)],
            check=True,
            timeout=5,
        )
        subprocess.run(["killall", "SystemUIServer"], check=False, timeout=5)
        return True, str(target)
    except Exception as exc:
        return False, str(exc)


def launch_agent_status() -> dict[str, Any]:
    installed = LAUNCH_AGENT_PLIST.exists()
    loaded = False
    plist_data: dict[str, Any] = {}
    if installed:
        try:
            with LAUNCH_AGENT_PLIST.open("rb") as f:
                plist_data = plistlib.load(f)
        except Exception:
            pass
    try:
        uid = os.getuid()
        proc = subprocess.run(
            ["launchctl", "print", f"gui/{uid}/{LAUNCH_AGENT_LABEL}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        loaded = proc.returncode == 0
    except Exception:
        loaded = False

    return {
        "label": LAUNCH_AGENT_LABEL,
        "plist_path": str(LAUNCH_AGENT_PLIST),
        "installed": installed,
        "loaded": loaded,
        "interval_seconds": plist_data.get("StartInterval"),
        "watch_paths": plist_data.get("WatchPaths", []),
    }


def install_launch_agent(
    *,
    interval_minutes: int = 60,
    watch_paths: list[str] | None = None,
    mode: str = "dry_run",
) -> dict[str, Any]:
    """Install and load the macOS LaunchAgent plist for scheduled/triggered background runs."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENT_PLIST.parent.mkdir(parents=True, exist_ok=True)

    declutter_cli = Path.home() / ".local" / "bin" / "declutter"
    if declutter_cli.exists():
        program_args = [str(declutter_cli), "daemon", "run", "--mode", mode]
    else:
        project_root = Path(__file__).resolve().parent.parent
        program_args = [sys.executable, "-m", "declutter", "daemon", "run", "--mode", mode]

    plist: dict[str, Any] = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": program_args,
        "StartInterval": max(300, int(interval_minutes) * 60),
        "RunAtLoad": False,
        "ThrottleInterval": 60,
        "StandardOutPath": str(LOGS_DIR / "agent.stdout.log"),
        "StandardErrorPath": str(LOGS_DIR / "agent.stderr.log"),
        "EnvironmentVariables": {
            "PATH": f"{Path.home() / '.local' / 'bin'}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
        },
    }
    if watch_paths:
        plist["WatchPaths"] = watch_paths

    with LAUNCH_AGENT_PLIST.open("wb") as f:
        plistlib.dump(plist, f)

    uid = os.getuid()
    subprocess.run(
        ["launchctl", "bootout", f"gui/{uid}/{LAUNCH_AGENT_LABEL}"],
        capture_output=True,
        timeout=10,
    )
    time.sleep(0.2)
    boot = subprocess.run(
        ["launchctl", "bootstrap", f"gui/{uid}", str(LAUNCH_AGENT_PLIST)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    status = launch_agent_status()
    status["bootstrap_ok"] = boot.returncode == 0
    if boot.returncode != 0:
        status["bootstrap_error"] = boot.stderr.strip() or boot.stdout.strip()
    return status


def uninstall_launch_agent() -> dict[str, Any]:
    uid = os.getuid()
    subprocess.run(
        ["launchctl", "bootout", f"gui/{uid}/{LAUNCH_AGENT_LABEL}"],
        capture_output=True,
        timeout=10,
    )
    if LAUNCH_AGENT_PLIST.exists():
        LAUNCH_AGENT_PLIST.unlink()
    return launch_agent_status()
