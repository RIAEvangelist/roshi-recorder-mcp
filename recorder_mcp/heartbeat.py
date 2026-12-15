"""Proactive reachability-gated Google Recorder session heartbeat & Agent Board alerting.

Design (aligned with Roshi ecosystem Auth standard):
- Runs a lightweight background pulse (~0 MB idle RAM) inside the dashboard daemon
  every `interval_seconds` (default 900s / 15m).
- Probes `https://recorder.google.com` reachability FIRST so offline/Wi-Fi drops
  never trigger false re-auth alerts.
- Validates each connected account via `GET /clientconfig` using domain/path-scoped
  cookies and persists any sliding `Set-Cookie` refreshes into `cookies.enc`.
- On HTTP 401 / login redirect while Google Recorder is confirmed online, attempts
  a silent headless browser refresh under a per-account `.refresh.lock` before
  emitting a coalesced `recorder.auth.reauth_required` alert on Roshi's Agent Board
  (`https://roshi.board.local/`).
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .auth import (
    AccountStore,
    browser_login_and_capture,
    expected_email_for_profile,
    fetch_client_config_with_cookies,
    is_account_email_mismatch,
    probe_recorder_reachability,
)

DEFAULT_HEARTBEAT_INTERVAL = 900  # 15 minutes
AGENT_BOARD_URL = "http://127.0.0.1:8785"
CANONICAL_RECORDER_URL = "https://roshi.recorder.local/"
REAUTH_ALERT_COOLDOWN_SECONDS = 3600  # coalesce duplicate alerts per account to <= 1/hour


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _post_agent_board_reauth_alert(alias: str, email: str, reason: str) -> bool:
    """Publish a coalesced re-auth notification to Roshi's Agent Board if running."""
    payload = json.dumps(
        {
            "sender_id": "roshi-recorder-mcp",
            "sender_alias": "roshi-recorder-mcp",
            "scope": "channel",
            "channel_name": "announcements",
            "topic": "recorder.auth.reauth_required",
            "priority": "high",
            "subject": f"[Google Recorder] Re-authentication needed ({alias})",
            "body": (
                f"Google Recorder session expired for account '{alias}' ({email or 'no email'}) "
                f"while recorder.google.com is online and reachable ({reason}). "
                f"Open Roshi's Recorder MCP Accounts dashboard to reconnect: {CANONICAL_RECORDER_URL}"
            ),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{AGENT_BOARD_URL}/api/messages",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def check_account_session(
    store: AccountStore,
    alias: str,
    *,
    allow_headless_refresh: bool = True,
    notify_on_reauth: bool = True,
    last_alert_map: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Run one reachability-gated heartbeat check for a single account."""
    profile = store.get_account(alias)
    cookies_list = store.load_cookies_list(profile)
    now = _utc_now_iso()

    if not cookies_list:
        return {
            "alias": profile.alias,
            "email": profile.email,
            "status": "no_cookies",
            "checked_at": now,
            "reauth_required": True,
        }

    # 1. Fast HTTP keep-alive pulse using domain/path-scoped cookies
    try:
        cfg, updated_cookies = fetch_client_config_with_cookies(
            cookies_list, authuser=profile.authuser, timeout=15.0
        )
        actual_email = str(cfg.get("email") or "").strip()
        expected_email = expected_email_for_profile(profile)
        if is_account_email_mismatch(profile, actual_email):
            reason = (
                f"Session cookies belong to {actual_email!r}, expected {expected_email!r}; "
                "refusing to sync or overwrite account."
            )
            alerted = False
            if notify_on_reauth:
                now_ts = time.time()
                last_ts = (last_alert_map or {}).get(profile.alias, 0.0)
                if (now_ts - last_ts) >= REAUTH_ALERT_COOLDOWN_SECONDS:
                    alerted = _post_agent_board_reauth_alert(profile.alias, expected_email or profile.email, reason)
                    if last_alert_map is not None and alerted:
                        last_alert_map[profile.alias] = now_ts
            return {
                "alias": profile.alias,
                "email": expected_email or profile.email,
                "actual_email": actual_email,
                "status": "account_mismatch",
                "reason": reason,
                "checked_at": now,
                "reauth_required": True,
                "board_alert_sent": alerted,
            }

        if updated_cookies:
            store.save_cookies(profile, updated_cookies)
        profile.email = actual_email or profile.email
        if expected_email or actual_email:
            profile.extra = dict(profile.extra) if isinstance(profile.extra, dict) else {}
            profile.extra.setdefault("expected_email", (expected_email or actual_email).lower())
        profile.api_key = str(cfg.get("apiKey", profile.api_key))
        profile.first_party_api_url = str(cfg.get("firstPartyApiUrl", profile.first_party_api_url))
        profile.file_download_url = str(cfg.get("fileDownloadUrl", profile.file_download_url))
        profile.last_verified_at = now
        store.upsert_account(profile)
        return {
            "alias": profile.alias,
            "email": profile.email,
            "status": "healthy",
            "checked_at": now,
            "sliding_cookies_persisted": bool(updated_cookies),
            "reauth_required": False,
        }
    except PermissionError as auth_exc:
        # 2. Reachability gate before escalating!
        if not probe_recorder_reachability(timeout=6.0):
            return {
                "alias": profile.alias,
                "email": profile.email,
                "status": "offline_skipped",
                "checked_at": now,
                "reauth_required": False,
            }

        # 3. Silent headless browser refresh fallback (if profile exists)
        if allow_headless_refresh and profile.profile_dir and Path(profile.profile_dir).exists():
            try:
                browser_login_and_capture(
                    store,
                    alias=profile.alias,
                    authuser=profile.authuser,
                    headless=True,
                    timeout_seconds=35,
                )
                return {
                    "alias": profile.alias,
                    "email": profile.email,
                    "status": "refreshed_headless",
                    "checked_at": _utc_now_iso(),
                    "reauth_required": False,
                }
            except Exception as ref_exc:
                reason = f"headless refresh failed: {type(ref_exc).__name__}"
        else:
            reason = str(auth_exc)[:160]

        # 4. Coalesced Agent Board re-auth alert
        alerted = False
        if notify_on_reauth:
            now_ts = time.time()
            last_ts = (last_alert_map or {}).get(profile.alias, 0.0)
            if (now_ts - last_ts) >= REAUTH_ALERT_COOLDOWN_SECONDS:
                alerted = _post_agent_board_reauth_alert(profile.alias, profile.email, reason)
                if last_alert_map is not None and alerted:
                    last_alert_map[profile.alias] = now_ts

        return {
            "alias": profile.alias,
            "email": profile.email,
            "status": "reauth_required",
            "reason": reason,
            "checked_at": now,
            "reauth_required": True,
            "board_alert_sent": alerted,
        }
    except Exception as net_exc:
        return {
            "alias": profile.alias,
            "email": profile.email,
            "status": "transient_error",
            "error": type(net_exc).__name__,
            "checked_at": now,
            "reauth_required": False,
        }


class SessionHeartbeat:
    """Lightweight background keep-alive thread inside the Recorder dashboard daemon."""

    def __init__(
        self,
        store: AccountStore | None = None,
        *,
        interval_seconds: int = DEFAULT_HEARTBEAT_INTERVAL,
    ) -> None:
        self.store = store or AccountStore()
        self.interval_seconds = max(60, int(interval_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_run_at: str = ""
        self._last_results: dict[str, dict[str, Any]] = {}
        self._last_alert_ts: dict[str, float] = {}
        self._runs: int = 0

    def run_once(self, *, account: str | None = None, allow_headless_refresh: bool = True) -> dict[str, Any]:
        accounts = [self.store.get_account(account)] if account else self.store.list_accounts()
        if not accounts:
            return {
                "checked_at": _utc_now_iso(),
                "accounts_checked": 0,
                "results": {},
            }
        if not probe_recorder_reachability(timeout=6.0):
            return {
                "checked_at": _utc_now_iso(),
                "status": "offline_skipped",
                "accounts_checked": 0,
                "results": {},
            }
        results: dict[str, dict[str, Any]] = {}
        for prof in accounts:
            res = check_account_session(
                self.store,
                prof.alias,
                allow_headless_refresh=allow_headless_refresh,
                notify_on_reauth=True,
                last_alert_map=self._last_alert_ts,
            )
            results[prof.alias] = res
        now = _utc_now_iso()
        with self._lock:
            self._last_run_at = now
            self._last_results = results
            self._runs += 1
        return {
            "checked_at": now,
            "accounts_checked": len(results),
            "results": results,
        }

    def start(self) -> dict[str, Any]:
        if self._thread and self._thread.is_alive():
            return self.status()
        self._stop.clear()

        def _loop() -> None:
            # Initial brief delay so daemon startup stays instantaneous
            if self._stop.wait(15.0):
                return
            while not self._stop.is_set():
                try:
                    self.run_once(allow_headless_refresh=True)
                except Exception:
                    pass
                self._stop.wait(self.interval_seconds)

        self._thread = threading.Thread(target=_loop, name="roshi-recorder-heartbeat", daemon=True)
        self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": bool(self._thread and self._thread.is_alive()),
                "interval_seconds": self.interval_seconds,
                "runs_completed": self._runs,
                "last_run_at": self._last_run_at,
                "accounts": dict(self._last_results),
            }
