"""Authentication, SAPISIDHASH signing, persistent browser profiles, and multi-account store.

SECURITY CONTRACT:
- Never log, return, or print raw cookie values (SAPISID, __Secure-1PAPISID,
  __Secure-3PAPISID, SID, etc.) or Authorization headers in tool outputs.
- Cookies are persisted privately at ~/.roshi-recorder-mcp/accounts/<slug>/cookies.json
  (0600 on POSIX) alongside an isolated persistent browser profile for silent headless refresh.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .crypto import decrypt_json_file, encrypt_json_file

RECORDER_ORIGIN = "https://recorder.google.com"
CANONICAL_DASHBOARD_URL = "https://roshi.recorder.local/"
AUTH_PREFS_FILENAME = "auth_preferences.json"
DEFAULT_API_KEY = "AIzaSyCqafaaFzCP07GzWUSRw0oXErxSlrEX2Ro"
DEFAULT_FIRST_PARTY_API = "https://pixelrecorder-pa.clients6.google.com"
DEFAULT_FILE_DOWNLOAD_URL = "https://pixelrecorder-pa.googleapis.com"
DEFAULT_CONFIG_DIR = Path.home() / ".roshi-recorder-mcp"

SAPISID_COOKIE_NAMES = ("SAPISID", "__Secure-3PAPISID", "__Secure-1PAPISID")


def slugify_account(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", name.strip().lower()).strip("_.")
    return slug or "default"


def _normalize_labels(labels: list[str] | tuple[str, ...] | None) -> list[str]:
    """Deduplicate and trim custom account labels (case-insensitive, preserving order)."""
    if not labels:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in labels:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def compute_sapisidhash(
    cookie_value: str,
    origin: str = RECORDER_ORIGIN,
    timestamp: int | None = None,
) -> str:
    """Compute `<timestamp>_<sha1(timestamp + ' ' + cookie_value + ' ' + origin)>`."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    payload = f"{ts} {cookie_value} {origin}".encode("utf-8")
    digest = hashlib.sha1(payload).hexdigest()
    return f"{ts}_{digest}"


def build_authorization_header(
    cookies: dict[str, str],
    origin: str = RECORDER_ORIGIN,
    timestamp: int | None = None,
) -> str:
    """Build Google's space-delimited SAPISIDHASH / SAPISID1PHASH / SAPISID3PHASH header."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    parts: list[str] = []
    base = cookies.get("SAPISID") or cookies.get("__Secure-3PAPISID")
    if base:
        parts.append(f"SAPISIDHASH {compute_sapisidhash(base, origin, ts)}")
    one_p = cookies.get("__Secure-1PAPISID")
    if one_p:
        parts.append(f"SAPISID1PHASH {compute_sapisidhash(one_p, origin, ts)}")
    three_p = cookies.get("__Secure-3PAPISID")
    if three_p:
        parts.append(f"SAPISID3PHASH {compute_sapisidhash(three_p, origin, ts)}")
    return " ".join(parts)


def parse_cookie_header_string(cookie_header: str) -> list[dict[str, Any]]:
    """Parse a standard HTTP `Cookie: a=b; c=d` header into cookie dicts for google.com."""
    out: list[dict[str, Any]] = []
    for chunk in cookie_header.split(";"):
        chunk = chunk.strip()
        if "=" not in chunk:
            continue
        name, val = chunk.split("=", 1)
        name = name.strip()
        val = val.strip()
        if not name:
            continue
        out.append(
            {
                "name": name,
                "value": val,
                "domain": ".google.com",
                "path": "/",
                "secure": True,
            }
        )
    return out


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _browser_specs_for_platform() -> list[dict[str, Any]]:
    """Canonical installed-browser detection table across Windows, macOS, and Linux (Chrome-first)."""
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    if sys.platform == "win32":
        return [
            {
                "id": "chrome",
                "name": "Google Chrome",
                "playwright_channel": "chrome",
                "is_chromium": True,
                "paths": [
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                    str(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe"),
                ],
                "bins": ["chrome", "google-chrome"],
            },
            {
                "id": "brave",
                "name": "Brave",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": [
                    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
                    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
                    str(Path(local_app) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
                ],
                "bins": ["brave", "brave-browser"],
            },
            {
                "id": "msedge",
                "name": "Microsoft Edge",
                "playwright_channel": "msedge",
                "is_chromium": True,
                "paths": [
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                    str(Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                ],
                "bins": ["msedge", "microsoft-edge"],
            },
            {
                "id": "vivaldi",
                "name": "Vivaldi",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": [
                    str(Path(local_app) / "Vivaldi" / "Application" / "vivaldi.exe"),
                    r"C:\Program Files\Vivaldi\Application\vivaldi.exe",
                ],
                "bins": ["vivaldi"],
            },
            {
                "id": "opera",
                "name": "Opera",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": [
                    str(Path(local_app) / "Programs" / "Opera" / "opera.exe"),
                    str(Path(local_app) / "Programs" / "Opera GX" / "opera.exe"),
                ],
                "bins": ["opera"],
            },
            {
                "id": "chromium",
                "name": "Chromium",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": [
                    str(Path(local_app) / "Chromium" / "Application" / "chrome.exe"),
                ],
                "bins": ["chromium", "chromium-browser"],
            },
            {
                "id": "firefox",
                "name": "Mozilla Firefox",
                "playwright_channel": None,
                "is_chromium": False,
                "paths": [
                    r"C:\Program Files\Mozilla Firefox\firefox.exe",
                    r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
                    str(Path(local_app) / "Mozilla Firefox" / "firefox.exe"),
                ],
                "bins": ["firefox"],
            },
        ]
    if sys.platform == "darwin":
        return [
            {
                "id": "chrome",
                "name": "Google Chrome",
                "playwright_channel": "chrome",
                "is_chromium": True,
                "paths": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
                "bins": ["google-chrome", "chrome"],
            },
            {
                "id": "brave",
                "name": "Brave",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"],
                "bins": ["brave-browser", "brave"],
            },
            {
                "id": "msedge",
                "name": "Microsoft Edge",
                "playwright_channel": "msedge",
                "is_chromium": True,
                "paths": ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
                "bins": ["microsoft-edge", "msedge"],
            },
            {
                "id": "vivaldi",
                "name": "Vivaldi",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": ["/Applications/Vivaldi.app/Contents/MacOS/Vivaldi"],
                "bins": ["vivaldi"],
            },
            {
                "id": "opera",
                "name": "Opera",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": ["/Applications/Opera.app/Contents/MacOS/Opera"],
                "bins": ["opera"],
            },
            {
                "id": "chromium",
                "name": "Chromium",
                "playwright_channel": None,
                "is_chromium": True,
                "paths": ["/Applications/Chromium.app/Contents/MacOS/Chromium"],
                "bins": ["chromium"],
            },
            {
                "id": "firefox",
                "name": "Mozilla Firefox",
                "playwright_channel": None,
                "is_chromium": False,
                "paths": ["/Applications/Firefox.app/Contents/MacOS/firefox"],
                "bins": ["firefox"],
            },
            {
                "id": "safari",
                "name": "Safari",
                "playwright_channel": None,
                "is_chromium": False,
                "paths": ["/Applications/Safari.app/Contents/MacOS/Safari"],
                "bins": [],
            },
        ]
    return [
        {
            "id": "chrome",
            "name": "Google Chrome",
            "playwright_channel": "chrome",
            "is_chromium": True,
            "paths": ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"],
            "bins": ["google-chrome", "google-chrome-stable", "chrome"],
        },
        {
            "id": "brave",
            "name": "Brave",
            "playwright_channel": None,
            "is_chromium": True,
            "paths": ["/usr/bin/brave-browser", "/usr/bin/brave"],
            "bins": ["brave-browser", "brave"],
        },
        {
            "id": "msedge",
            "name": "Microsoft Edge",
            "playwright_channel": "msedge",
            "is_chromium": True,
            "paths": ["/usr/bin/microsoft-edge", "/usr/bin/microsoft-edge-stable"],
            "bins": ["microsoft-edge", "microsoft-edge-stable", "msedge"],
        },
        {
            "id": "vivaldi",
            "name": "Vivaldi",
            "playwright_channel": None,
            "is_chromium": True,
            "paths": ["/usr/bin/vivaldi", "/usr/bin/vivaldi-stable"],
            "bins": ["vivaldi", "vivaldi-stable"],
        },
        {
            "id": "opera",
            "name": "Opera",
            "playwright_channel": None,
            "is_chromium": True,
            "paths": ["/usr/bin/opera"],
            "bins": ["opera"],
        },
        {
            "id": "chromium",
            "name": "Chromium",
            "playwright_channel": None,
            "is_chromium": True,
            "paths": ["/usr/bin/chromium", "/usr/bin/chromium-browser"],
            "bins": ["chromium", "chromium-browser"],
        },
        {
            "id": "firefox",
            "name": "Mozilla Firefox",
            "playwright_channel": None,
            "is_chromium": False,
            "paths": ["/usr/bin/firefox"],
            "bins": ["firefox"],
        },
    ]


def _discover_windows_registry_browsers() -> list[dict[str, Any]]:
    """Discover registered Windows browsers via StartMenuInternet (excluding legacy IE)."""
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []

    discovered: list[dict[str, Any]] = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            base = winreg.OpenKey(root, r"SOFTWARE\Clients\StartMenuInternet")
        except OSError:
            continue
        with base:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(base, idx)
                    idx += 1
                except OSError:
                    break
                if sub_name.upper() == "IEXPLORE.EXE":
                    continue
                try:
                    with winreg.OpenKey(base, sub_name) as sk:
                        try:
                            display_name = str(winreg.QueryValue(sk, None) or sub_name).strip()
                        except OSError:
                            display_name = sub_name
                    with winreg.OpenKey(base, rf"{sub_name}\shell\open\command") as ck:
                        raw_cmd = str(winreg.QueryValue(ck, None) or "").strip()
                except OSError:
                    continue
                if not raw_cmd:
                    continue
                if raw_cmd.startswith('"') and '"' in raw_cmd[1:]:
                    exe_path = raw_cmd[1 : raw_cmd.index('"', 1)]
                else:
                    exe_path = raw_cmd.split()[0]
                if not exe_path or not Path(exe_path).is_file():
                    continue
                low_exe = exe_path.lower()
                if low_exe.endswith("iexplore.exe"):
                    continue
                low_name = f"{display_name} {Path(exe_path).stem}".lower()
                is_chromium = (
                    any(
                        tok in low_name
                        for tok in ("chrome", "edge", "brave", "vivaldi", "opera", "chromium", "arc", "thorium")
                    )
                    and "firefox" not in low_name
                )
                if "chrome" in low_name and "chromium" not in low_name:
                    bid, ch = "chrome", "chrome"
                elif "edge" in low_name:
                    bid, ch = "msedge", "msedge"
                elif "brave" in low_name:
                    bid, ch = "brave", None
                elif "vivaldi" in low_name:
                    bid, ch = "vivaldi", None
                elif "opera" in low_name:
                    bid, ch = "opera", None
                elif "firefox" in low_name or "waterfox" in low_name or "librewolf" in low_name:
                    bid, ch = slugify_account(display_name), None
                    is_chromium = False
                else:
                    bid, ch = slugify_account(display_name), None
                discovered.append(
                    {
                        "id": bid,
                        "name": display_name or bid,
                        "executable_path": str(Path(exe_path)),
                        "playwright_channel": ch,
                        "is_chromium": is_chromium,
                        "supports_web_session": is_chromium,
                        "supports_app_window": is_chromium,
                        "source": "windows_registry",
                    }
                )
    return discovered


def _browser_user_data_dirs(browser_id: str) -> list[Path]:
    """Return standard OS user-data directories where Chromium writes `DevToolsActivePort`."""
    bid = (browser_id or "").strip().lower()
    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        mapping = {
            "chrome": [local_app / "Google" / "Chrome" / "User Data"],
            "msedge": [local_app / "Microsoft" / "Edge" / "User Data"],
            "brave": [local_app / "BraveSoftware" / "Brave-Browser" / "User Data"],
            "vivaldi": [local_app / "Vivaldi" / "User Data"],
            "opera": [
                Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
                / "Opera Software"
                / "Opera Stable",
            ],
            "chromium": [local_app / "Chromium" / "User Data"],
        }
        return mapping.get(bid, [])
    if sys.platform == "darwin":
        app_sup = Path.home() / "Library" / "Application Support"
        mapping = {
            "chrome": [app_sup / "Google" / "Chrome"],
            "msedge": [app_sup / "Microsoft Edge"],
            "brave": [app_sup / "BraveSoftware" / "Brave-Browser"],
            "vivaldi": [app_sup / "Vivaldi"],
            "chromium": [app_sup / "Chromium"],
        }
        return mapping.get(bid, [])
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    mapping = {
        "chrome": [cfg / "google-chrome"],
        "msedge": [cfg / "microsoft-edge"],
        "brave": [cfg / "BraveSoftware" / "Brave-Browser"],
        "vivaldi": [cfg / "vivaldi"],
        "chromium": [cfg / "chromium"],
    }
    return mapping.get(bid, [])


def detect_live_browser_cdp(browser_id: str) -> dict[str, Any] | None:
    """Detect an active user-consented `DevToolsActivePort` (verifies loopback TCP liveness).

    SECURITY: Never expose `ws_url` or `ws_path` in public API responses, UI, or logs.
    """
    for udir in _browser_user_data_dirs(browser_id):
        port_file = udir / "DevToolsActivePort"
        if not port_file.is_file():
            continue
        try:
            lines = [
                ln.strip()
                for ln in port_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                if ln.strip()
            ]
            if len(lines) < 2:
                continue
            port = int(lines[0])
            ws_path = lines[1]
            if not (1 <= port <= 65535) or not ws_path.startswith("/"):
                continue
            with socket.create_connection(("127.0.0.1", port), timeout=0.35):
                pass
            return {
                "browser_id": browser_id,
                "port": port,
                "ws_url": f"ws://127.0.0.1:{port}{ws_path}",
                "source": "devtools_active_port",
            }
        except (OSError, ValueError):
            continue
    return None


def _has_devtools_port_file(browser_id: str) -> bool:
    return any((udir / "DevToolsActivePort").is_file() for udir in _browser_user_data_dirs(browser_id))


def get_remote_debugging_url(browser_id: str) -> str:
    """Return the browser-accurate remote debugging settings URL (`edge://` for Edge, `chrome://` otherwise)."""
    bid = (browser_id or "").strip().lower()
    if bid == "msedge":
        return "edge://inspect/#remote-debugging"
    return "chrome://inspect/#remote-debugging"


def _resolve_prefs_state_dir(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser()
    env_dir = (
        os.environ.get("RECORDER_MCP_CONFIG_DIR")
        or os.environ.get("ROSHI_RECORDER_STATE_DIR")
        or ""
    ).strip()
    return Path(env_dir).expanduser() if env_dir else DEFAULT_CONFIG_DIR


def load_auth_preferences(state_dir: Path | str | None = None) -> dict[str, Any]:
    path = _resolve_prefs_state_dir(state_dir) / AUTH_PREFS_FILENAME
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def get_preferred_browser(state_dir: Path | str | None = None) -> str | None:
    val = str(load_auth_preferences(state_dir).get("preferred_browser") or "").strip()
    return val or None


def detect_installed_browsers() -> list[dict[str, Any]]:
    """Detect all installed system browsers (Chrome-first) with safe live_attach_ready flags."""
    found: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_exes: set[str] = set()

    for spec in _browser_specs_for_platform():
        exe_found: str | None = None
        src = "known_path"
        for p in spec["paths"]:
            if Path(p).is_file():
                exe_found = p
                break
        if not exe_found:
            for b in spec["bins"]:
                w = shutil.which(b)
                if w:
                    exe_found = w
                    src = "path"
                    break
        if exe_found:
            norm_exe = os.path.normcase(str(Path(exe_found)))
            if spec["id"] in seen_ids or norm_exe in seen_exes:
                continue
            seen_ids.add(spec["id"])
            seen_exes.add(norm_exe)
            is_chromium = bool(spec["is_chromium"])
            found.append(
                {
                    "id": spec["id"],
                    "name": spec["name"],
                    "executable_path": str(exe_found),
                    "playwright_channel": spec["playwright_channel"],
                    "is_chromium": is_chromium,
                    "supports_web_session": is_chromium,
                    "supports_app_window": is_chromium,
                    "live_attach_ready": bool(is_chromium and detect_live_browser_cdp(spec["id"])),
                    "remote_debugging_url": get_remote_debugging_url(spec["id"]) if is_chromium else "",
                    "source": src,
                }
            )

    for reg_entry in _discover_windows_registry_browsers():
        norm_exe = os.path.normcase(str(Path(reg_entry["executable_path"])))
        if reg_entry["id"] in seen_ids or norm_exe in seen_exes:
            continue
        seen_ids.add(reg_entry["id"])
        seen_exes.add(norm_exe)
        reg_entry["live_attach_ready"] = bool(
            reg_entry.get("is_chromium") and detect_live_browser_cdp(str(reg_entry["id"]))
        )
        reg_entry["remote_debugging_url"] = (
            get_remote_debugging_url(str(reg_entry["id"])) if reg_entry.get("is_chromium") else ""
        )
        found.append(reg_entry)

    return found


def _match_browser_entry(browser: str, installed: list[dict[str, Any]]) -> dict[str, Any] | None:
    raw = browser.strip()
    low = raw.lower()
    aliases = {
        "google chrome": "chrome",
        "google-chrome": "chrome",
        "edge": "msedge",
        "microsoft edge": "msedge",
        "microsoft-edge": "msedge",
        "brave browser": "brave",
        "brave-browser": "brave",
        "mozilla firefox": "firefox",
    }
    target_id = aliases.get(low, low)
    for b in installed:
        if b["id"].lower() == target_id or b["name"].lower() == low:
            return dict(b)
    cand_path = Path(raw).expanduser()
    if cand_path.is_file():
        stem = cand_path.stem.lower()
        is_chromium = any(k in stem for k in ("chrome", "edge", "msedge", "brave", "vivaldi", "opera", "chromium"))
        ch = "chrome" if stem == "chrome" else ("msedge" if stem == "msedge" else None)
        return {
            "id": str(cand_path),
            "name": cand_path.name,
            "executable_path": str(cand_path),
            "playwright_channel": ch,
            "is_chromium": is_chromium,
            "supports_web_session": is_chromium,
            "supports_app_window": is_chromium,
            "live_attach_ready": False,
            "remote_debugging_url": get_remote_debugging_url(ch or "chrome") if is_chromium else "",
            "source": "custom_path",
        }
    return None


def resolve_browser_choice(
    browser: str | None = None,
    *,
    state_dir: Path | str | None = None,
    require_chromium: bool = False,
) -> dict[str, Any]:
    """Resolve an explicit or saved browser preference into a concrete installed browser descriptor."""
    installed = detect_installed_browsers()
    explicit = (browser or "").strip()
    saved = get_preferred_browser(state_dir) if not explicit else None
    requested = explicit or saved or ""

    if requested.lower() in ("", "auto", "system"):
        pool = [b for b in installed if b.get("is_chromium")] if require_chromium else installed
        if pool:
            return dict(pool[0])
        return {
            "id": "playwright-chromium" if require_chromium else "system",
            "name": "Playwright Chromium" if require_chromium else "System Default Browser",
            "executable_path": None,
            "playwright_channel": None,
            "is_chromium": require_chromium,
            "supports_web_session": require_chromium,
            "supports_app_window": False,
            "live_attach_ready": False,
            "remote_debugging_url": "chrome://inspect/#remote-debugging" if require_chromium else "",
            "source": "fallback",
        }

    matched = _match_browser_entry(requested, installed)
    if matched is None:
        if explicit:
            avail = ", ".join(f"{b['id']} ({b['name']})" for b in installed) or "none detected"
            raise ValueError(
                f"Requested browser {explicit!r} was not found on this system. Available browsers: {avail}."
            )
        return resolve_browser_choice(None, state_dir=state_dir, require_chromium=require_chromium)

    if require_chromium and not matched.get("is_chromium"):
        if explicit:
            chromiums = ", ".join(b["name"] for b in installed if b.get("is_chromium")) or "Chrome/Edge/Brave"
            raise ValueError(
                f"{matched['name']} does not support Chromium Web Session capture. "
                f"Pick a Chromium browser ({chromiums}) to sign into Google Recorder."
            )
        chromiums = [b for b in installed if b.get("is_chromium")]
        if chromiums:
            return dict(chromiums[0])
    return matched


def set_preferred_browser(
    browser: str | None,
    *,
    state_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Persist the user's preferred sign-in browser in `<state_dir>/auth_preferences.json`."""
    sdir = _resolve_prefs_state_dir(state_dir)
    path = sdir / AUTH_PREFS_FILENAME
    prefs = load_auth_preferences(sdir)
    cleaned = (browser or "").strip()
    if not cleaned or cleaned.lower() == "auto":
        prefs.pop("preferred_browser", None)
        resolved = resolve_browser_choice(None, state_dir=sdir, require_chromium=True)
    else:
        resolved = resolve_browser_choice(cleaned, state_dir=sdir, require_chromium=False)
        prefs["preferred_browser"] = resolved["id"]
    prefs["updated_at"] = _now_iso()
    _atomic_write_json(path, prefs)
    return {
        "preferred_browser": prefs.get("preferred_browser"),
        "effective_browser": resolved,
        "browsers": detect_installed_browsers(),
    }


def open_url_in_browser(
    url: str,
    *,
    browser: str | None = None,
    state_dir: Path | str | None = None,
    profile_directory: str | None = None,
    account_hint: str | None = None,
    mcp_id: str = "roshi-recorder-mcp",
) -> dict[str, Any]:
    """Open a URL directly in the resolved `--profile-directory` of the user's chosen system browser (zero custom flags)."""
    from .browser_profiles import (
        is_isolated_windows_desktop,
        resolve_profile_for_account,
        try_delegate_open_via_server_manager,
    )

    chosen = resolve_browser_choice(browser, state_dir=state_dir, require_chromium=False)
    bid = str(chosen.get("id") or "chrome").lower()
    resolved = resolve_profile_for_account(
        account_hint=account_hint,
        profile_directory=profile_directory,
        browser_id=bid,
        mcp_id=mcp_id,
    )
    target_profile = resolved.get("profile_directory")

    if is_isolated_windows_desktop():
        delegated = try_delegate_open_via_server_manager(
            url,
            browser_id=bid,
            profile_directory=target_profile,
            account_hint=account_hint,
            mcp_id=mcp_id,
        )
        if delegated is not None:
            return {"opened": True, "browser": chosen, "profile_directory": target_profile, "delegated": True}

    exe = chosen.get("executable_path")
    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        popen_kwargs["start_new_session"] = True

    if exe and Path(exe).is_file():
        cmd = [exe]
        if target_profile and chosen.get("is_chromium", True):
            cmd.append(f"--profile-directory={target_profile}")
        cmd.append(url)
        try:
            subprocess.Popen(cmd, **popen_kwargs)
            return {"opened": True, "browser": chosen, "profile_directory": target_profile}
        except OSError:
            pass

    if sys.platform == "darwin" and chosen.get("id") not in ("system", "fallback"):
        mac_app_names = {
            "chrome": "Google Chrome",
            "msedge": "Microsoft Edge",
            "brave": "Brave Browser",
            "firefox": "Firefox",
            "safari": "Safari",
            "vivaldi": "Vivaldi",
            "opera": "Opera",
            "chromium": "Chromium",
        }
        app_name = mac_app_names.get(bid, str(chosen.get("name") or ""))
        if app_name:
            try:
                mac_cmd = ["open", "-a", app_name]
                if target_profile and chosen.get("is_chromium", True):
                    mac_cmd += ["--args", f"--profile-directory={target_profile}", url]
                else:
                    mac_cmd.append(url)
                subprocess.Popen(mac_cmd, **popen_kwargs)
                return {"opened": True, "browser": chosen, "profile_directory": target_profile}
            except OSError:
                pass

    webbrowser.open(url)
    return {"opened": True, "browser": chosen, "profile_directory": target_profile}


def _wake_live_browser_for_cdp(
    browser_id: str,
    *,
    wake_url: str = f"{RECORDER_ORIGIN}/",
    state_dir: Path | str | None = None,
    wait_seconds: float = 8.0,
    profile_directory: str | None = None,
    account_hint: str | None = None,
) -> dict[str, Any] | None:
    """Wake or open the user's real browser directly into the resolved `--profile-directory` and target URL.

    Never gets stuck when the browser is closed (even if no `DevToolsActivePort` file exists yet).
    """
    live = detect_live_browser_cdp(browser_id)
    if live is not None:
        return live
    open_url_in_browser(
        wake_url,
        browser=browser_id,
        state_dir=state_dir,
        profile_directory=profile_directory,
        account_hint=account_hint,
    )
    deadline = time.time() + max(2.0, float(wait_seconds))
    while time.time() < deadline:
        live = detect_live_browser_cdp(browser_id)
        if live is not None:
            return live
        time.sleep(0.4)
    return None


def open_remote_debugging_setup(
    browser: str | None = None,
    *,
    state_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Open the browser's built-in remote debugging settings page (`chrome://` or `edge://`)."""
    chosen = resolve_browser_choice(browser, state_dir=state_dir, require_chromium=True)
    bid = str(chosen.get("id") or "chrome")
    bname = str(chosen.get("name") or "Google Chrome")
    inspect_url = get_remote_debugging_url(bid)
    already_ready = bool(detect_live_browser_cdp(bid))
    opened = False
    if not already_ready:
        open_res = open_url_in_browser(inspect_url, browser=bid, state_dir=state_dir)
        opened = bool(open_res.get("opened"))
    return {
        "status": "already_ready" if already_ready else "opened_setup_page",
        "live_attach_ready": already_ready,
        "opened_in_browser": opened,
        "browser": bid,
        "browser_name": bname,
        "inspect_url": inspect_url,
        "instructions": [
            f"1. In the {bname} tab that just opened ({inspect_url}), check 'Allow remote debugging for this browser instance'.",
            f"2. Return to Roshi's Recorder Dashboard — it detects {bname} automatically within 2 seconds.",
            f"3. Click 'Sign In in Live {bname}' and click 'Allow' when {bname} prompts; recorder.google.com opens in your already signed-in profile with zero password typing.",
        ],
    }


def detect_system_browser_channel(
    browser: str | None = None,
    *,
    state_dir: Path | str | None = None,
) -> tuple[str | None, str | None]:
    """Detect preferred installed Chromium browser channel/path so Playwright doesn't require a huge download."""
    try:
        chosen = resolve_browser_choice(browser, state_dir=state_dir, require_chromium=True)
        return chosen.get("playwright_channel"), chosen.get("executable_path")
    except ValueError:
        return None, None


@dataclass
class AccountProfile:
    alias: str
    email: str = ""
    authuser: int = 0
    api_key: str = DEFAULT_API_KEY
    first_party_api_url: str = DEFAULT_FIRST_PARTY_API
    file_download_url: str = DEFAULT_FILE_DOWNLOAD_URL
    profile_dir: str = ""
    cookies_file: str = ""
    last_verified_at: str = ""
    last_sync_at: str = ""
    labels: list[str] = field(default_factory=list)
    is_default: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def safe_dict(self, *, is_default: bool | None = None) -> dict[str, Any]:
        """Return metadata safe to display to agents/users (zero credentials)."""
        cookies_path = Path(self.cookies_file) if self.cookies_file else None
        acct_dir = Path(self.profile_dir).parent if self.profile_dir else None
        has_avatar = bool(
            acct_dir
            and any((acct_dir / f"avatar{ext}").is_file() for ext in (".jpg", ".jpeg", ".png", ".webp"))
        )
        return {
            "alias": self.alias,
            "email": self.email,
            "authuser": self.authuser,
            "labels": list(self.labels),
            "is_default": self.is_default if is_default is None else bool(is_default),
            "first_party_api_url": self.first_party_api_url,
            "has_cookies": bool(cookies_path and cookies_path.exists()),
            "has_browser_profile": bool(self.profile_dir and Path(self.profile_dir).exists()),
            "has_avatar": has_avatar,
            "last_verified_at": self.last_verified_at,
            "last_sync_at": self.last_sync_at,
        }


_ALIAS_EMAIL_RE = re.compile(r"^([A-Za-z0-9.+-]+)_([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)$")


def expected_email_for_profile(
    profile: AccountProfile | None = None,
    *,
    alias: str | None = None,
) -> str:
    """Return the canonical expected email for an account profile or alias, if determinable.

    Priority:
    1. Explicit `profile.extra['expected_email']` (immutable identity anchor)
    2. Email encoded directly in `alias` / `profile.alias` (e.g. `user_gmail.com` -> `user@gmail.com`)
    3. `profile.email`
    """
    if profile is not None and isinstance(profile.extra, dict):
        anchored = str(profile.extra.get("expected_email") or "").strip().lower()
        if "@" in anchored:
            return anchored
    for cand in (alias, profile.alias if profile is not None else ""):
        raw = str(cand or "").strip()
        if not raw:
            continue
        if "@" in raw and "." in raw.split("@", 1)[1]:
            return raw.lower()
        m = _ALIAS_EMAIL_RE.match(raw)
        if m:
            return f"{m.group(1)}@{m.group(2)}".lower()
    if profile is not None and profile.email and "@" in profile.email:
        return profile.email.strip().lower()
    return ""


def is_account_email_mismatch(
    profile: AccountProfile | None,
    actual_email: str | None,
    *,
    alias: str | None = None,
) -> bool:
    """Return True if `actual_email` belongs to a different Google account than expected."""
    expected = expected_email_for_profile(profile, alias=alias)
    actual = str(actual_email or "").strip().lower()
    if not expected or not actual:
        return False
    return expected != actual


def _resolve_chrome_profile_for_email(expected_email: str, saved_chrome_prof: str = "") -> str:
    """Resolve the Chrome profile directory matching `expected_email` via Chrome Local State, falling back to `saved_chrome_prof`."""
    exp = str(expected_email or "").strip().lower()
    if exp:
        ls_candidates: list[Path] = []
        if os.name == "nt":
            la = os.environ.get("LOCALAPPDATA") or ""
            if la:
                ls_candidates.append(Path(la) / "Google" / "Chrome" / "User Data" / "Local State")
        elif sys.platform == "darwin":
            ls_candidates.append(Path.home() / "Library" / "Application Support" / "Google" / "Chrome" / "Local State")
        else:
            ls_candidates.append(Path.home() / ".config" / "google-chrome" / "Local State")
        for ls_path in ls_candidates:
            if not ls_path.is_file():
                continue
            try:
                data = json.loads(ls_path.read_text(encoding="utf-8"))
                cache = (data.get("profile") or {}).get("info_cache") or {}
                for pdir, info in cache.items():
                    if not isinstance(info, dict):
                        continue
                    uname = str(info.get("user_name") or "").strip().lower()
                    if uname == exp:
                        return str(pdir)
            except Exception:
                continue
    return str(saved_chrome_prof or "").strip()


def _probe_matching_authuser(
    cookies: list[dict[str, Any]] | dict[str, str],
    *,
    expected_email: str = "",
    preferred_authuser: int = 0,
    timeout: float = 15.0,
) -> tuple[dict[str, Any] | None, int]:
    """Probe `fetch_client_config`, scanning Google multi-login `authuser=0..7` if needed to match `expected_email`.

    Returns `(cfg, matched_authuser)` or `(None, preferred_authuser)` if no matching account is signed in.
    """
    exp = str(expected_email or "").strip().lower()
    pref = int(preferred_authuser or 0)
    try:
        cfg = fetch_client_config(cookies, authuser=pref, timeout=timeout)
        got = str(cfg.get("email") or "").strip().lower()
        if got and (not exp or got == exp):
            return cfg, pref
    except Exception:
        cfg = None

    if not exp:
        return (cfg if (isinstance(cfg, dict) and cfg.get("email")) else None), pref

    # Scan other Google multi-login authuser slots inside the same browser profile!
    for candidate_au in range(8):
        if candidate_au == pref:
            continue
        try:
            cand_cfg = fetch_client_config(cookies, authuser=candidate_au, timeout=min(timeout, 8.0))
            got = str(cand_cfg.get("email") or "").strip().lower()
            if got == exp:
                return cand_cfg, candidate_au
        except Exception:
            continue
    return None, pref


class AccountStore:
    """Manages one or more Google Recorder account profiles & cookies."""

    def __init__(self, config_dir: Path | str | None = None) -> None:
        env_dir = os.environ.get("RECORDER_MCP_CONFIG_DIR")
        self.config_dir = Path(config_dir) if config_dir else (Path(env_dir) if env_dir else DEFAULT_CONFIG_DIR)
        self.accounts_file = self.config_dir / "accounts.json"
        self.accounts_dir = self.config_dir / "accounts"

    def _load_raw(self) -> dict[str, Any]:
        if self.accounts_file.exists():
            try:
                data = json.loads(self.accounts_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {"default_account": None, "accounts": {}}

    def _save_raw(self, data: dict[str, Any]) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.accounts_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.accounts_file)
        if os.name != "nt":
            try:
                os.chmod(self.accounts_file, 0o600)
            except OSError:
                pass

    def _resolve_default_alias(self, raw: dict[str, Any]) -> str | None:
        accounts = raw.get("accounts", {})
        default = raw.get("default_account")
        if default and default in accounts:
            return str(default)
        keys = list(accounts.keys())
        return keys[0] if keys else None

    def list_accounts(self) -> list[AccountProfile]:
        raw = self._load_raw()
        default_alias = self._resolve_default_alias(raw)
        out: list[AccountProfile] = []
        for alias, info in raw.get("accounts", {}).items():
            if not isinstance(info, dict):
                continue
            out.append(self._from_dict(alias, info, default_alias=default_alias))
        return out

    def get_default_alias(self) -> str | None:
        return self._resolve_default_alias(self._load_raw())

    def get_account(self, account: str | None = None) -> AccountProfile:
        raw = self._load_raw()
        accounts = raw.get("accounts", {})
        if not accounts:
            raise LookupError(
                "No Google Recorder accounts are connected yet. Call `connect_account(...)` "
                "or run `roshi-recorder-cli auth login` to sign in once."
            )
        default_alias = self._resolve_default_alias(raw)
        explicit = account.strip() if account else ""
        env_target = (
            (os.environ.get("ROSHI_ACCOUNT") or "").strip()
            or (os.environ.get("AGY_ACCOUNT") or "").strip()
        )
        target = explicit or env_target or default_alias
        if not target:
            raise LookupError("No default Google Recorder account configured.")
        # Match by alias or email (case-insensitive)
        low = target.lower()
        for alias, info in accounts.items():
            if not isinstance(info, dict):
                continue
            if alias.lower() == low or str(info.get("email", "")).lower() == low:
                return self._from_dict(alias, info, default_alias=default_alias)
        # Match by slugified alias
        slug = slugify_account(target)
        if slug in accounts and isinstance(accounts[slug], dict):
            return self._from_dict(slug, accounts[slug], default_alias=default_alias)
        # Match by custom label (case-insensitive)
        for alias, info in accounts.items():
            if not isinstance(info, dict):
                continue
            labels = _normalize_labels(info.get("labels"))
            if any(lbl.lower() == low for lbl in labels):
                return self._from_dict(alias, info, default_alias=default_alias)
        available = [
            f"{a} ({i.get('email', '')}" + (f", labels={i.get('labels')}" if i.get("labels") else "") + ")"
            for a, i in accounts.items()
            if isinstance(i, dict)
        ]
        raise LookupError(f"Unknown account {target!r}. Connected accounts: {available}")

    def add_label(self, account: str, label: str) -> AccountProfile:
        """Attach a custom label (e.g. 'personal', 'work', 'field') to an account."""
        cleaned = label.strip()
        if not cleaned:
            raise ValueError("Label must be a non-empty string.")
        profile = self.get_account(account)
        raw = self._load_raw()
        info = raw.get("accounts", {}).get(profile.alias)
        if not isinstance(info, dict):
            raise LookupError(f"Unknown account {account!r}.")
        labels = _normalize_labels(list(info.get("labels", [])) + [cleaned])
        info["labels"] = labels
        self._save_raw(raw)
        return self._from_dict(profile.alias, info, default_alias=self._resolve_default_alias(raw))

    def remove_label(self, account: str, label: str) -> AccountProfile:
        """Remove a custom label (case-insensitive) from an account."""
        cleaned = label.strip()
        if not cleaned:
            raise ValueError("Label must be a non-empty string.")
        profile = self.get_account(account)
        raw = self._load_raw()
        info = raw.get("accounts", {}).get(profile.alias)
        if not isinstance(info, dict):
            raise LookupError(f"Unknown account {account!r}.")
        low = cleaned.lower()
        info["labels"] = [
            lbl for lbl in _normalize_labels(info.get("labels")) if lbl.lower() != low
        ]
        self._save_raw(raw)
        return self._from_dict(profile.alias, info, default_alias=self._resolve_default_alias(raw))

    def set_default_account(self, account: str) -> AccountProfile:
        """Set the active default account (accepts alias, email, or custom label)."""
        profile = self.get_account(account)
        raw = self._load_raw()
        accounts = raw.get("accounts", {})
        if profile.alias not in accounts:
            raise LookupError(f"Unknown account {account!r}.")
        raw["default_account"] = profile.alias
        self._save_raw(raw)
        return self._from_dict(profile.alias, accounts[profile.alias], default_alias=profile.alias)

    def remove_account(self, account: str) -> dict[str, Any]:
        """Disconnect an account & clean up its local auth artifacts (NEVER deletes vault audio files)."""
        profile = self.get_account(account)
        raw = self._load_raw()
        accounts = raw.get("accounts", {})
        if profile.alias not in accounts:
            raise LookupError(f"Unknown account {account!r}.")
        accounts.pop(profile.alias, None)
        if raw.get("default_account") == profile.alias:
            raw["default_account"] = next(iter(accounts.keys()), None)
        self._save_raw(raw)

        # Clean up saved cookies/browser profile strictly inside self.accounts_dir; never touch vault audio.
        acct_dir = (self.accounts_dir / profile.alias).resolve()
        try:
            acct_dir.relative_to(self.accounts_dir.resolve())
            if acct_dir.exists() and acct_dir.is_dir():
                shutil.rmtree(acct_dir, ignore_errors=True)
        except ValueError:
            pass

        return {
            "removed": profile.safe_dict(is_default=False),
            "default_account": raw.get("default_account"),
            "remaining_count": len(accounts),
            "vault_preserved": True,
        }

    def upsert_account(self, profile: AccountProfile, *, make_default: bool = False) -> AccountProfile:
        raw = self._load_raw()
        accounts = raw.setdefault("accounts", {})
        slug = slugify_account(profile.alias)
        existing = accounts.get(slug) if isinstance(accounts.get(slug), dict) else {}
        acct_dir = self.accounts_dir / slug
        acct_dir.mkdir(parents=True, exist_ok=True)
        if not profile.profile_dir:
            profile.profile_dir = str(acct_dir / "browser_profile")
        if not profile.cookies_file or str(profile.cookies_file).endswith("cookies.json"):
            profile.cookies_file = str(acct_dir / "cookies.enc")
        cleaned_labels = _normalize_labels(
            profile.labels if profile.labels else existing.get("labels", [])
        )
        accounts[slug] = {
            "alias": slug,
            "email": profile.email,
            "authuser": int(profile.authuser),
            "api_key": profile.api_key or DEFAULT_API_KEY,
            "first_party_api_url": profile.first_party_api_url or DEFAULT_FIRST_PARTY_API,
            "file_download_url": profile.file_download_url or DEFAULT_FILE_DOWNLOAD_URL,
            "profile_dir": profile.profile_dir,
            "cookies_file": profile.cookies_file,
            "last_verified_at": profile.last_verified_at,
            "last_sync_at": profile.last_sync_at,
            "labels": cleaned_labels,
            "extra": profile.extra,
        }
        if make_default or not raw.get("default_account"):
            raw["default_account"] = slug
        self._save_raw(raw)
        profile.alias = slug
        profile.labels = cleaned_labels
        profile.is_default = raw.get("default_account") == slug
        return profile

    def save_cookies(self, profile: AccountProfile, cookies: list[dict[str, Any]]) -> Path:
        raw_path = Path(profile.cookies_file) if profile.cookies_file else (self.accounts_dir / profile.alias / "cookies.enc")
        enc_path = raw_path.with_suffix(".enc") if raw_path.suffix == ".json" else raw_path
        encrypt_json_file(enc_path, cookies, config_dir=self.config_dir)
        # Remove any legacy plaintext cookies.json once encrypted copy is safely written
        legacy_json = enc_path.with_suffix(".json")
        if legacy_json != enc_path and legacy_json.exists():
            try:
                legacy_json.unlink()
            except OSError:
                pass
        if profile.cookies_file != str(enc_path):
            profile.cookies_file = str(enc_path)
            raw = self._load_raw()
            if profile.alias in raw.get("accounts", {}):
                raw["accounts"][profile.alias]["cookies_file"] = str(enc_path)
                self._save_raw(raw)
        return enc_path

    def load_cookies_list(self, profile: AccountProfile) -> list[dict[str, Any]]:
        path = Path(profile.cookies_file) if profile.cookies_file else (self.accounts_dir / profile.alias / "cookies.enc")
        enc_path = path.with_suffix(".enc") if path.suffix == ".json" else path
        legacy_path = enc_path.with_suffix(".json")

        if enc_path.exists():
            try:
                data = decrypt_json_file(enc_path, config_dir=self.config_dir)
                return data if isinstance(data, list) else []
            except Exception:
                return []

        if legacy_path.exists():
            try:
                data = json.loads(legacy_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    # Auto-migrate legacy plaintext cookies.json -> encrypted cookies.enc
                    try:
                        self.save_cookies(profile, data)
                    except Exception:
                        pass
                    return data
            except Exception:
                return []
        return []

    def load_cookie_map(self, profile: AccountProfile) -> dict[str, str]:
        """Return `{name: value}` strictly for SAPISIDHASH header extraction (never for HTTP Cookie jars)."""
        out: dict[str, str] = {}
        for item in self.load_cookies_list(profile):
            if isinstance(item, dict) and item.get("name") and item.get("value") is not None:
                domain = str(item.get("domain") or "")
                # Prefer .google.com / recorder.google.com cookies when extracting SAPISID values
                name = str(item["name"])
                if name not in out or "google.com" in domain:
                    out[name] = str(item["value"])
        return out

    def load_httpx_cookies(self, profile: AccountProfile) -> httpx.Cookies:
        """Return a domain- and path-scoped `httpx.Cookies` jar (never flattens subdomains)."""
        return build_httpx_cookies(self.load_cookies_list(profile))

    def _from_dict(
        self,
        alias: str,
        info: dict[str, Any],
        *,
        default_alias: str | None = None,
    ) -> AccountProfile:
        return AccountProfile(
            alias=alias,
            email=str(info.get("email", "")),
            authuser=int(info.get("authuser", 0) or 0),
            api_key=str(info.get("api_key", DEFAULT_API_KEY) or DEFAULT_API_KEY),
            first_party_api_url=str(
                info.get("first_party_api_url", DEFAULT_FIRST_PARTY_API) or DEFAULT_FIRST_PARTY_API
            ),
            file_download_url=str(
                info.get("file_download_url", DEFAULT_FILE_DOWNLOAD_URL) or DEFAULT_FILE_DOWNLOAD_URL
            ),
            profile_dir=str(info.get("profile_dir", "")),
            cookies_file=str(info.get("cookies_file", "")),
            last_verified_at=str(info.get("last_verified_at", "")),
            last_sync_at=str(info.get("last_sync_at", "")),
            labels=_normalize_labels(info.get("labels")),
            is_default=(alias == default_alias) if default_alias is not None else False,
            extra=dict(info.get("extra", {})) if isinstance(info.get("extra"), dict) else {},
        )


def build_httpx_cookies(cookies: list[dict[str, Any]] | dict[str, str] | httpx.Cookies) -> httpx.Cookies:
    """Build a domain- and path-scoped `httpx.Cookies` jar without flattening subdomains."""
    if isinstance(cookies, httpx.Cookies):
        return cookies
    jar = httpx.Cookies()
    if isinstance(cookies, dict):
        for k, v in cookies.items():
            jar.set(str(k), str(v), domain=".google.com", path="/")
        return jar
    for item in cookies:
        if not isinstance(item, dict) or not item.get("name") or item.get("value") is None:
            continue
        domain = str(item.get("domain") or ".google.com")
        path = str(item.get("path") or "/")
        jar.set(str(item["name"]), str(item["value"]), domain=domain, path=path)
    return jar


def merge_response_cookies(
    existing: list[dict[str, Any]],
    resp: httpx.Response,
) -> list[dict[str, Any]] | None:
    """Merge any sliding `Set-Cookie` updates from `resp` into `existing`; returns updated list or None."""
    if not resp.cookies or not list(resp.cookies.jar):
        return None
    indexed: dict[tuple[str, str, str], dict[str, Any]] = {}
    for c in existing:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        key = (str(c["name"]), str(c.get("domain") or ".google.com"), str(c.get("path") or "/"))
        indexed[key] = dict(c)
    changed = False
    for cookie in resp.cookies.jar:
        dom = cookie.domain or ".google.com"
        pth = cookie.path or "/"
        key = (cookie.name, dom, pth)
        new_entry = {
            "name": cookie.name,
            "value": cookie.value or "",
            "domain": dom,
            "path": pth,
            "secure": bool(cookie.secure),
        }
        if cookie.expires:
            new_entry["expires"] = cookie.expires
        old = indexed.get(key)
        if not old or old.get("value") != new_entry["value"]:
            indexed[key] = new_entry
            changed = True
    return list(indexed.values()) if changed else None


def probe_recorder_reachability(timeout: float = 6.0) -> bool:
    """Return True if `https://recorder.google.com` is reachable over the network."""
    try:
        with httpx.Client(follow_redirects=False, timeout=timeout) as http:
            resp = http.head(RECORDER_ORIGIN, headers={"User-Agent": "roshi-recorder-mcp"})
        return 100 <= resp.status_code < 600
    except Exception:
        return False


def fetch_client_config_with_cookies(
    cookies: list[dict[str, Any]] | dict[str, str] | httpx.Cookies,
    *,
    authuser: int = 0,
    timeout: float = 20.0,
) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """Call `GET https://recorder.google.com/clientconfig` using scoped cookies; returns `(cfg, updated_cookies)`."""
    url = f"{RECORDER_ORIGIN}/clientconfig"
    params = {"authuser": str(authuser)} if authuser else None
    headers = {
        "Origin": RECORDER_ORIGIN,
        "Referer": f"{RECORDER_ORIGIN}/",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
    }
    jar = build_httpx_cookies(cookies)
    with httpx.Client(cookies=jar, follow_redirects=False, timeout=timeout) as client:
        resp = client.get(url, params=params, headers=headers)
    if resp.status_code in (301, 302, 303, 307, 308, 401):
        raise PermissionError(
            f"Google Recorder session is not authenticated (HTTP {resp.status_code}). "
            "Run `connect_account(...)` or `refresh_account_session(...)`."
        )
    if resp.status_code == 403:
        raise PermissionError(
            "Google Recorder `/clientconfig` rejected session (HTTP 403). "
            "Run `connect_account(...)` or `refresh_account_session(...)`."
        )
    resp.raise_for_status()
    body = resp.text.lstrip()
    if body.startswith(")]}'"):
        body = body.split("\n", 1)[1] if "\n" in body else body[4:]
    data = json.loads(body)
    if not isinstance(data, dict) or not data.get("email"):
        raise PermissionError(
            "Google Recorder `/clientconfig` did not return an authenticated email. "
            "Please sign in again via `connect_account(...)`."
        )
    updated = merge_response_cookies(cookies, resp) if isinstance(cookies, list) else None
    return data, updated


def find_cached_avatar_path(store: AccountStore, account_key: str) -> Path | None:
    """Resolve a cached local avatar image for an account alias, email, local-part, or `<local>_drive`."""
    raw = str(account_key or "").strip().lower()
    if not raw:
        return None
    stripped = raw[:-6] if raw.endswith("_drive") else raw
    candidates: list[AccountProfile] = []
    for prof in store.list_accounts():
        alias_low = prof.alias.lower()
        email_low = str(prof.email or "").lower()
        local_part = email_low.split("@", 1)[0] if "@" in email_low else ""
        keys = {alias_low, email_low, local_part}
        if raw in keys or stripped in keys:
            candidates.append(prof)
            break
    for prof in candidates:
        acct_dir = store.accounts_dir / prof.alias
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            p = acct_dir / f"avatar{ext}"
            if p.is_file() and p.stat().st_size > 100:
                return p
    return None


def fetch_and_cache_account_avatar(
    store: AccountStore,
    profile: AccountProfile,
    *,
    force: bool = False,
    timeout: float = 12.0,
) -> Path | None:
    """Fetch the user's Google account icon once and store it locally under `accounts/<alias>/avatar.*`."""
    acct_dir = store.accounts_dir / profile.alias
    acct_dir.mkdir(parents=True, exist_ok=True)
    if not force:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            existing = acct_dir / f"avatar{ext}"
            if existing.is_file() and existing.stat().st_size > 100:
                return existing

    cookies = store.load_cookies_list(profile)
    if not cookies:
        return None
    jar = build_httpx_cookies(cookies)
    url = f"{RECORDER_ORIGIN}/?authuser={int(profile.authuser)}" if profile.authuser else f"{RECORDER_ORIGIN}/"
    try:
        with httpx.Client(cookies=jar, follow_redirects=True, timeout=timeout) as http:
            resp = http.get(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    )
                },
            )
            if resp.status_code >= 400:
                return None
            # Prefer high-res ogw avatar (`=s83-c-mo` / `=s96-c` / etc.)
            matches = re.findall(r"https://lh\d+\.googleusercontent\.com/[^\s\"'<>\\]+", resp.text)
            if not matches:
                return None
            avatar_url = next((u for u in matches if "/ogw/" in u or "/a/" in u), matches[0])
            # Upgrade tiny s32 thumbnail to clean s96 if present
            avatar_url = re.sub(r"=s32-", "=s96-", avatar_url)
            img_resp = http.get(avatar_url)
            if img_resp.status_code != 200 or len(img_resp.content) < 100:
                return None
            ctype = str(img_resp.headers.get("content-type") or "").lower()
            ext = ".png" if "png" in ctype else (".webp" if "webp" in ctype else ".jpg")
            dest = acct_dir / f"avatar{ext}"
            tmp = dest.with_suffix(ext + ".tmp")
            tmp.write_bytes(img_resp.content)
            os.replace(tmp, dest)
            return dest
    except Exception:
        return None


def fetch_client_config(
    cookies: list[dict[str, Any]] | dict[str, str] | httpx.Cookies,
    *,
    authuser: int = 0,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Call `GET https://recorder.google.com/clientconfig` to validate session & fetch config."""
    data, _ = fetch_client_config_with_cookies(cookies, authuser=authuser, timeout=timeout)
    return data


def _sanitize_playwright_cookies(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sanitize saved cookies for `context.add_cookies(...)` hydration in headless Chromium."""
    sanitized: list[dict[str, Any]] = []
    for c in cookies or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        value = c.get("value")
        if not name or value is None:
            continue
        domain = str(c.get("domain") or ".google.com").strip()
        path = str(c.get("path") or "/").strip() or "/"
        entry: dict[str, Any] = {
            "name": name,
            "value": str(value),
            "domain": domain,
            "path": path,
            "secure": bool(c.get("secure", True)),
            "httpOnly": bool(c.get("httpOnly", False)),
        }
        exp = c.get("expires")
        if isinstance(exp, (int, float)) and exp > 0:
            entry["expires"] = float(exp)
        same_site = c.get("sameSite")
        if same_site in ("Strict", "Lax", "None"):
            entry["sameSite"] = same_site
        sanitized.append(entry)
    return sanitized


def _poll_google_recorder_session(
    context: Any,
    page: Any,
    *,
    authuser: int,
    headless: bool,
    timeout_seconds: int,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Wait until `page` yields an authenticated Google Recorder `/clientconfig` session."""
    captured_cookies: list[dict[str, Any]] = []
    client_cfg: dict[str, Any] | None = None
    start_ts = time.time()
    deadline = start_ts + max(10, int(timeout_seconds))
    cookie_origins = [
        "https://recorder.google.com",
        "https://pixelrecorder-pa.clients6.google.com",
        "https://google.com",
        "https://accounts.google.com",
    ]
    while time.time() < deadline:
        cookies = context.cookies(cookie_origins)
        cmap = {c["name"]: c["value"] for c in cookies if c.get("name")}
        if any(k in cmap for k in SAPISID_COOKIE_NAMES):
            try:
                cfg = fetch_client_config(cookies, authuser=authuser, timeout=15.0)
                if cfg.get("email"):
                    try:
                        page.wait_for_timeout(1200)
                    except Exception:
                        pass
                    captured_cookies = context.cookies(cookie_origins)
                    client_cfg = cfg
                    break
            except Exception:
                pass
        if headless:
            page.wait_for_timeout(1500)
            if time.time() + 15 < deadline:
                deadline = min(deadline, time.time() + 12)
        else:
            page.wait_for_timeout(1500)
    return captured_cookies, client_cfg


def browser_login_and_capture(
    store: AccountStore,
    *,
    alias: str | None = None,
    authuser: int = 0,
    headless: bool = False,
    timeout_seconds: int = 180,
    make_default: bool = False,
    browser: str | None = None,
    use_live_browser: bool | None = None,
) -> dict[str, Any]:
    """Connect Google Recorder via live signed-in browser profile (CDP) or zero-flag isolated profile.

    When `headless=False` and `use_live_browser` is True or None (auto), checks the user's chosen
    system browser for an active user-consented `DevToolsActivePort` (waking a closed browser
    directly to `recorder.google.com` if `DevToolsActivePort` already exists). When ready, opens
    a single tab in the user's loaded profile (zero password re-typing!), captures encrypted
    cookies, closes only that temporary tab, and detaches cleanly without closing the browser.

    Falls back cleanly to a zero-flag dedicated per-account Chromium profile when live attach is
    not enabled or `use_live_browser=False`, and hydrates saved cookies in headless refreshes.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed in this environment. Install it with "
            "`pip install playwright` (uses your installed Chrome/Edge automatically)."
        ) from exc

    existing_profile: AccountProfile | None = None
    if alias:
        try:
            existing_profile = store.get_account(alias)
        except LookupError:
            existing_profile = None

    saved_acct_browser = (
        str(existing_profile.extra.get("browser") or "").strip()
        if (existing_profile and isinstance(existing_profile.extra, dict))
        else ""
    )
    chosen_browser = resolve_browser_choice(
        browser or saved_acct_browser or None,
        state_dir=store.config_dir,
        require_chromium=True,
    )
    channel = chosen_browser.get("playwright_channel")
    browser_path = chosen_browser.get("executable_path")

    slug = existing_profile.alias if existing_profile else slugify_account(alias or f"account_{authuser}")
    expected_email = expected_email_for_profile(existing_profile, alias=alias)
    acct_dir = store.accounts_dir / slug
    raw_profile_dir = (
        Path(existing_profile.profile_dir)
        if (existing_profile and existing_profile.profile_dir)
        else (acct_dir / "browser_profile")
    )
    # Prevent cross-account browser_profile sharing (e.g. legacy accounts pointing at account_0/browser_profile)
    if existing_profile and raw_profile_dir.parent.name.lower() != slug.lower() and slug.lower() != "account_0":
        profile_dir = acct_dir / "browser_profile"
    else:
        profile_dir = raw_profile_dir
    profile_dir.mkdir(parents=True, exist_ok=True)
    lock_file = acct_dir / ".refresh.lock"
    # Cross-process per-account lock so heartbeat & agent refresh never collide on the same profile
    if lock_file.exists():
        try:
            age = time.time() - lock_file.stat().st_mtime
            if age < 90:
                raise RuntimeError(
                    f"Another sign-in/refresh is already running for account {slug!r}; wait a moment and retry."
                )
        except OSError:
            pass
    try:
        lock_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    except OSError:
        pass

    resolved_authuser = int(authuser)
    target_url = f"{RECORDER_ORIGIN}/?authuser={resolved_authuser}" if resolved_authuser else f"{RECORDER_ORIGIN}/"
    captured_cookies: list[dict[str, Any]] = []
    client_cfg: dict[str, Any] | None = None
    auth_source = "isolated_profile"
    bridge_session_meta: dict[str, Any] | None = None

    bid_str = str(chosen_browser.get("id") or "")
    saved_chrome_prof = _resolve_chrome_profile_for_email(
        expected_email,
        str(existing_profile.extra.get("chrome_profile_directory") or "").strip()
        if (existing_profile and isinstance(existing_profile.extra, dict))
        else "",
    )
    acct_hint = expected_email or (existing_profile.email if existing_profile and existing_profile.email else "") or (alias or "")

    # Primary zero-prompt path: TWiN's Bridge MV3 extension (silent cookie hydration first).
    # Never accept cookies for a DIFFERENT Google account than `expected_email`!
    if use_live_browser is not False:
        try:
            from .twin_bridge_client import (
                TwinBridgeClient,
                TwinBridgeInstalledButUnavailableError,
                TwinBridgeUnavailableError,
                ensure_twin_bridge_session,
                get_twin_bridge_status,
            )

            tb_sess = ensure_twin_bridge_session(
                target_url,
                browser_id=bid_str,
                profile_directory=saved_chrome_prof or None,
                account_hint=acct_hint or None,
                mcp_id="roshi-recorder-mcp",
                wake_if_closed=not headless,
                raise_if_installed=not headless,
            )
            rec_domains = [
                "recorder.google.com",
                "pixelrecorder-pa.clients6.google.com",
                "google.com",
                "accounts.google.com",
            ]
            # Build ordered candidate sessions: matched session first, then any other live sse_connected
            # sessions (handles Chrome profiles whose TWiN Bridge extension reports profile_directory="").
            candidate_sessions: list[dict[str, Any]] = []
            if tb_sess is not None:
                candidate_sessions.append(tb_sess)
            if expected_email:
                try:
                    st_all = get_twin_bridge_status(browser_id=bid_str or None, timeout=1.0)
                    seen_sids = {str(s.get("session_id") or "") for s in candidate_sessions}
                    for s_item in (st_all.get("sessions") or []):
                        sid_i = str(s_item.get("session_id") or "")
                        if sid_i and sid_i not in seen_sids and s_item.get("sse_connected"):
                            candidate_sessions.append(s_item)
                            seen_sids.add(sid_i)
                except Exception:
                    pass

            for cand_sess in candidate_sessions:
                tb_client = TwinBridgeClient(
                    mcp_id="roshi-recorder-mcp",
                    session_id=str(cand_sess.get("session_id") or ""),
                    browser_id=str(cand_sess.get("browser") or bid_str),
                    profile_directory=str(cand_sess.get("profile_directory") or saved_chrome_prof or ""),
                    account_hint=acct_hint,
                )
                silent_cookies = tb_client.get_cookies(domains=rec_domains)
                cmap = {c["name"]: c["value"] for c in silent_cookies if c.get("name")}
                if any(k in cmap for k in SAPISID_COOKIE_NAMES):
                    cfg_probe, matched_au = _probe_matching_authuser(
                        silent_cookies,
                        expected_email=expected_email,
                        preferred_authuser=resolved_authuser,
                        timeout=15.0,
                    )
                    if cfg_probe and cfg_probe.get("email"):
                        captured_cookies = silent_cookies
                        client_cfg = cfg_probe
                        resolved_authuser = matched_au
                        auth_source = "twin_bridge"
                        bridge_session_meta = cand_sess
                        break

            if tb_sess is not None and (not client_cfg or not captured_cookies) and not headless:
                tb_client = TwinBridgeClient(
                    mcp_id="roshi-recorder-mcp",
                    session_id=str(tb_sess.get("session_id") or ""),
                    browser_id=str(tb_sess.get("browser") or bid_str),
                    profile_directory=str(tb_sess.get("profile_directory") or saved_chrome_prof or ""),
                    account_hint=acct_hint,
                )
                if True:
                    _ctx, tb_page, opened_new = tb_client.open_context_and_page(
                        target_url,
                        match_prefixes=[RECORDER_ORIGIN],
                        activate=True,
                        service_name="Roshi Recorder",
                        status_text=(
                            f"Sign in to {expected_email} in Google Recorder…"
                            if expected_email
                            else "Waiting for Google Recorder sign-in…"
                        ),
                    )
                    try:
                        deadline = time.time() + max(10, int(timeout_seconds))
                        while time.time() < deadline:
                            c_list = tb_client.get_cookies(domains=rec_domains)
                            c_map = {c["name"]: c["value"] for c in c_list if c.get("name")}
                            if any(k in c_map for k in SAPISID_COOKIE_NAMES):
                                cfg_probe, matched_au = _probe_matching_authuser(
                                    c_list,
                                    expected_email=expected_email,
                                    preferred_authuser=resolved_authuser,
                                    timeout=15.0,
                                )
                                if cfg_probe and cfg_probe.get("email"):
                                    tb_page.set_indicator("Verified! Capturing session…", mode="active", service_name="Roshi Recorder")
                                    tb_page.wait_for_timeout(900)
                                    captured_cookies = tb_client.get_cookies(domains=rec_domains)
                                    client_cfg = cfg_probe
                                    resolved_authuser = matched_au
                                    auth_source = "twin_bridge"
                                    bridge_session_meta = tb_sess
                                    break
                            tb_page.wait_for_timeout(1200)
                    finally:
                        tb_page.clear_indicator()
                        if opened_new:
                            tb_page.close()
        except TwinBridgeInstalledButUnavailableError:
            raise
        except TwinBridgeUnavailableError:
            captured_cookies = []
            client_cfg = None
        except Exception:
            captured_cookies = []
            client_cfg = None

    live_cdp = None
    if (not client_cfg or not captured_cookies) and not headless and use_live_browser is not False:
        live_cdp = detect_live_browser_cdp(bid_str)
        if live_cdp is None:
            live_cdp = _wake_live_browser_for_cdp(
                bid_str,
                wake_url=target_url,
                state_dir=store.config_dir,
                profile_directory=saved_chrome_prof or None,
                account_hint=acct_hint or None,
            )
        if use_live_browser is True and live_cdp is None:
            try:
                lock_file.unlink(missing_ok=True)
            except OSError:
                pass
            setup_guide = open_remote_debugging_setup(bid_str, state_dir=store.config_dir)
            return {
                "status": "needs_remote_debugging_toggle",
                "browser": setup_guide["browser"],
                "browser_name": setup_guide["browser_name"],
                "inspect_url": setup_guide["inspect_url"],
                "opened_in_browser": setup_guide["opened_in_browser"],
                "instructions": setup_guide["instructions"],
                "message": (
                    f"Opened {setup_guide['inspect_url']} in {setup_guide['browser_name']}. "
                    "Check 'Allow remote debugging for this browser instance', then retry sign-in "
                    "to connect directly inside your signed-in browser profile with zero password typing."
                ),
            }

    try:
        if not client_cfg or not captured_cookies:
            with sync_playwright() as p:
                if live_cdp is not None:
                    cdp_browser = p.chromium.connect_over_cdp(
                        str(live_cdp["ws_url"]),
                        timeout=60_000,
                    )
                    page = None
                    opened_temp_tab = False
                    context = None
                    try:
                        context = cdp_browser.contexts[0] if cdp_browser.contexts else cdp_browser.new_context()
                        existing_pages = list(getattr(context, "pages", []) or [])
                        reusable = next(
                            (
                                pg
                                for pg in existing_pages
                                if str(getattr(pg, "url", "") or "").startswith(target_url)
                            ),
                            None,
                        )
                        if reusable is not None:
                            page = reusable
                        else:
                            page = context.new_page()
                            opened_temp_tab = True
                        try:
                            page.bring_to_front()
                        except Exception:
                            pass
                        if opened_temp_tab or not str(getattr(page, "url", "") or "").startswith(target_url):
                            page.goto(target_url, wait_until="domcontentloaded", timeout=35_000)
                        captured_cookies, client_cfg = _poll_google_recorder_session(
                            context,
                            page,
                            authuser=int(authuser),
                            headless=False,
                            timeout_seconds=timeout_seconds,
                        )
                        auth_source = "live_browser_cdp"
                    finally:
                        if page is not None and opened_temp_tab:
                            try:
                                other_pages = [
                                    pg
                                    for pg in (getattr(context, "pages", []) or [])
                                    if pg is not page and str(getattr(pg, "url", "") or "") != "about:blank"
                                ]
                                if other_pages or not getattr(context, "pages", None):
                                    page.close()
                                else:
                                    page.goto(CANONICAL_DASHBOARD_URL, wait_until="domcontentloaded", timeout=10_000)
                            except Exception:
                                pass
                        try:
                            cdp_browser.close()
                        except Exception:
                            pass
                else:
                    launch_kwargs: dict[str, Any] = {
                        "user_data_dir": str(profile_dir),
                        "headless": bool(headless),
                        "ignore_default_args": ["--enable-automation", "--no-sandbox"],
                    }
                    if channel:
                        launch_kwargs["channel"] = channel
                    elif browser_path and Path(browser_path).is_file():
                        launch_kwargs["executable_path"] = browser_path
                    try:
                        context = p.chromium.launch_persistent_context(**launch_kwargs)
                    except Exception:
                        launch_kwargs.pop("channel", None)
                        launch_kwargs.pop("executable_path", None)
                        context = p.chromium.launch_persistent_context(**launch_kwargs)

                    try:
                        # Hydrate saved encrypted cookies for headless refresh (including live-CDP-captured accounts)
                        if headless and existing_profile is not None:
                            saved_cookies = _sanitize_playwright_cookies(store.load_cookies_list(existing_profile))
                            if saved_cookies:
                                try:
                                    context.add_cookies(saved_cookies)
                                except Exception:
                                    pass
                        page = context.pages[0] if context.pages else context.new_page()
                        page.goto(target_url, wait_until="domcontentloaded", timeout=35_000)
                        captured_cookies, client_cfg = _poll_google_recorder_session(
                            context,
                            page,
                            authuser=int(authuser),
                            headless=bool(headless),
                            timeout_seconds=timeout_seconds,
                        )
                    finally:
                        context.close()
    finally:
        try:
            lock_file.unlink(missing_ok=True)
        except OSError:
            pass

    if not client_cfg or not captured_cookies:
        mode_note = "headless refresh" if headless else "interactive sign-in"
        raise TimeoutError(
            f"Google Recorder {mode_note} did not yield an authenticated session within "
            f"{timeout_seconds}s. Run `connect_account(alias={slug!r}, headless=False)` to sign in."
        )

    actual_email = str(client_cfg.get("email") or "").strip()
    if expected_email and actual_email and actual_email.lower() != expected_email.lower():
        # One last check in case the matching account lives under a different Google multi-login slot
        matched_cfg, matched_au = _probe_matching_authuser(
            captured_cookies,
            expected_email=expected_email,
            preferred_authuser=resolved_authuser,
            timeout=15.0,
        )
        if matched_cfg and str(matched_cfg.get("email") or "").strip().lower() == expected_email.lower():
            client_cfg = matched_cfg
            resolved_authuser = matched_au
            actual_email = str(matched_cfg.get("email") or "").strip()
        else:
            raise PermissionError(
                f"Account email mismatch for {slug!r}: expected {expected_email!r}, "
                f"but browser session returned {actual_email!r}. Refusing to overwrite cookies."
            )

    final_alias = existing_profile.alias if existing_profile else (alias or slugify_account(client_cfg["email"]))
    now_iso = _now_iso()
    merged_extra = dict(existing_profile.extra) if (existing_profile and isinstance(existing_profile.extra, dict)) else {}
    merged_extra["browser"] = chosen_browser["id"]
    merged_extra["auth_source"] = auth_source
    merged_extra["expected_email"] = (expected_email or actual_email).lower()
    if bridge_session_meta and bridge_session_meta.get("profile_directory"):
        merged_extra["chrome_profile_directory"] = str(bridge_session_meta["profile_directory"])
    elif saved_chrome_prof:
        merged_extra["chrome_profile_directory"] = saved_chrome_prof
    profile = AccountProfile(
        alias=final_alias,
        email=actual_email,
        authuser=int(resolved_authuser),
        api_key=str(client_cfg.get("apiKey", DEFAULT_API_KEY)),
        first_party_api_url=str(client_cfg.get("firstPartyApiUrl", DEFAULT_FIRST_PARTY_API)),
        file_download_url=str(client_cfg.get("fileDownloadUrl", DEFAULT_FILE_DOWNLOAD_URL)),
        profile_dir=str(profile_dir),
        cookies_file=str(store.accounts_dir / slugify_account(final_alias) / "cookies.enc"),
        last_verified_at=now_iso,
        last_sync_at=existing_profile.last_sync_at if existing_profile else "",
        labels=list(existing_profile.labels) if existing_profile else [],
        extra=merged_extra,
    )
    profile = store.upsert_account(
        profile,
        make_default=bool(make_default or (existing_profile.is_default if existing_profile else False)),
    )
    store.save_cookies(profile, captured_cookies)
    try:
        fetch_and_cache_account_avatar(store, profile)
    except Exception:
        pass

    return {
        "status": "refreshed" if headless else "connected",
        "auth_source": auth_source,
        "browser": chosen_browser["id"],
        "browser_name": chosen_browser["name"],
        "browser_channel": channel or chosen_browser["id"] or "playwright-chromium",
        "browser_path": browser_path or "",
        "account": profile.safe_dict(),
    }


def import_cookies_for_account(
    store: AccountStore,
    *,
    cookie_header_or_json: str,
    alias: str | None = None,
    authuser: int = 0,
    verify: bool = True,
) -> dict[str, Any]:
    """Import cookies (Cookie header string or Playwright/EditThisCookie JSON) & verify."""
    raw_text = cookie_header_or_json.strip()
    if raw_text.startswith("["):
        parsed = json.loads(raw_text)
        if not isinstance(parsed, list):
            raise ValueError("JSON cookies must be a list of cookie objects.")
        cookies_list = [c for c in parsed if isinstance(c, dict) and c.get("name")]
    else:
        cookies_list = parse_cookie_header_string(raw_text)

    cmap = {str(c["name"]): str(c["value"]) for c in cookies_list if c.get("name")}
    if not any(k in cmap for k in SAPISID_COOKIE_NAMES):
        raise ValueError(
            "Imported cookies do not contain SAPISID / __Secure-3PAPISID / __Secure-1PAPISID."
        )

    email = ""
    api_key = DEFAULT_API_KEY
    first_party = DEFAULT_FIRST_PARTY_API
    file_dl = DEFAULT_FILE_DOWNLOAD_URL
    now_iso = ""

    if verify:
        cfg = fetch_client_config(cmap, authuser=authuser)
        email = str(cfg.get("email", ""))
        api_key = str(cfg.get("apiKey", DEFAULT_API_KEY))
        first_party = str(cfg.get("firstPartyApiUrl", DEFAULT_FIRST_PARTY_API))
        file_dl = str(cfg.get("fileDownloadUrl", DEFAULT_FILE_DOWNLOAD_URL))
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")

    final_alias = slugify_account(alias or email or f"account_{authuser}")
    profile = AccountProfile(
        alias=final_alias,
        email=email,
        authuser=int(authuser),
        api_key=api_key,
        first_party_api_url=first_party,
        file_download_url=file_dl,
        last_verified_at=now_iso,
    )
    profile = store.upsert_account(profile, make_default=False)
    store.save_cookies(profile, cookies_list)
    return {
        "status": "connected",
        "verified": verify,
        "account": profile.safe_dict(),
    }
