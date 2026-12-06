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
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .crypto import decrypt_json_file, encrypt_json_file

RECORDER_ORIGIN = "https://recorder.google.com"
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


def detect_system_browser_channel() -> tuple[str | None, str | None]:
    """Detect installed Chrome or Edge so Playwright doesn't require a huge download."""
    candidates: list[tuple[str, list[str]]] = [
        (
            "chrome",
            [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/usr/bin/google-chrome",
                "/usr/bin/google-chrome-stable",
            ],
        ),
        (
            "msedge",
            [
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/usr/bin/microsoft-edge",
            ],
        ),
    ]
    for channel, paths in candidates:
        for p in paths:
            if Path(p).exists():
                return channel, p
    for cmd, channel in (("google-chrome", "chrome"), ("chrome", "chrome"), ("msedge", "msedge")):
        found = shutil.which(cmd)
        if found:
            return channel, found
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
        return {
            "alias": self.alias,
            "email": self.email,
            "authuser": self.authuser,
            "labels": list(self.labels),
            "is_default": self.is_default if is_default is None else bool(is_default),
            "first_party_api_url": self.first_party_api_url,
            "has_cookies": bool(cookies_path and cookies_path.exists()),
            "has_browser_profile": bool(self.profile_dir and Path(self.profile_dir).exists()),
            "last_verified_at": self.last_verified_at,
            "last_sync_at": self.last_sync_at,
        }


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


def fetch_client_config(
    cookies: list[dict[str, Any]] | dict[str, str] | httpx.Cookies,
    *,
    authuser: int = 0,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Call `GET https://recorder.google.com/clientconfig` to validate session & fetch config."""
    data, _ = fetch_client_config_with_cookies(cookies, authuser=authuser, timeout=timeout)
    return data


def browser_login_and_capture(
    store: AccountStore,
    *,
    alias: str | None = None,
    authuser: int = 0,
    headless: bool = False,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    """Launch persistent Chrome/Edge via Playwright to sign in (or silently refresh cookies)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed in this environment. Install it with "
            "`pip install playwright` (uses your installed Chrome/Edge automatically)."
        ) from exc

    channel, browser_path = detect_system_browser_channel()
    slug = slugify_account(alias or f"account_{authuser}")
    acct_dir = store.accounts_dir / slug
    profile_dir = acct_dir / "browser_profile"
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

    target_url = f"{RECORDER_ORIGIN}/?authuser={authuser}" if authuser else f"{RECORDER_ORIGIN}/"
    captured_cookies: list[dict[str, Any]] = []
    client_cfg: dict[str, Any] | None = None

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(profile_dir),
                "headless": headless,
                "args": ["--disable-blink-features=AutomationControlled"],
            }
            if channel:
                launch_kwargs["channel"] = channel
            try:
                context = p.chromium.launch_persistent_context(**launch_kwargs)
            except Exception:
                launch_kwargs.pop("channel", None)
                context = p.chromium.launch_persistent_context(**launch_kwargs)

            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)

                deadline = time.time() + max(10, int(timeout_seconds))
                while time.time() < deadline:
                    cookies = context.cookies(["https://recorder.google.com", "https://google.com"])
                    cmap = {c["name"]: c["value"] for c in cookies if c.get("name")}
                    if any(k in cmap for k in SAPISID_COOKIE_NAMES):
                        try:
                            cfg = fetch_client_config(cookies, authuser=authuser, timeout=15.0)
                            if cfg.get("email"):
                                captured_cookies = cookies
                                client_cfg = cfg
                                break
                        except Exception:
                            pass
                    if headless:
                        # Give the SPA a brief chance to complete silent Google redirects
                        page.wait_for_timeout(1500)
                        if time.time() + 15 < deadline:
                            deadline = min(deadline, time.time() + 12)
                    else:
                        page.wait_for_timeout(1500)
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

    final_alias = alias or slugify_account(client_cfg["email"])
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    profile = AccountProfile(
        alias=final_alias,
        email=str(client_cfg.get("email", "")),
        authuser=int(authuser),
        api_key=str(client_cfg.get("apiKey", DEFAULT_API_KEY)),
        first_party_api_url=str(client_cfg.get("firstPartyApiUrl", DEFAULT_FIRST_PARTY_API)),
        file_download_url=str(client_cfg.get("fileDownloadUrl", DEFAULT_FILE_DOWNLOAD_URL)),
        profile_dir=str(profile_dir),
        cookies_file=str(store.accounts_dir / slugify_account(final_alias) / "cookies.enc"),
        last_verified_at=now_iso,
    )
    profile = store.upsert_account(profile, make_default=False)
    store.save_cookies(profile, captured_cookies)

    return {
        "status": "connected",
        "browser_channel": channel or "playwright-chromium",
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
