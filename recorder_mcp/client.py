"""Direct HTTP/gRPC-Web client for Google Recorder (`pixelrecorder-pa.clients6.google.com`).

Uses Closure JSPB (`application/json+protobuf`) and `SAPISIDHASH` authentication
verified live against `https://recorder.google.com`. Automatically attempts a
silent headless cookie refresh on HTTP 401/403 when a persistent browser profile exists.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import httpx

from .auth import (
    RECORDER_ORIGIN,
    AccountProfile,
    AccountStore,
    browser_login_and_capture,
    build_authorization_header,
    build_httpx_cookies,
    fetch_client_config_with_cookies,
    merge_response_cookies,
    probe_recorder_reachability,
)
from .jspb import (
    EDITING_SERVICE,
    PLAYBACK_SERVICE,
    encode_change_share_state_req,
    encode_delete_recordings_req,
    encode_get_recording_list_req,
    encode_recording_id_req,
    encode_rename_speaker_req,
    encode_search_req,
    encode_single_recording_search_req,
    encode_update_labels_req,
    encode_update_title_req,
    parse_audio_tags_response,
    parse_labels_response,
    parse_recording_info_response,
    parse_recording_list_response,
    parse_search_response,
    parse_single_search_response,
    parse_transcription_response,
    parse_waveform_response,
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class RecorderAPIError(RuntimeError):
    """Raised when Google Recorder returns an HTTP or RPC error."""

    def __init__(self, message: str, *, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


class RecorderClient:
    """High-level client for `recorder.google.com` backed by direct RPC & audio streaming."""

    def __init__(
        self,
        store: AccountStore | None = None,
        *,
        timeout: float = 30.0,
        auto_refresh_on_401: bool = True,
    ) -> None:
        self.store = store or AccountStore()
        self.timeout = timeout
        self.auto_refresh_on_401 = auto_refresh_on_401

    def _resolve_profile(self, account: str | None = None) -> AccountProfile:
        return self.store.get_account(account)

    def _build_rpc_headers(self, profile: AccountProfile, cookies: dict[str, str]) -> dict[str, str]:
        auth_header = build_authorization_header(cookies, origin=RECORDER_ORIGIN)
        headers = {
            "Content-Type": "application/json+protobuf",
            "X-User-Agent": "grpc-web-javascript/0.1",
            "X-Goog-Api-Key": profile.api_key,
            "X-Goog-AuthUser": str(profile.authuser),
            "Origin": RECORDER_ORIGIN,
            "Referer": f"{RECORDER_ORIGIN}/",
            "User-Agent": USER_AGENT,
        }
        if auth_header:
            headers["Authorization"] = auth_header
        return headers

    def _try_silent_refresh(self, profile: AccountProfile) -> AccountProfile:
        if not self.auto_refresh_on_401:
            raise RecorderAPIError(
                "Session expired (401/403). Call `refresh_account_session(...)` or `connect_account(...)`.",
                status_code=401,
            )
        has_local_prof = bool(profile.profile_dir and Path(profile.profile_dir).exists())
        has_bridge = False
        try:
            from .twin_bridge_client import get_twin_bridge_status

            has_bridge = bool(get_twin_bridge_status(mcp_id="roshi-recorder-mcp").get("connected"))
        except Exception:
            has_bridge = False
        if not has_local_prof and not has_bridge:
            raise RecorderAPIError(
                f"Session expired for account {profile.alias!r} and no browser profile exists for silent refresh. "
                "Call `connect_account(...)` to sign in again.",
                status_code=401,
            )
        browser_login_and_capture(
            self.store,
            alias=profile.alias,
            authuser=profile.authuser,
            headless=True,
            timeout_seconds=35,
        )
        return self.store.get_account(profile.alias)

    def rpc(
        self,
        service: str,
        method: str,
        payload: list[Any],
        *,
        account: str | None = None,
    ) -> Any:
        """Execute a Closure JSPB RPC call against `pixelrecorder-pa.clients6.google.com`."""
        profile = self._resolve_profile(account)
        for attempt in range(2):
            cookies_list = self.store.load_cookies_list(profile)
            cookies_map = self.store.load_cookie_map(profile)
            if not cookies_list:
                raise RecorderAPIError(
                    f"No cookies saved for account {profile.alias!r}. Call `connect_account(...)` first.",
                    status_code=401,
                )
            jar = build_httpx_cookies(cookies_list)
            url = f"{profile.first_party_api_url.rstrip('/')}/$rpc/{service}/{method}"
            headers = self._build_rpc_headers(profile, cookies_map)
            body = json.dumps(payload, separators=(",", ":"))
            with httpx.Client(cookies=jar, timeout=self.timeout) as http:
                resp = http.post(url, headers=headers, content=body.encode("utf-8"))

            updated = merge_response_cookies(cookies_list, resp)
            if updated:
                try:
                    self.store.save_cookies(profile, updated)
                except Exception:
                    pass

            if resp.status_code == 401 and attempt == 0:
                if probe_recorder_reachability(timeout=5.0):
                    profile = self._try_silent_refresh(profile)
                    continue
                raise RecorderAPIError("Google Recorder is currently unreachable (offline).", status_code=503)

            if resp.status_code >= 400:
                snippet = resp.text[:240].replace("\n", " ")
                raise RecorderAPIError(
                    f"Google Recorder RPC {method} failed with HTTP {resp.status_code}: {snippet}",
                    status_code=resp.status_code,
                )

            text = resp.text.strip()
            if not text:
                return []
            if text.startswith(")]}'"):
                text = text.split("\n", 1)[1] if "\n" in text else text[4:]
            return json.loads(text)

        raise RecorderAPIError(f"Google Recorder RPC {method} failed after session refresh.", status_code=401)

    # ------------------------------------------------------------------
    # Account Session Check
    # ------------------------------------------------------------------

    def verify_session(self, account: str | None = None) -> dict[str, Any]:
        from .auth import expected_email_for_profile, is_account_email_mismatch

        profile = self._resolve_profile(account)
        cookies_list = self.store.load_cookies_list(profile)
        cfg, updated = fetch_client_config_with_cookies(
            cookies_list, authuser=profile.authuser, timeout=self.timeout
        )
        actual_email = str(cfg.get("email") or "").strip()
        expected_email = expected_email_for_profile(profile)
        if is_account_email_mismatch(profile, actual_email):
            raise PermissionError(
                f"Account email mismatch for {profile.alias!r}: session belongs to {actual_email!r}, "
                f"expected {expected_email!r}. Reconnect this account in its own browser profile."
            )
        if updated:
            self.store.save_cookies(profile, updated)
        profile.email = actual_email or profile.email
        if expected_email or actual_email:
            profile.extra = dict(profile.extra) if isinstance(profile.extra, dict) else {}
            profile.extra.setdefault("expected_email", (expected_email or actual_email).lower())
        profile.api_key = str(cfg.get("apiKey", profile.api_key))
        profile.first_party_api_url = str(cfg.get("firstPartyApiUrl", profile.first_party_api_url))
        profile.file_download_url = str(cfg.get("fileDownloadUrl", profile.file_download_url))
        profile.last_verified_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        self.store.upsert_account(profile)
        return {"valid": True, "account": profile.safe_dict()}

    # ------------------------------------------------------------------
    # PlaybackService Read Methods
    # ------------------------------------------------------------------

    def list_recordings(
        self,
        *,
        account: str | None = None,
        limit: int = 50,
        label_filter: str = "",
        cursor_epoch: float | None = None,
        fetch_all: bool = False,
    ) -> dict[str, Any]:
        """List cloud recordings with automatic cursor pagination."""
        profile = self._resolve_profile(account)
        collected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        cursor = cursor_epoch
        has_more = True
        page_size = min(max(1, limit), 100) if not fetch_all else 100

        while has_more and (fetch_all or len(collected) < limit):
            req = encode_get_recording_list_req(
                cursor_epoch_seconds=cursor,
                page_size=page_size,
                label_filter=label_filter,
            )
            raw = self.rpc(PLAYBACK_SERVICE, "GetRecordingList", req, account=profile.alias)
            page = parse_recording_list_response(raw)
            batch = page["recordings"]
            if not batch:
                has_more = False
                break

            added_in_page = 0
            for item in batch:
                rid = item.get("recording_id")
                if rid and rid not in seen_ids:
                    seen_ids.add(rid)
                    item["account"] = profile.alias
                    item["account_email"] = profile.email
                    collected.append(item)
                    added_in_page += 1

            next_cur = page.get("next_cursor_epoch")
            has_more = bool(page.get("has_more")) and added_in_page > 0 and next_cur is not None
            if next_cur is not None and cursor is not None and next_cur >= cursor:
                has_more = False
            cursor = next_cur

            if not fetch_all and len(collected) >= limit:
                collected = collected[:limit]
                break

        return {
            "account": profile.alias,
            "account_email": profile.email,
            "count": len(collected),
            "has_more": has_more,
            "next_cursor_epoch": cursor,
            "recordings": collected,
        }

    def get_recording_info(self, recording_id: str, *, account: str | None = None) -> dict[str, Any]:
        profile = self._resolve_profile(account)
        raw = self.rpc(
            PLAYBACK_SERVICE,
            "GetRecordingInfo",
            encode_recording_id_req(recording_id),
            account=profile.alias,
        )
        info = parse_recording_info_response(raw)
        info["account"] = profile.alias
        info["account_email"] = profile.email
        playback_id = info.get("share_id") or info.get("recording_id") or recording_id
        if not info.get("audio_url") and playback_id:
            info["audio_url"] = (
                f"https://usercontent.recorder.google.com/download/playback/{playback_id}"
            )
        return info

    def get_transcription(
        self,
        recording_id: str,
        *,
        account: str | None = None,
        speakers: dict[int | str, str] | None = None,
    ) -> dict[str, Any]:
        profile = self._resolve_profile(account)
        raw = self.rpc(
            PLAYBACK_SERVICE,
            "GetTranscription",
            encode_recording_id_req(recording_id),
            account=profile.alias,
        )
        parsed = parse_transcription_response(raw, speakers=speakers)
        parsed["raw_jspb"] = raw
        return parsed

    def get_audio_tags(self, recording_id: str, *, account: str | None = None) -> list[dict[str, Any]]:
        profile = self._resolve_profile(account)
        raw = self.rpc(
            PLAYBACK_SERVICE,
            "GetAudioTag",
            encode_recording_id_req(recording_id),
            account=profile.alias,
        )
        return parse_audio_tags_response(raw)

    def get_waveform(self, recording_id: str, *, account: str | None = None) -> list[float]:
        profile = self._resolve_profile(account)
        raw = self.rpc(
            PLAYBACK_SERVICE,
            "GetWaveform",
            encode_recording_id_req(recording_id),
            account=profile.alias,
        )
        return parse_waveform_response(raw)

    def list_labels(self, *, account: str | None = None) -> list[dict[str, Any]]:
        profile = self._resolve_profile(account)
        raw = self.rpc(PLAYBACK_SERVICE, "ListLabels", [], account=profile.alias)
        return parse_labels_response(raw)

    def search_cloud(
        self,
        query: str,
        *,
        account: str | None = None,
        audio_tags: list[str] | None = None,
        page_token: str | None = None,
        page_size: int = 20,
    ) -> dict[str, Any]:
        profile = self._resolve_profile(account)
        req = encode_search_req(
            query,
            audio_tags=audio_tags,
            page_token=page_token,
            page_size=page_size,
        )
        raw = self.rpc(PLAYBACK_SERVICE, "Search", req, account=profile.alias)
        res = parse_search_response(raw)
        for rec in res["recordings"]:
            rec["account"] = profile.alias
            rec["account_email"] = profile.email
        res["account"] = profile.alias
        res["account_email"] = profile.email
        return res

    def search_in_recording_cloud(
        self,
        recording_id: str,
        query: str,
        *,
        account: str | None = None,
        audio_tags: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        profile = self._resolve_profile(account)
        req = encode_single_recording_search_req(recording_id, query, audio_tags=audio_tags)
        raw = self.rpc(PLAYBACK_SERVICE, "SingleRecordingSearch", req, account=profile.alias)
        return parse_single_search_response(raw)

    def get_share_list(self, recording_id: str, *, account: str | None = None) -> Any:
        profile = self._resolve_profile(account)
        return self.rpc(
            PLAYBACK_SERVICE,
            "GetShareList",
            encode_recording_id_req(recording_id),
            account=profile.alias,
        )

    # ------------------------------------------------------------------
    # PlaybackService & EditingService Write Methods
    # ------------------------------------------------------------------

    def update_recording_title(
        self, recording_id: str, new_title: str, *, account: str | None = None
    ) -> Any:
        profile = self._resolve_profile(account)
        return self.rpc(
            PLAYBACK_SERVICE,
            "UpdateRecordingTitle",
            encode_update_title_req(recording_id, new_title),
            account=profile.alias,
        )

    def update_recording_labels(
        self,
        recording_id: str,
        *,
        add_labels: list[str] | None = None,
        remove_labels: list[str] | None = None,
        account: str | None = None,
    ) -> Any:
        profile = self._resolve_profile(account)
        req = encode_update_labels_req(
            recording_id, add_labels=add_labels, remove_labels=remove_labels
        )
        return self.rpc(PLAYBACK_SERVICE, "UpdateRecordingLabels", req, account=profile.alias)

    def change_share_state(
        self, recording_id: str, state: str, *, account: str | None = None
    ) -> Any:
        profile = self._resolve_profile(account)
        req = encode_change_share_state_req(recording_id, state)
        return self.rpc(PLAYBACK_SERVICE, "ChangeShareState", req, account=profile.alias)

    def delete_recordings(
        self, recording_ids: list[str], *, account: str | None = None
    ) -> Any:
        profile = self._resolve_profile(account)
        req = encode_delete_recordings_req(recording_ids)
        return self.rpc(PLAYBACK_SERVICE, "DeleteRecordingList", req, account=profile.alias)

    def rename_speaker(
        self, recording_id: str, speaker_id: int, new_name: str, *, account: str | None = None
    ) -> Any:
        profile = self._resolve_profile(account)
        req = encode_rename_speaker_req(recording_id, speaker_id, new_name)
        return self.rpc(EDITING_SERVICE, "RenameSpeaker", req, account=profile.alias)

    # ------------------------------------------------------------------
    # Streaming Audio Download (.m4a)
    # ------------------------------------------------------------------

    def build_download_url(
        self,
        recording_id: str,
        *,
        audio_url: str | None = None,
        authuser: int = 0,
        download: bool = True,
    ) -> str:
        base = (audio_url or f"https://usercontent.recorder.google.com/download/playback/{recording_id}").strip()
        sep = "&" if "?" in base else "?"
        params: list[str] = []
        if download and "download=" not in base:
            params.append("download=true")
        if authuser and "authuser=" not in base:
            params.append(f"authuser={int(authuser)}")
        return base + (sep + "&".join(params) if params else "")

    def download_audio_file(
        self,
        recording_id: str,
        dest_path: Path | str,
        *,
        account: str | None = None,
        audio_url: str | None = None,
        preserve_mtime_epoch: float | None = None,
    ) -> dict[str, Any]:
        """Atomically stream the `.m4a` recording from `usercontent.recorder.google.com`."""
        profile = self._resolve_profile(account)
        target = Path(dest_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        part_path = target.with_suffix(target.suffix + ".part")

        for attempt in range(2):
            cookies_list = self.store.load_cookies_list(profile)
            jar = build_httpx_cookies(cookies_list)
            url = self.build_download_url(
                recording_id,
                audio_url=audio_url,
                authuser=profile.authuser,
                download=True,
            )
            headers = {
                "Referer": f"{RECORDER_ORIGIN}/",
                "User-Agent": USER_AGENT,
            }
            bytes_written = 0
            with httpx.Client(cookies=jar, follow_redirects=True, timeout=120.0) as http:
                with http.stream("GET", url, headers=headers) as resp:
                    if resp.status_code == 401 and attempt == 0:
                        if probe_recorder_reachability(timeout=5.0):
                            profile = self._try_silent_refresh(profile)
                            continue
                        raise RecorderAPIError("Google Recorder is unreachable (offline).", status_code=503)
                    if resp.status_code >= 400:
                        raise RecorderAPIError(
                            f"Audio download failed for {recording_id} with HTTP {resp.status_code}.",
                            status_code=resp.status_code,
                        )
                    ctype = resp.headers.get("content-type", "")
                    if "text/html" in ctype.lower():
                        if attempt == 0:
                            profile = self._try_silent_refresh(profile)
                            continue
                        raise RecorderAPIError(
                            f"Audio download returned HTML login page for {recording_id}. Session expired.",
                            status_code=401,
                        )
                    with part_path.open("wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=131_072):
                            if chunk:
                                fh.write(chunk)
                                bytes_written += len(chunk)

            if bytes_written == 0:
                part_path.unlink(missing_ok=True)
                raise RecorderAPIError(f"Audio download for {recording_id} returned 0 bytes.")

            os.replace(part_path, target)
            if preserve_mtime_epoch and preserve_mtime_epoch > 0:
                try:
                    os.utime(target, (preserve_mtime_epoch, preserve_mtime_epoch))
                except OSError:
                    pass

            return {
                "path": str(target),
                "bytes": bytes_written,
                "content_type": ctype,
            }

        raise RecorderAPIError(f"Audio download failed for {recording_id} after session refresh.", status_code=401)
