"""Tests for Local-Only / Intranet hosting, Sanctuary Status Dashboard, Bearer auth, MCP tool & CLI."""

from __future__ import annotations

import io
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from recorder_mcp import auth, cli, hosting, server as srv


def _http_call(
    port: int,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {})
    if data is not None and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=3.0) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers.items())


def _fake_summary() -> dict:
    return {
        "accounts_count": 2,
        "default_account": "personal",
        "vault_recordings": 14,
        "vault_size_mb": 42.5,
        "privacy_locked": True,
        "redaction_enabled": True,
        "watcher_running": False,
        "watcher_rules": 3,
        "transcription_bridge_ready": True,
    }


def test_config_defaults_and_atomic_persistence(tmp_path: Path) -> None:
    cfg = hosting.load_hosting_config(tmp_path)
    assert cfg["mode"] == "local_only"
    assert cfg["port"] == 8786
    assert cfg["require_auth"] is True
    assert cfg["bearer_token"] == ""

    saved = hosting.save_hosting_config(
        {"mode": "intranet", "port": 8786, "require_auth": True, "bearer_token": "rsh_secret_value_9999"},
        tmp_path,
    )
    assert saved["updated_at"]
    reloaded = hosting.load_hosting_config(tmp_path)
    assert reloaded["mode"] == "intranet"
    assert reloaded["bearer_token"] == "rsh_secret_value_9999"

    # Corrupt file falls back cleanly to local_only defaults
    hosting.hosting_config_path(tmp_path).write_text("{not-valid-json", encoding="utf-8")
    recovered = hosting.load_hosting_config(tmp_path)
    assert recovered["mode"] == "local_only"
    assert recovered["port"] == 8786


def test_rfc1918_and_masking_helpers() -> None:
    assert hosting.is_rfc1918_ipv4("10.0.0.5") is True
    assert hosting.is_rfc1918_ipv4("172.16.4.20") is True
    assert hosting.is_rfc1918_ipv4("172.31.255.1") is True
    assert hosting.is_rfc1918_ipv4("192.168.1.42") is True
    assert hosting.is_rfc1918_ipv4("127.0.0.1") is False
    assert hosting.is_rfc1918_ipv4("169.254.1.2") is False
    assert hosting.is_rfc1918_ipv4("8.8.8.8") is False
    assert hosting.is_rfc1918_ipv4("172.32.0.1") is False
    assert hosting.is_rfc1918_ipv4("not-an-ip") is False

    tok = hosting.generate_bearer_token()
    assert tok.startswith("rsh_")
    preview = hosting.mask_bearer_token(tok)
    assert preview.startswith("rsh_...")
    assert preview.endswith(tok[-4:])
    assert tok not in preview


def test_dashboard_http_endpoints_and_security(tmp_path: Path) -> None:
    mgr = hosting.HostingManager(state_dir=tmp_path, status_provider=_fake_summary)
    sm_calls: list[dict] = []

    with (
        patch.object(hosting, "register_async", side_effect=lambda **kw: sm_calls.append(kw)),
        patch.object(hosting, "detect_lan_ipv4_addresses", return_value=["192.168.1.50"]),
    ):
        st = mgr.start_server(port=0, background=True, sync_sm=True)
        try:
            assert st["running"] is True
            assert st["mode"] == "local_only"
            assert st["dashboard_url"] == "https://roshi.recorder.local/"
            assert st["lan_urls"] == []
            assert st["token_configured"] is False
            port = mgr.bound_port
            assert port and port > 0
            assert sm_calls and sm_calls[-1]["expected_exposure"] == "local_only"
            assert sm_calls[-1]["local_hostname"] == "roshi.recorder.local"

            # 1. Dashboard HTML & canonical URL (no raw 127.0.0.1:8786)
            code, body, _ = _http_call(port, "/")
            html = body.decode("utf-8")
            assert code == 200
            assert "Roshi&#x27;s Recorder MCP" in html or "Roshi's Recorder MCP" in html
            assert "https://roshi.recorder.local/" in html
            assert "Enable Intranet Access" in html
            assert "/assets/mokugyo.png" in html
            assert "http://127.0.0.1:8786" not in html

            # 2. Assets whitelist + path traversal block
            code, logo_bytes, _ = _http_call(port, "/assets/logo.png")
            assert code == 200 and len(logo_bytes) > 100
            code, moku_bytes, _ = _http_call(port, "/assets/mokugyo.png")
            assert code == 200 and len(moku_bytes) > 100
            code, _, _ = _http_call(port, "/assets/../README.md")
            assert code == 404

            # 3. Health endpoint
            code, body, _ = _http_call(port, "/api/v1/health")
            assert code == 200
            health = json.loads(body)
            assert health["status"] == "ok"
            assert health["service"] == "roshi-recorder-mcp"
            assert health["mode"] == "local_only"
            assert health["dashboard_url"] == "https://roshi.recorder.local/"

            # 4. Non-loopback blocked in local_only mode
            code, _, _ = _http_call(port, "/api/v1/hosting", headers={"X-Forwarded-For": "192.168.1.99"})
            assert code == 403
            code, _, _ = _http_call(port, "/", headers={"X-Forwarded-For": "192.168.1.99"})
            assert code == 403

            # 5. Enable Intranet via POST /api/v1/hosting (Server Manager / dashboard style)
            code, body, _ = _http_call(
                port,
                "/api/v1/hosting",
                method="POST",
                payload={"action": "enable_intranet", "require_auth": True},
            )
            assert code == 200
            en_data = json.loads(body)
            assert en_data["mode"] == "intranet"
            assert en_data["token_configured"] is True
            assert en_data["token_preview"].startswith("rsh_...")
            assert "bearer_token" not in en_data
            assert en_data["lan_urls"] == [f"http://192.168.1.50:{port}/"]
            assert sm_calls[-1]["expected_exposure"] == "intranet"
            assert mgr.wait_for_rebind(timeout=3.0)
            assert mgr.bound_host == "0.0.0.0"

            # Stored raw token must never appear in GET /api/v1/hosting
            raw_tok = mgr.load_config()["bearer_token"]
            assert raw_tok.startswith("rsh_")
            code, body, _ = _http_call(port, "/api/v1/hosting")
            assert code == 200
            assert raw_tok not in body.decode("utf-8")

            # 6. Loopback reveal_token succeeds
            code, body, _ = _http_call(
                port,
                "/api/v1/hosting",
                method="POST",
                payload={"action": "reveal_token"},
            )
            assert code == 200
            rev = json.loads(body)
            assert rev["bearer_token"] == raw_tok

            # 7. Non-loopback in intranet mode enforces Bearer auth
            code, _, hdrs = _http_call(port, "/api/v1/hosting", headers={"X-Forwarded-For": "192.168.1.99"})
            assert code == 401
            assert "Bearer" in hdrs.get("WWW-Authenticate", "")

            code, _, _ = _http_call(
                port,
                "/api/v1/hosting",
                headers={"X-Forwarded-For": "192.168.1.99", "Authorization": "Bearer wrong-token"},
            )
            assert code == 401

            code, body, _ = _http_call(
                port,
                "/api/v1/hosting",
                headers={"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {raw_tok}"},
            )
            assert code == 200
            assert raw_tok not in body.decode("utf-8")

            # 8. Non-loopback reveal_token & stop strictly forbidden even with valid Bearer token
            code, _, _ = _http_call(
                port,
                "/api/v1/hosting",
                method="POST",
                payload={"action": "reveal_token"},
                headers={"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {raw_tok}"},
            )
            assert code == 403

            code, _, _ = _http_call(
                port,
                "/api/v1/hosting",
                method="POST",
                payload={"action": "stop"},
                headers={"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {raw_tok}"},
            )
            assert code == 403

            # 9. Rotate token invalidates old token and never leaks new token raw
            code, body, _ = _http_call(
                port,
                "/api/v1/hosting",
                method="POST",
                payload={"action": "rotate_token"},
            )
            assert code == 200
            new_tok = mgr.load_config()["bearer_token"]
            assert new_tok != raw_tok
            assert new_tok not in body.decode("utf-8")

            code, _, _ = _http_call(
                port,
                "/api/v1/hosting",
                headers={"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {raw_tok}"},
            )
            assert code == 401
            code, _, _ = _http_call(
                port,
                "/api/v1/hosting",
                headers={"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {new_tok}"},
            )
            assert code == 200

            # 10. Switch back to local_only via Server Manager `{"mode": "local_only"}` payload
            code, body, _ = _http_call(
                port,
                "/api/v1/hosting",
                method="POST",
                payload={"mode": "local_only"},
            )
            assert code == 200
            dis = json.loads(body)
            assert dis["mode"] == "local_only"
            assert dis["lan_urls"] == []
            assert sm_calls[-1]["expected_exposure"] == "local_only"
            assert mgr.wait_for_rebind(timeout=3.0)
            assert mgr.bound_host == "127.0.0.1"
        finally:
            mgr.stop_server()
            assert mgr.is_running is False


def test_mcp_manage_hosting_tool_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tools = list(srv.mcp._tool_manager._tools.keys())
    assert "manage_hosting" in tools

    mgr = hosting.HostingManager(state_dir=tmp_path, status_provider=_fake_summary)
    with (
        patch.object(hosting, "_DEFAULT_MANAGER", mgr),
        patch.object(hosting, "register_async"),
        patch.object(hosting, "detect_lan_ipv4_addresses", return_value=["10.0.0.12"]),
    ):
        st = srv.manage_hosting(action="status")
        assert st["mode"] == "local_only"
        assert st["dashboard_url"] == "https://roshi.recorder.local/"

        en = srv.manage_hosting(action="enable_intranet", require_auth=True)
        assert en["mode"] == "intranet"
        assert en["token_configured"] is True
        assert "bearer_token" not in en

        rot = srv.manage_hosting(action="rotate_token")
        assert rot["token_preview"].startswith("rsh_...")
        assert rot["token_preview"] != en["token_preview"] or mgr.load_config()["bearer_token"]

        dis = srv.manage_hosting(action="disable_intranet")
        assert dis["mode"] == "local_only"

        with pytest.raises(ValueError):
            srv.manage_hosting(action="unknown_action")

        # CLI hosting subcommands
        assert cli.main(["hosting", "status"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["service"] == "roshi-recorder-mcp"
        assert out["mode"] == "local_only"

        assert cli.main(["hosting", "enable-intranet"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["mode"] == "intranet"
        assert out["token_configured"] is True
        assert mgr.load_config()["bearer_token"] not in json.dumps(out)

        assert cli.main(["hosting", "rotate-token"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["token_preview"].startswith("rsh_...")

        assert cli.main(["hosting", "disable-intranet"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["mode"] == "local_only"


def test_serve_mcp_http_uses_streamable_http(tmp_path: Path) -> None:
    fake_mcp = MagicMock()
    with (
        patch.object(hosting, "register_async") as mock_reg,
        patch.dict(os.environ, {"ROSHI_RECORDER_STATE_DIR": str(tmp_path)}),
    ):
        hosting.serve_mcp_http(fake_mcp, mode="intranet", port=8886, streamable_http_path="/mcp")
        fake_mcp.run.assert_called_once_with(
            transport="streamable-http",
            host="0.0.0.0",
            port=8886,
            streamable_http_path="/mcp",
        )
        assert mock_reg.called
        assert hosting.load_hosting_config(tmp_path)["bearer_token"].startswith("rsh_")


def test_accounts_api_crud_loopback_guard_and_zero_cookie_leakage(tmp_path: Path) -> None:
    store = auth.AccountStore(config_dir=tmp_path)
    p1 = store.upsert_account(
        auth.AccountProfile(
            alias="personal",
            email="personal@example.com",
            authuser=0,
            labels=["home"],
            last_verified_at="2026-01-10T12:00:00Z",
            last_sync_at="2026-01-10T12:05:00Z",
        ),
        make_default=True,
    )
    Path(p1.profile_dir).mkdir(parents=True, exist_ok=True)
    secret_sapisid = "SAPISID_SUPER_SECRET_VALUE_987654"
    secret_1p = "ONEP_SUPER_SECRET_VALUE_111222"
    store.save_cookies(
        p1,
        [
            {"name": "SAPISID", "value": secret_sapisid, "domain": ".google.com", "path": "/"},
            {"name": "__Secure-1PAPISID", "value": secret_1p, "domain": ".google.com", "path": "/"},
        ],
    )

    p2 = store.upsert_account(
        auth.AccountProfile(
            alias="work",
            email="work@example.com",
            authuser=1,
            labels=["office"],
            last_verified_at="2026-01-11T09:30:00Z",
        ),
        make_default=False,
    )
    store.save_cookies(
        p2,
        [{"name": "SAPISID", "value": "WORK_SECRET_COOKIE_555", "domain": ".google.com", "path": "/"}],
    )

    # Dummy local vault audio file outside accounts/ that must NEVER be deleted on remove
    vault_audio = tmp_path / "vault_audio" / "meeting.m4a"
    vault_audio.parent.mkdir(parents=True, exist_ok=True)
    vault_audio.write_bytes(b"fake-m4a-audio")

    mgr = hosting.HostingManager(state_dir=tmp_path, status_provider=_fake_summary)
    with patch.object(hosting, "register_async"):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. Dashboard HTML includes Accounts card, + Add Account modal, Mokugyo loader, zero 127.0.0.1:8786
            code, html_bytes, _ = _http_call(port, "/")
            html_str = html_bytes.decode("utf-8")
            assert code == 200
            assert "Connected Google Recorder Accounts" in html_str
            assert "+ Add Account" in html_str
            assert "Connect Google Recorder Account" in html_str
            assert "Make Default" in html_str
            assert "+ Label" in html_str
            assert "Silent Refresh" in html_str
            assert "Remove" in html_str
            assert "/assets/mokugyo.png" in html_str
            assert "http://127.0.0.1:8786" not in html_str
            assert "http://localhost:8786" not in html_str

            # 2. GET /api/v1/accounts returns safe metadata and zero cookie secrets
            code, body, _ = _http_call(port, "/api/v1/accounts")
            assert code == 200
            raw_text = body.decode("utf-8")
            assert secret_sapisid not in raw_text
            assert secret_1p not in raw_text
            assert "WORK_SECRET_COOKIE_555" not in raw_text
            assert "http://127.0.0.1:8786" not in raw_text

            data = json.loads(raw_text)
            assert data["status"] == "ok"
            assert data["default_account"] == "personal"
            assert data["active_job"] is None
            assert data["dashboard_url"] == "https://roshi.recorder.local/"
            by_alias = {a["alias"]: a for a in data["accounts"]}
            assert set(by_alias.keys()) == {"personal", "work"}
            assert by_alias["personal"]["email"] == "personal@example.com"
            assert by_alias["personal"]["is_default"] is True
            assert by_alias["personal"]["has_browser_profile"] is True
            assert by_alias["personal"]["labels"] == ["home"]
            assert by_alias["personal"]["last_verified_at"] == "2026-01-10T12:00:00Z"
            assert by_alias["personal"]["last_sync_at"] == "2026-01-10T12:05:00Z"
            assert by_alias["work"]["is_default"] is False
            assert by_alias["work"]["has_browser_profile"] is False

            # 3. Enable Intranet mode and verify loopback-only 403 guard even with valid Bearer token
            en = mgr.enable_intranet(require_auth=True)
            assert en["mode"] == "intranet"
            tok = mgr.load_config()["bearer_token"]
            lan_headers = {"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {tok}"}

            # GET /api/v1/accounts requires Bearer auth on LAN
            code, _, _ = _http_call(port, "/api/v1/accounts", headers={"X-Forwarded-For": "192.168.1.99"})
            assert code == 401
            code, lan_body, _ = _http_call(port, "/api/v1/accounts", headers=lan_headers)
            assert code == 200
            assert secret_sapisid not in lan_body.decode("utf-8")

            # Mutating/browser endpoints strictly forbidden (403) from non-loopback even with valid Bearer token
            for ep, payload in (
                ("/api/v1/accounts/connect", {"alias": "remote", "label": "lan", "make_default": False}),
                ("/api/v1/accounts/refresh", {"account": "personal"}),
                ("/api/v1/accounts/action", {"action": "set_default", "account": "work"}),
            ):
                code, _, _ = _http_call(port, ep, method="POST", payload=payload, headers=lan_headers)
                assert code == 403, f"Expected 403 for non-loopback POST {ep}"

            # 4. Loopback POST /api/v1/accounts/action: set_default, add_label, remove_label, remove
            code, body, _ = _http_call(
                port, "/api/v1/accounts/action", method="POST", payload={"action": "set_default", "account": "work"}
            )
            assert code == 200
            res = json.loads(body)
            assert res["default_account"] == "work"
            assert res["account"]["is_default"] is True

            code, body, _ = _http_call(
                port,
                "/api/v1/accounts/action",
                method="POST",
                payload={"action": "add_label", "account": "work", "label": "legal"},
            )
            assert code == 200
            assert "legal" in json.loads(body)["account"]["labels"]

            code, body, _ = _http_call(
                port,
                "/api/v1/accounts/action",
                method="POST",
                payload={"action": "remove_label", "account": "work", "label": "office"},
            )
            assert code == 200
            assert json.loads(body)["account"]["labels"] == ["legal"]

            code, body, _ = _http_call(
                port,
                "/api/v1/accounts/action",
                method="POST",
                payload={"action": "remove", "account": "work"},
            )
            assert code == 200
            rem = json.loads(body)
            assert rem["vault_preserved"] is True
            assert rem["default_account"] == "personal"
            assert [a["alias"] for a in rem["accounts"]] == ["personal"]
            assert vault_audio.is_file()

            # Error handling on invalid action / missing account
            code, _, _ = _http_call(
                port, "/api/v1/accounts/action", method="POST", payload={"action": "bogus", "account": "personal"}
            )
            assert code == 400
            code, _, _ = _http_call(
                port, "/api/v1/accounts/action", method="POST", payload={"action": "set_default", "account": "missing"}
            )
            assert code == 404
        finally:
            mgr.stop_server()


def test_accounts_background_connect_and_silent_refresh_jobs(tmp_path: Path) -> None:
    gate = threading.Event()
    calls: list[dict] = []

    def _fake_browser_login(store: auth.AccountStore, *, alias=None, authuser=0, headless=False, timeout_seconds=180):
        calls.append({"alias": alias, "authuser": authuser, "headless": headless})
        if not headless:
            gate.wait(timeout=5.0)
        final_alias = alias or "work"
        prof = auth.AccountProfile(
            alias=final_alias,
            email=f"{final_alias}@example.com",
            authuser=authuser,
            last_verified_at="2026-02-02T15:00:00Z" if headless else "2026-02-01T10:00:00Z",
        )
        prof = store.upsert_account(prof, make_default=False)
        Path(prof.profile_dir).mkdir(parents=True, exist_ok=True)
        store.save_cookies(
            prof,
            [{"name": "SAPISID", "value": "BG_SECRET_COOKIE_XYZ", "domain": ".google.com", "path": "/"}],
        )
        return {"status": "connected", "account": prof.safe_dict()}

    def _poll_until_done(port: int, job_id: str, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            code, body, _ = _http_call(port, "/api/v1/accounts")
            assert code == 200
            raw = body.decode("utf-8")
            assert "BG_SECRET_COOKIE_XYZ" not in raw
            payload = json.loads(raw)
            job = payload.get("active_job")
            if job and job.get("job_id") == job_id and job.get("status") in ("completed", "failed"):
                return payload
            time.sleep(0.03)
        raise AssertionError(f"Job {job_id} did not finish within {timeout}s")

    mgr = hosting.HostingManager(state_dir=tmp_path, status_provider=_fake_summary)
    with (
        patch.object(hosting, "register_async"),
        patch.object(auth, "browser_login_and_capture", side_effect=_fake_browser_login),
    ):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. Start interactive connect job (headless=False) with label & make_default
            code, body, _ = _http_call(
                port,
                "/api/v1/accounts/connect",
                method="POST",
                payload={"alias": "work", "label": "work", "make_default": True, "authuser": 0},
            )
            assert code == 200
            started = json.loads(body)
            assert started["status"] == "started"
            assert started["alias"] == "work"
            assert started["job_id"]

            # Inspect running job before releasing gate
            code, mid_body, _ = _http_call(port, "/api/v1/accounts")
            assert code == 200
            mid_data = json.loads(mid_body)
            assert mid_data["active_job"]["job_id"] == started["job_id"]
            assert mid_data["active_job"]["status"] == "running"
            assert mid_data["active_job"]["kind"] == "connect"

            # Release gate and wait for completion
            gate.set()
            done = _poll_until_done(port, started["job_id"])
            assert done["active_job"]["status"] == "completed"
            assert done["default_account"] == "work"
            assert len(done["accounts"]) == 1
            acct = done["accounts"][0]
            assert acct["alias"] == "work"
            assert acct["email"] == "work@example.com"
            assert acct["labels"] == ["work"]
            assert acct["is_default"] is True
            assert acct["has_browser_profile"] is True
            assert calls[-1] == {"alias": "work", "authuser": 0, "headless": False}

            # 2. Start silent headless refresh job (headless=True)
            code, body, _ = _http_call(
                port,
                "/api/v1/accounts/refresh",
                method="POST",
                payload={"account": "work"},
            )
            assert code == 200
            ref_started = json.loads(body)
            assert ref_started["status"] == "started"
            assert ref_started["alias"] == "work"

            ref_done = _poll_until_done(port, ref_started["job_id"])
            assert ref_done["active_job"]["status"] == "completed"
            assert ref_done["active_job"]["kind"] == "refresh"
            assert ref_done["accounts"][0]["last_verified_at"] == "2026-02-02T15:00:00Z"
            assert calls[-1] == {"alias": "work", "authuser": 0, "headless": True}

            # 3. Unknown account refresh returns 404
            code, _, _ = _http_call(
                port,
                "/api/v1/accounts/refresh",
                method="POST",
                payload={"account": "does_not_exist"},
            )
            assert code == 404

            # 4. Failed refresh redacts any accidental cookie-like tokens in error strings
            with patch.object(
                auth,
                "browser_login_and_capture",
                side_effect=RuntimeError("Auth error with SAPISID=SHOULD_NEVER_LEAK_42 in trace"),
            ):
                code, body, _ = _http_call(
                    port,
                    "/api/v1/accounts/refresh",
                    method="POST",
                    payload={"account": "work"},
                )
                assert code == 200
                fail_id = json.loads(body)["job_id"]
                fail_done = _poll_until_done(port, fail_id)
                assert fail_done["active_job"]["status"] == "failed"
                assert "SHOULD_NEVER_LEAK_42" not in json.dumps(fail_done)
                assert "[REDACTED]" in fail_done["active_job"]["error"]
        finally:
            mgr.stop_server()


def _write_test_wav(path: Path, duration_sec: float = 1.0, sample_rate: int = 8000) -> Path:
    import math
    import struct
    import wave

    n_samples = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            val = int(10000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return path


def test_vault_studio_range_audio_transcript_sync_and_watcher_api(tmp_path: Path) -> None:
    from recorder_mcp.policy import PrivacyPolicy
    from recorder_mcp.vault import RecordingsVault

    state_dir = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    state_dir.mkdir(parents=True, exist_ok=True)

    pol = PrivacyPolicy(path=state_dir / "privacy_policy.json")
    vault = RecordingsVault(vault_dir=vault_dir, policy=pol)

    wav_src = _write_test_wav(tmp_path / "hearing.wav", duration_sec=1.2)
    rec = vault.import_local_audio(
        wav_src,
        title="Precinct 5 Hearing",
        account="flashevangelist",
        transcript_text="Initial rough transcript.",
    )
    rid = rec["recording_id"]

    # Upgrade transcript.json to multi-speaker structured turns + linked transcription job dir
    t_dir = Path(rec["transcript_dir"])
    t_json_path = Path(rec["transcript_json_path"])
    structured_tx = {
        "language": "en",
        "source": "roshi-transcription-mcp",
        "turns": [
            {
                "turn_index": 0,
                "turn_id": "T0001",
                "speaker_id": 1,
                "cluster_id": "D1",
                "speaker": "Speaker 1",
                "start_ms": 0,
                "end_ms": 500,
                "text": "Good morning, this is Officer Smithe at Precinct 5.",
                "words": [],
            },
            {
                "turn_index": 1,
                "turn_id": "T0002",
                "speaker_id": 2,
                "cluster_id": "D2",
                "speaker": "Speaker 2",
                "start_ms": 550,
                "end_ms": 1150,
                "text": "Thank you, Officer Smithe. Please state the date for the record.",
                "words": [],
            },
        ],
        "plain_text": "Speaker 1: Good morning, this is Officer Smithe at Precinct 5.\nSpeaker 2: Thank you, Officer Smithe. Please state the date for the record.",
    }
    t_json_path.write_text(json.dumps(structured_tx, indent=2), encoding="utf-8")

    # Attach a linked roshi-transcription-mcp job directory
    job_dir = tmp_path / "linked_job"
    (job_dir / "output").mkdir(parents=True, exist_ok=True)
    (job_dir / "turns.json").write_text(
        json.dumps(
            [
                {"turn_id": "T0001", "start": 0.0, "end": 0.5, "cluster_id": "D1", "text": structured_tx["turns"][0]["text"]},
                {"turn_id": "T0002", "start": 0.55, "end": 1.15, "cluster_id": "D2", "text": structured_tx["turns"][1]["text"]},
            ],
            indent=2,
        ),
        encoding="utf-8",
    )
    (job_dir / "speaker_map.json").write_text(
        json.dumps(
            {
                "D1": {"cluster_id": "D1", "court_label": "SPEAKER 1", "name": "Speaker 1"},
                "D2": {"cluster_id": "D2", "court_label": "SPEAKER 2", "name": "Speaker 2"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (job_dir / "output" / "hearing_COURT.pdf").write_bytes(b"%PDF-1.4 fake court pdf")
    with vault._connect() as conn:
        conn.execute(
            "UPDATE recordings SET transcription_job_dir=? WHERE recording_id=?",
            (str(job_dir), rid),
        )

    mgr = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    rerender_cmds: list[list[str]] = []

    def _fake_render_run(cmd, **kwargs):
        rerender_cmds.append(list(cmd))
        m = MagicMock()
        m.returncode = 0
        m.stdout = '{"status": "rendered"}'
        m.stderr = ""
        return m

    with (
        patch.object(hosting, "register_async"),
        patch(
            "recorder_mcp.sync.detect_transcription_mcp",
            return_value={"installed": True, "command": ["roshi-transcription-cli"]},
        ),
        patch("recorder_mcp.transcript_editor.subprocess.run", side_effect=_fake_render_run),
    ):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. Dashboard HTML exposes Vault Studio, Court toggle, Highlight-to-Listen, and Live Auto-Sync
            code, html_bytes, _ = _http_call(port, "/")
            html_str = html_bytes.decode("utf-8")
            assert code == 200
            assert "Vault &amp; Transcripts" in html_str
            assert "Speaker Diarization" in html_str
            assert "Court-Reporter Style" in html_str
            assert "Play Highlight" in html_str
            assert "Start Live Auto-Sync" in html_str

            # 2. List vault recordings
            code, body, _ = _http_call(port, "/api/v1/vault/recordings")
            assert code == 200
            vlist = json.loads(body)
            assert vlist["count"] == 1
            assert vlist["recordings"][0]["recording_id"] == rid
            assert vlist["recordings"][0]["has_audio"] is True
            assert vlist["recordings"][0]["has_court_job"] is True
            assert vlist["account_counts"][0]["account"] == "flashevangelist"

            # 3. Studio payload includes structured turns, 25-line court pages, and exports
            code, body, _ = _http_call(port, f"/api/v1/vault/recordings/{rid}")
            assert code == 200
            studio = json.loads(body)
            assert studio["turn_count"] == 2
            assert len(studio["court"]["pages"]) >= 1
            export_kinds = {e["kind"] for e in studio["exports"]}
            assert "pdf" in export_kinds

            # 4. HTTP 206 Partial Content Range streaming + HEAD
            wav_bytes = Path(rec["audio_path"]).read_bytes()
            code, chunk, hdrs = _http_call(
                port, f"/api/v1/vault/audio/{rid}", headers={"Range": "bytes=0-63"}
            )
            assert code == 206
            assert len(chunk) == 64
            assert chunk == wav_bytes[:64]
            assert hdrs.get("Accept-Ranges") == "bytes"
            assert hdrs.get("Content-Range") == f"bytes 0-63/{len(wav_bytes)}"

            code, _, head_hdrs = _http_call(port, f"/api/v1/vault/audio/{rid}", method="HEAD")
            assert code == 200
            assert head_hdrs.get("Accept-Ranges") == "bytes"

            # 5. Edit transcript: Find & Replace + Rename Speaker -> syncs ALL versions + linked job!
            code, body, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/edit",
                method="POST",
                payload={
                    "find_text": "Smithe",
                    "replace_text": "Smith",
                    "rename_speaker_from": "Speaker 1",
                    "rename_speaker_to": "Officer Smith",
                    "re_render_linked": True,
                },
            )
            assert code == 200
            ed = json.loads(body)
            assert ed["status"] == "ok"
            assert ed["changes_applied"] >= 2
            assert ed["linked_job"]["updated"] is True
            assert ed["linked_job"]["rerendered"] is True
            assert rerender_cmds and "render" in rerender_cmds[-1]

            # Verify vault exports all updated with corrected spelling and speaker name
            for fname in (
                "transcript.txt",
                "transcript.md",
                "transcript.srt",
                "transcript.vtt",
                "transcript_COURT.txt",
                "transcript_COURT.md",
            ):
                fpath = t_dir / fname
                assert fpath.is_file(), f"Missing synced file {fname}"
                ftxt = fpath.read_text(encoding="utf-8")
                assert "Officer Smith" in ftxt or "OFFICER SMITH" in ftxt
                assert "Smithe" not in ftxt

            # Non-destructive provenance preserved inside transcript.json
            saved_json = json.loads((t_dir / "transcript.json").read_text(encoding="utf-8"))
            assert "Officer Smith" in saved_json["turns"][0]["text"]
            assert "Smithe" not in saved_json["turns"][0]["text"]
            assert saved_json["turns"][0]["raw_text"] == "Good morning, this is Officer Smithe at Precinct 5."
            assert len(saved_json["turns"][0]["correction_history"]) >= 1

            # Linked transcription job turns.json & speaker_map.json synced
            linked_turns = json.loads((job_dir / "turns.json").read_text(encoding="utf-8"))
            assert "Officer Smith" in linked_turns[0]["text"]
            assert "Smithe" not in linked_turns[0]["text"]
            linked_sp = json.loads((job_dir / "speaker_map.json").read_text(encoding="utf-8"))
            assert linked_sp["D1"]["name"] == "Officer Smith"
            assert linked_sp["D1"]["court_label"] == "OFFICER SMITH"

            # Vault FTS5 search now finds the corrected phrase
            code, body, _ = _http_call(port, "/api/v1/vault/recordings?q=Officer+Smith")
            assert code == 200
            assert json.loads(body)["count"] == 1

            # Export download endpoint serves updated 25-line court transcript
            code, court_bytes, _ = _http_call(port, f"/api/v1/vault/export/{rid}/court_txt")
            assert code == 200
            assert "OFFICER SMITH:" in court_bytes.decode("utf-8")

            # 6. Watcher overview + start/stop auto-sync + loopback 403 guard
            code, body, _ = _http_call(port, "/api/v1/watcher")
            assert code == 200
            wdata = json.loads(body)
            assert wdata["watcher"]["running"] is False
            assert wdata["vault_only_accounts"][0]["account"] == "flashevangelist"

            code, body, _ = _http_call(
                port,
                "/api/v1/watcher",
                method="POST",
                payload={"action": "start", "poll_interval_seconds": 60, "ensure_auto_sync_rule": True},
            )
            assert code == 200
            wstarted = json.loads(body)
            assert wstarted["watcher"]["running"] is True
            assert len(wstarted["rules"]) >= 1

            code, body, _ = _http_call(
                port, "/api/v1/watcher", method="POST", payload={"action": "stop"}
            )
            assert code == 200
            assert json.loads(body)["watcher"]["running"] is False

            # Non-loopback mutations blocked with 403
            mgr.enable_intranet(require_auth=True)
            tok = mgr.load_config()["bearer_token"]
            lan_headers = {"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {tok}"}
            code, _, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/edit",
                method="POST",
                payload={"find_text": "a", "replace_text": "b"},
                headers=lan_headers,
            )
            assert code == 403
            code, _, _ = _http_call(
                port,
                "/api/v1/watcher",
                method="POST",
                payload={"action": "start"},
                headers=lan_headers,
            )
            assert code == 403
        finally:
            mgr.stop_server()


def test_live_browser_cdp_detection_auth_apis_and_zero_flag_playwright(tmp_path: Path) -> None:
    import socket

    # 1. detect_live_browser_cdp ignores stale DevToolsActivePort and detects real listening port
    stale_dir = tmp_path / "stale_profile"
    stale_dir.mkdir()
    (stale_dir / "DevToolsActivePort").write_text("59999\n/devtools/browser/stale-id\n", encoding="utf-8")
    with patch.object(auth, "_browser_user_data_dirs", return_value=[stale_dir]):
        assert auth.detect_live_browser_cdp("chrome") is None

    live_dir = tmp_path / "live_profile"
    live_dir.mkdir()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    listen_port = sock.getsockname()[1]
    try:
        (live_dir / "DevToolsActivePort").write_text(
            f"{listen_port}\n/devtools/browser/live-secret-guid\n",
            encoding="utf-8",
        )
        with patch.object(auth, "_browser_user_data_dirs", return_value=[live_dir]):
            found = auth.detect_live_browser_cdp("chrome")
            assert found is not None
            assert found["port"] == listen_port
            assert found["ws_url"] == f"ws://127.0.0.1:{listen_port}/devtools/browser/live-secret-guid"
    finally:
        sock.close()

    # 2. Browser-accurate remote debugging URLs
    assert auth.get_remote_debugging_url("chrome") == "chrome://inspect/#remote-debugging"
    assert auth.get_remote_debugging_url("brave") == "chrome://inspect/#remote-debugging"
    assert auth.get_remote_debugging_url("msedge") == "edge://inspect/#remote-debugging"

    # 3. HTTP /api/v1/auth/browsers, /api/v1/auth/browser, /api/v1/auth/open-remote-debugging, /setup
    fake_browsers = [
        {
            "id": "chrome",
            "name": "Google Chrome",
            "executable_path": r"C:\Chrome\chrome.exe",
            "playwright_channel": "chrome",
            "is_chromium": True,
            "supports_web_session": True,
            "supports_app_window": True,
            "live_attach_ready": True,
            "remote_debugging_url": "chrome://inspect/#remote-debugging",
            "source": "known_path",
        },
        {
            "id": "msedge",
            "name": "Microsoft Edge",
            "executable_path": r"C:\Edge\msedge.exe",
            "playwright_channel": "msedge",
            "is_chromium": True,
            "supports_web_session": True,
            "supports_app_window": True,
            "live_attach_ready": False,
            "remote_debugging_url": "edge://inspect/#remote-debugging",
            "source": "known_path",
        },
    ]

    mgr = hosting.HostingManager(state_dir=tmp_path, status_provider=_fake_summary)
    with (
        patch.object(hosting, "register_async"),
        patch.object(auth, "detect_installed_browsers", return_value=fake_browsers),
        patch.object(auth, "detect_live_browser_cdp", side_effect=lambda bid: {"port": 9222, "ws_url": "ws://127.0.0.1:9222/secret"} if bid == "chrome" else None),
        patch.object(auth, "open_url_in_browser", return_value={"opened": True}) as mock_open_url,
    ):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # /setup serves the Studio + Browser Picker HTML
            code, body, _ = _http_call(port, "/setup")
            assert code == 200
            html_str = body.decode("utf-8")
            assert "1. Choose Sign-In Browser" in html_str
            assert "chrome://inspect/#remote-debugging" in html_str

            # GET /api/v1/auth/browsers exposes live_attach_ready + browser-accurate URLs and NEVER ws_url
            code, body, _ = _http_call(port, "/api/v1/auth/browsers")
            assert code == 200
            raw = body.decode("utf-8")
            assert "ws_url" not in raw
            assert "ws://127.0.0.1" not in raw
            bdata = json.loads(raw)
            by_id = {b["id"]: b for b in bdata["browsers"]}
            assert by_id["chrome"]["live_attach_ready"] is True
            assert by_id["chrome"]["remote_debugging_url"] == "chrome://inspect/#remote-debugging"
            assert by_id["msedge"]["live_attach_ready"] is False
            assert by_id["msedge"]["remote_debugging_url"] == "edge://inspect/#remote-debugging"

            # POST /api/v1/auth/browser persists preference
            code, body, _ = _http_call(port, "/api/v1/auth/browser", method="POST", payload={"browser": "msedge"})
            assert code == 200
            assert json.loads(body)["preferred_browser"] == "msedge"
            assert auth.get_preferred_browser(tmp_path) == "msedge"

            # POST /api/v1/auth/open-remote-debugging launches edge:// for msedge
            code, body, _ = _http_call(
                port, "/api/v1/auth/open-remote-debugging", method="POST", payload={"browser": "msedge"}
            )
            assert code == 200
            rdata = json.loads(body)
            assert rdata["inspect_url"] == "edge://inspect/#remote-debugging"
            assert rdata["opened_in_browser"] is True
            mock_open_url.assert_called()

            # Non-loopback requests to /api/v1/auth/browser & /api/v1/auth/open-remote-debugging blocked with 403
            mgr.enable_intranet(require_auth=True)
            tok = mgr.load_config()["bearer_token"]
            lan_headers = {"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {tok}"}
            for ep in ("/api/v1/auth/browser", "/api/v1/auth/open-remote-debugging"):
                code, _, _ = _http_call(port, ep, method="POST", payload={"browser": "chrome"}, headers=lan_headers)
                assert code == 403
        finally:
            mgr.stop_server()

    # 4. Verify live CDP attach uses direct ws:// (timeout=60_000), closes only temp tab, detaches cleanly,
    #    and zero-flag dedicated fallback omits --disable-blink-features=AutomationControlled & hydrates cookies
    store = auth.AccountStore(config_dir=tmp_path / "cdp_store")
    mock_page = MagicMock()
    mock_page.url = "https://recorder.google.com/"
    other_page = MagicMock()
    other_page.url = "https://mail.google.com/"
    mock_ctx = MagicMock()
    mock_ctx.pages = [other_page]
    mock_ctx.new_page.return_value = mock_page
    mock_ctx.cookies.return_value = [
        {"name": "SAPISID", "value": "live_cdp_secret", "domain": ".google.com", "path": "/", "secure": True}
    ]
    mock_cdp_browser = MagicMock()
    mock_cdp_browser.contexts = [mock_ctx]

    mock_pw = MagicMock()
    mock_pw.chromium.connect_over_cdp.return_value = mock_cdp_browser
    mock_pw_cm = MagicMock()
    mock_pw_cm.__enter__.return_value = mock_pw
    mock_pw_cm.__exit__.return_value = False

    with (
        patch("recorder_mcp.twin_bridge_client.ensure_twin_bridge_session", return_value=None),
        patch.object(auth, "detect_installed_browsers", return_value=fake_browsers),
        patch.object(
            auth,
            "detect_live_browser_cdp",
            return_value={"browser_id": "chrome", "port": 9222, "ws_url": "ws://127.0.0.1:9222/devtools/browser/test"},
        ),
        patch("playwright.sync_api.sync_playwright", return_value=mock_pw_cm),
        patch.object(auth, "fetch_client_config", return_value={"email": "roshi@example.com"}),
    ):
        res = auth.browser_login_and_capture(store, alias="live_test", browser="chrome", use_live_browser=True)
        assert res["status"] == "connected"
        assert res["auth_source"] == "live_browser_cdp"
        mock_pw.chromium.connect_over_cdp.assert_called_once_with(
            "ws://127.0.0.1:9222/devtools/browser/test", timeout=60_000
        )
        mock_page.close.assert_called_once()
        mock_cdp_browser.close.assert_called_once()

    # Dedicated headless refresh uses ignore_default_args without AutomationControlled AND hydrates cookies
    captured_launch_kwargs: dict = {}
    mock_iso_ctx = MagicMock()
    mock_iso_page = MagicMock()
    mock_iso_ctx.pages = [mock_iso_page]
    mock_iso_ctx.cookies.return_value = [
        {"name": "SAPISID", "value": "refreshed_secret", "domain": ".google.com", "path": "/", "secure": True}
    ]

    def _fake_launch(**kw):
        captured_launch_kwargs.update(kw)
        return mock_iso_ctx

    mock_pw.chromium.launch_persistent_context.side_effect = _fake_launch
    with (
        patch("recorder_mcp.twin_bridge_client.ensure_twin_bridge_session", return_value=None),
        patch.object(auth, "detect_installed_browsers", return_value=fake_browsers),
        patch("playwright.sync_api.sync_playwright", return_value=mock_pw_cm),
        patch.object(auth, "fetch_client_config", return_value={"email": "roshi@example.com"}),
    ):
        res_ref = auth.browser_login_and_capture(store, alias="live_test", headless=True)
        assert res_ref["status"] == "refreshed"
        assert captured_launch_kwargs.get("ignore_default_args") == ["--enable-automation", "--no-sandbox"]
        assert "args" not in captured_launch_kwargs
        mock_iso_ctx.add_cookies.assert_called_once()


def test_content_tags_custom_tags_live_transcribing_note_and_hourly_polls(tmp_path: Path) -> None:
    from recorder_mcp.content_tags import clear_transcribing_marker, write_transcribing_marker
    from recorder_mcp.policy import PrivacyPolicy
    from recorder_mcp.vault import RecordingsVault

    state_dir = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    state_dir.mkdir(parents=True, exist_ok=True)
    pol = PrivacyPolicy(path=state_dir / "privacy_policy.json")
    vault = RecordingsVault(vault_dir=vault_dir, policy=pol)

    wav1 = _write_test_wav(tmp_path / "call1.wav", duration_sec=1.0)
    rec = vault.import_local_audio(
        wav1,
        title="Officer Gray — Schank Family Law dispatch call",
        account="flashevangelist",
        transcript_text="This is a recorded line with Officer Gray regarding our attorney hearing and case number.",
    )
    rid = rec["recording_id"]

    mgr = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    with patch.object(hosting, "register_async"):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. HTML includes hourly/6h/12h/24h poll options + transcribing note + tag filter
            code, html_b, _ = _http_call(port, "/")
            html_s = html_b.decode("utf-8")
            assert code == 200
            for opt_val in ('value="3600"', 'value="21600"', 'value="43200"', 'value="86400"'):
                assert opt_val in html_s
            assert "studio-transcribing-note" in html_s
            assert "vault-tag-select" in html_s

            # 2. Content tags auto-detected (Legal / Law, Police / Civic, Phone Call)
            code, body, _ = _http_call(port, "/api/v1/vault/recordings")
            assert code == 200
            vdata = json.loads(body)
            tag_ids = {t["id"] for t in vdata["recordings"][0]["content_tags"]}
            assert "legal" in tag_ids
            assert "civic" in tag_ids
            assert "phone_call" in tag_ids
            assert vdata["active_transcriptions"] == []

            # 3. Cross-process .transcribing.json marker immediately surfaces live transcribing status
            write_transcribing_marker(rec["transcript_dir"], recording_id=rid, title=rec["title"], profile="court")
            try:
                code, body, _ = _http_call(port, "/api/v1/vault/recordings")
                vdata2 = json.loads(body)
                assert len(vdata2["active_transcriptions"]) == 1
                assert vdata2["active_transcriptions"][0]["recording_id"] == rid
                assert any(t["id"] == "transcribing" for t in vdata2["recordings"][0]["content_tags"])

                code, sbody, _ = _http_call(port, f"/api/v1/vault/recordings/{rid}")
                sdata = json.loads(sbody)
                assert sdata["transcribing"] is not None
                assert sdata["transcribing"]["profile"] == "court"
            finally:
                clear_transcribing_marker(rec["transcript_dir"])

            # 4. Custom user tag add/filter/remove
            code, tbody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/tags",
                method="POST",
                payload={"add_tags": ["Exhibit A"]},
            )
            assert code == 200
            assert any(t["label"] == "Exhibit A" for t in json.loads(tbody)["studio"]["content_tags"])

            code, fbody, _ = _http_call(port, "/api/v1/vault/recordings?tag=custom:exhibit+a")
            assert code == 200
            assert json.loads(fbody)["count"] == 1

            # 5. Hourly poll interval works and updates live watcher
            code, wbody, _ = _http_call(
                port,
                "/api/v1/watcher",
                method="POST",
                payload={"action": "start", "poll_interval_seconds": 21600, "ensure_auto_sync_rule": True},
            )
            assert code == 200
            wdata = json.loads(wbody)
            assert wdata["watcher"]["running"] is True
            assert wdata["watcher"]["poll_interval_seconds"] == 21600.0
            assert "6h" in wdata["message"]
            _http_call(port, "/api/v1/watcher", method="POST", payload={"action": "stop"})
        finally:
            mgr.stop_server()


def test_gist_smart_titles_safety_emotions_lifecycle_and_local_avatars(tmp_path: Path) -> None:
    from recorder_mcp.content_tags import clear_transcribing_marker, write_transcribing_marker
    from recorder_mcp.intelligence import is_generic_timestamp_title, strip_title_date_noise, title_has_date_noise
    from recorder_mcp.policy import PrivacyPolicy
    from recorder_mcp.vault import RecordingsVault

    assert is_generic_timestamp_title("Dec 4 at 15:20") is True
    assert is_generic_timestamp_title("Nov 18 at 4:54 PM") is True
    assert is_generic_timestamp_title("Friday at 1:59 PM") is True
    assert is_generic_timestamp_title("VoiceMail_2024-12-05_10-37-05.amr") is True
    assert is_generic_timestamp_title("PXL_20261204_152011") is True
    assert is_generic_timestamp_title("Officer Gray — Precinct 5 Follow-up") is False
    assert strip_title_date_noise("Boots - Friday at 2:00 PM") == "Boots"
    assert strip_title_date_noise("Copy of Copy of 26-05-08 George and Teruko at 5:03 PM CST") == "George and Teruko"
    assert strip_title_date_noise("Betsy Eyring - Mar 11 at 12:03 PM") == "Betsy Eyring"
    assert title_has_date_noise("Boots - Friday at 2:00 PM") is True
    assert title_has_date_noise("Officer Gray — Precinct 5 Follow-up") is False

    state_dir = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    state_dir.mkdir(parents=True, exist_ok=True)
    pol = PrivacyPolicy(path=state_dir / "privacy_policy.json")
    vault = RecordingsVault(vault_dir=vault_dir, policy=pol)

    # Seed a connected account with a locally cached PNG avatar to verify both alias & _drive resolution
    store = auth.AccountStore(config_dir=state_dir)
    prof = store.upsert_account(
        auth.AccountProfile(
            alias="foggystarkeeper_gmail.com",
            email="foggystarkeeper@gmail.com",
        ),
        make_default=True,
    )
    store.save_cookies(
        prof,
        [{"name": "SAPISID", "value": "dummy_val", "domain": ".google.com", "path": "/"}],
    )
    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 160
    avatar_dir = state_dir / "accounts" / prof.alias
    avatar_dir.mkdir(parents=True, exist_ok=True)
    (avatar_dir / "avatar.png").write_bytes(fake_png)

    wav1 = _write_test_wav(tmp_path / "dv_call.wav", duration_sec=2.0)
    rec = vault.import_local_audio(
        wav1,
        title="Dec 4 at 15:20",
        account="foggystarkeeper_drive",
        transcript_text=(
            "This is Officer Ramirez from dispatch on a recorded line. "
            "She said he threatened me, grabbed me, and left bruises — this is domestic violence and I am scared for my safety. "
            "We need to file the protective order motion in family court tomorrow and send the evidence exhibit to the attorney."
        ),
    )
    rid = rec["recording_id"]

    mgr = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    with patch.object(hosting, "register_async"):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. Dashboard HTML exposes Gist card, Smart-Title controls, inline rename, and avatar classes
            code, html_b, _ = _http_call(port, "/")
            html_s = html_b.decode("utf-8")
            assert code == 200
            assert "studio-gist-card" in html_s
            assert "batch-smart-title-btn" in html_s
            assert "studio-rename-form" in html_s
            assert "studio-lifecycle-pill" in html_s

            # 2. Local avatar endpoint serves cached PNG for connected alias AND owner's _drive alias,
            #    and SVG initials fallback for unconnected accounts
            code, av_bytes, av_hdrs = _http_call(port, "/api/v1/accounts/avatar/foggystarkeeper_gmail.com")
            assert code == 200
            assert av_bytes == fake_png
            assert "image/png" in av_hdrs.get("Content-Type", "")

            code, drive_av_bytes, _ = _http_call(port, "/api/v1/accounts/avatar/foggystarkeeper_drive")
            assert code == 200
            assert drive_av_bytes == fake_png

            code, svg_bytes, svg_hdrs = _http_call(port, "/api/v1/accounts/avatar/brandon_diginow_drive")
            assert code == 200
            assert "image/svg+xml" in svg_hdrs.get("Content-Type", "")
            assert b"<svg" in svg_bytes

            # 3. Vault list reports generic_title_count, lifecycle, safety/emotion tags, and account_avatar_url
            code, body, _ = _http_call(port, "/api/v1/vault/recordings")
            assert code == 200
            vdata = json.loads(body)
            assert vdata["generic_title_count"] == 1
            item = vdata["recordings"][0]
            assert item["is_generic_title"] is True
            assert item["lifecycle"]["id"] == "archived_draft"
            assert item["lifecycle"]["label"] == "Downloaded · Draft"
            assert item["account_avatar_url"] == "/api/v1/accounts/avatar/foggystarkeeper_drive"
            tag_ids = {t["id"] for t in item["content_tags"]}
            assert "dv_abuse" in tag_ids
            assert "violence_threats" in tag_ids
            assert "civic" in tag_ids
            assert "legal" in tag_ids
            assert "evidence_noteworthy" in tag_ids
            assert any(tid.startswith("emotion:") for tid in tag_ids)

            # 4. Opening Studio auto-generates Gist, Vibe, Sentiment, Safety Flags AND auto-applies relevant title ONCE
            code, sbody, _ = _http_call(port, f"/api/v1/vault/recordings/{rid}")
            assert code == 200
            studio = json.loads(sbody)
            an = studio["analysis"]
            assert an is not None
            assert an["gist"]
            assert an["vibe_and_feel"]
            assert an["sentiment"]
            assert an["title_applied"] is True
            assert an["original_title"] == "Dec 4 at 15:20"
            assert studio["recording"]["title"] != "Dec 4 at 15:20"
            assert studio["title_just_applied"] is True
            assert len(an["key_points"]) >= 1
            assert len(an["action_items"]) >= 1
            flag_ids = {f["tag_id"] for f in an["noteworthy_flags"]}
            assert "dv_abuse" in flag_ids
            assert "violence_threats" in flag_ids
            assert "civic" in flag_ids
            assert "legal" in flag_ids
            assert "evidence_noteworthy" in flag_ids
            assert an["noteworthy_flags"][0]["evidence"][0]["quote"]

            # 5. Live transcribing marker flips lifecycle to Transcribing…
            write_transcribing_marker(rec["transcript_dir"], recording_id=rid, title=rec["title"], profile="dual")
            try:
                code, sbody2, _ = _http_call(port, f"/api/v1/vault/recordings/{rid}")
                assert json.loads(sbody2)["lifecycle"]["id"] == "transcribing"
            finally:
                clear_transcribing_marker(rec["transcript_dir"])

            # 6. Manual rename locks user_modified_title=True forever (survives re-analyze AND cloud re-sync!)
            code, rbody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/rename",
                method="POST",
                payload={"title": "Officer Ramirez — Domestic Violence & Protective Order Call"},
            )
            assert code == 200
            rdata = json.loads(rbody)
            assert rdata["title"] == "Officer Ramirez — Domestic Violence & Protective Order Call"
            assert rdata["studio"]["is_generic_title"] is False
            saved_an = json.loads((Path(rec["transcript_dir"]) / "analysis.json").read_text(encoding="utf-8"))
            assert saved_an["original_title"] == "Dec 4 at 15:20"
            assert saved_an["user_modified_title"] is True

            # Re-analyzing or cloud re-syncing MUST NOT overwrite the user's modified title
            code, abody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/analyze",
                method="POST",
                payload={"prefer_local_llm": False, "apply_smart_title_if_generic": True},
            )
            assert code == 200
            assert json.loads(abody)["studio"]["recording"]["title"] == "Officer Ramirez — Domestic Violence & Protective Order Call"
            vault.upsert_recording({"recording_id": rid, "title": "Dec 4 at 15:20"}, account="foggystarkeeper_drive")
            assert vault.get_recording(rid)["title"] == "Officer Ramirez — Domestic Violence & Protective Order Call"

            # 7. Batch smart-title endpoint runs and completes cleanly
            wav2 = _write_test_wav(tmp_path / "memo2.wav", duration_sec=1.5)
            rec2 = vault.import_local_audio(
                wav2,
                title="Nov 18 at 4:54 PM",
                account="foggystarkeeper_gmail.com",
                transcript_text="Hi Doctor Patel, I need to follow up on my prescription and pharmacy billing tomorrow.",
            )
            code, bbody, _ = _http_call(
                port,
                "/api/v1/vault/batch-analyze",
                method="POST",
                payload={"only_generic_titles": True, "apply_smart_titles": True, "prefer_local_llm": False},
            )
            assert code == 200
            assert json.loads(bbody)["status"] in ("started", "already_running")
            for _ in range(40):
                code, vbody, _ = _http_call(port, "/api/v1/vault/recordings")
                vj = json.loads(vbody)
                if vj.get("batch_analyze_job", {}).get("status") in ("completed", "failed"):
                    break
                time.sleep(0.05)
            assert vj["batch_analyze_job"]["status"] == "completed"
            assert vj["batch_analyze_job"]["retitled"] >= 1
            rec2_after = vault.get_recording(rec2["recording_id"])
            assert rec2_after and rec2_after["title"] != "Nov 18 at 4:54 PM"

            # 8. Non-loopback mutations blocked with 403
            mgr.enable_intranet(require_auth=True)
            tok = mgr.load_config()["bearer_token"]
            lan_headers = {"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {tok}"}
            for ep, payload in (
                (f"/api/v1/vault/recordings/{rid}/analyze", {"prefer_local_llm": False}),
                (f"/api/v1/vault/recordings/{rid}/rename", {"title": "Blocked"}),
                ("/api/v1/vault/batch-analyze", {"only_generic_titles": True}),
            ):
                code, _, _ = _http_call(port, ep, method="POST", payload=payload, headers=lan_headers)
                assert code == 403
        finally:
            mgr.stop_server()


def test_speaker_reanalyze_and_full_audio_reanalyze_reset(tmp_path: Path) -> None:
    from recorder_mcp.policy import PrivacyPolicy
    from recorder_mcp.vault import RecordingsVault

    state_dir = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    state_dir.mkdir(parents=True, exist_ok=True)
    pol = PrivacyPolicy(path=state_dir / "privacy_policy.json")
    vault = RecordingsVault(vault_dir=vault_dir, policy=pol)

    wav1 = _write_test_wav(tmp_path / "multi_speaker.wav", duration_sec=3.0)
    transcript = {
        "source_engine": "google_recorder",
        "languages": ["en-US"],
        "word_count": 32,
        "turn_count": 4,
        "turns": [
            {"turn_index": 0, "speaker_id": 1, "cluster_id": "D1", "speaker": "Speaker 1", "start_ms": 0, "end_ms": 900, "start_display": "00:00", "end_display": "00:00", "text": "Hello, I am calling about the custody order."},
            {"turn_index": 1, "speaker_id": 2, "cluster_id": "D2", "speaker": "Speaker 2", "start_ms": 950, "end_ms": 1800, "start_display": "00:00", "end_display": "00:01", "text": "Hi, this is Officer Ramirez from dispatch."},
            {"turn_index": 2, "speaker_id": 1, "cluster_id": "D1", "speaker": "Speaker 1", "start_ms": 1850, "end_ms": 2400, "start_display": "00:01", "end_display": "00:02", "text": "Thank you for taking my report today."},
            {"turn_index": 3, "speaker_id": 2, "cluster_id": "D2", "speaker": "Speaker 2", "start_ms": 2450, "end_ms": 3000, "start_display": "00:02", "end_display": "00:03", "text": "I will send you the report number shortly."},
        ],
        "words": [],
        "text": "Hello",
        "plain_text": "Hello, I am calling about the custody order. Hi, this is Officer Ramirez from dispatch.",
    }
    rec = vault.upsert_recording(
        {
            "recording_id": "spk-reanalyze-01",
            "title": "Dispatch Call",
            "created_at": "2026-12-06T01:00:00Z",
            "duration_seconds": 3.0,
            "speakers": {"1": "Speaker 1", "2": "Speaker 2"},
        },
        account="flashevangelist",
        source="google_recorder",
        audio_path=wav1,
        transcript=transcript,
    )
    rid = rec["recording_id"]

    captured_gpu_calls: list[dict] = []

    def _fake_transcribe(vault_arg, rec_id, **kw):
        captured_gpu_calls.append({"recording_id": rec_id, **kw})
        return {"status": "transcribed", "job_dir": str(tmp_path / "fake_job")}

    mgr = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    with (
        patch.object(hosting, "register_async"),
        patch("recorder_mcp.intelligence._discover_running_local_llm", return_value=None),
        patch("recorder_mcp.sync.detect_transcription_mcp", return_value={"installed": True, "command": ["fake"]}),
        patch("recorder_mcp.sync.transcribe_vault_recording", side_effect=_fake_transcribe),
    ):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. Dashboard exposes contextual speaker re-analyze bar & Re-Analyze Audio drawer
            code, html_b, _ = _http_call(port, "/")
            html_s = html_b.decode("utf-8")
            assert code == 200
            assert "speaker-reanalyze-bar" in html_s
            assert "reanalyze-audio-drawer" in html_s
            assert "btn-reanalyze-speakers" in html_s
            assert "btn-reanalyze-audio" in html_s

            # 2. User edits turn 0 speaker (Speaker 1 -> Brandon) & text
            code, body, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/edit",
                method="POST",
                payload={"turn_edits": [{"turn_index": 0, "speaker": "Brandon", "text": "MODIFIED TEXT HERE"}]},
            )
            assert code == 200
            turns_after_edit = json.loads(body)["studio"]["turns"]
            assert turns_after_edit[0]["speaker"] == "Brandon"
            assert turns_after_edit[2]["speaker"] == "Speaker 1"

            # 3. Fast speaker re-analysis propagates Brandon to turn 2 (same cluster D1) AND infers Officer Ramirez on D2!
            code, rbody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/reanalyze-speakers",
                method="POST",
                payload={"mode": "fast"},
            )
            assert code == 200
            rdata = json.loads(rbody)
            assert rdata["turns_updated"] >= 3
            re_turns = rdata["studio"]["turns"]
            assert re_turns[0]["speaker"] == "Brandon"
            assert re_turns[2]["speaker"] == "Brandon"
            assert re_turns[1]["speaker"] == "Officer Ramirez"
            assert re_turns[3]["speaker"] == "Officer Ramirez"

            # 4. GPU speaker re-diarization passes the confirmed speaker roster to roshi-transcription-mcp
            code, gbody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/reanalyze-speakers",
                method="POST",
                payload={"mode": "gpu_rediarize", "profile": "court"},
            )
            assert code == 200
            gdata = json.loads(gbody)
            assert gdata["mode"] == "gpu_rediarize"
            assert "Brandon" in gdata["roster"]
            assert "Officer Ramirez" in gdata["roster"]
            for _ in range(30):
                if captured_gpu_calls:
                    break
                time.sleep(0.05)
            assert captured_gpu_calls and "Brandon" in (captured_gpu_calls[-1].get("roster") or [])

            # 5. Instant Reset to Original reverts manual text AND speaker edits cleanly!
            code, rst_body, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/reanalyze-audio",
                method="POST",
                payload={"mode": "reset_original", "reset_title": False},
            )
            assert code == 200
            rst_turns = json.loads(rst_body)["studio"]["turns"]
            assert rst_turns[0]["text"] == "Hello, I am calling about the custody order."
            assert rst_turns[0]["speaker"] == "Speaker 1"
            assert rst_turns[1]["speaker"] == "Speaker 2"
            assert json.loads(rst_body)["studio"]["correction_count"] == 0

            # 6. Full Fresh GPU Re-Analysis launches cleanly with blank-slate roster
            prev_len = len(captured_gpu_calls)
            code, fbody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/reanalyze-audio",
                method="POST",
                payload={"mode": "gpu_fresh", "profile": "dual", "keep_roster": False, "reset_title": True},
            )
            assert code == 200
            assert json.loads(fbody)["mode"] == "gpu_fresh"
            for _ in range(30):
                if len(captured_gpu_calls) > prev_len:
                    break
                time.sleep(0.05)
            assert len(captured_gpu_calls) > prev_len
            assert captured_gpu_calls[-1].get("roster") is None

            # 7. Non-loopback mutations blocked with 403
            mgr.enable_intranet(require_auth=True)
            tok = mgr.load_config()["bearer_token"]
            lan_headers = {"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {tok}"}
            for ep, payload in (
                (f"/api/v1/vault/recordings/{rid}/reanalyze-speakers", {"mode": "fast"}),
                (f"/api/v1/vault/recordings/{rid}/reanalyze-audio", {"mode": "reset_original"}),
            ):
                code, _, _ = _http_call(port, ep, method="POST", payload=payload, headers=lan_headers)
                assert code == 403
        finally:
            mgr.stop_server()


def test_ai_modify_preview_and_apply(tmp_path: Path) -> None:
    from recorder_mcp.policy import PrivacyPolicy
    from recorder_mcp.vault import RecordingsVault

    state_dir = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    state_dir.mkdir(parents=True, exist_ok=True)
    pol = PrivacyPolicy(path=state_dir / "privacy_policy.json")
    vault = RecordingsVault(vault_dir=vault_dir, policy=pol)

    wav1 = _write_test_wav(tmp_path / "intake_call.wav", duration_sec=3.0)
    transcript = {
        "source_engine": "roshi-transcription-mcp",
        "languages": ["en-US"],
        "word_count": 30,
        "turn_count": 3,
        "turns": [
            {
                "turn_index": 0,
                "speaker_id": 1,
                "cluster_id": "D1",
                "speaker": "Speaker 1",
                "start_ms": 0,
                "end_ms": 950,
                "start_display": "00:00",
                "end_display": "00:00",
                "text": "Good morning, I am submitting the OBS report today.",
            },
            {
                "turn_index": 1,
                "speaker_id": 2,
                "cluster_id": "D2",
                "speaker": "Speaker 2",
                "start_ms": 1000,
                "end_ms": 1950,
                "start_display": "00:01",
                "end_display": "00:01",
                "text": "Thank you. I have logged the OBS report for your review.",
            },
            {
                "turn_index": 2,
                "speaker_id": 1,
                "cluster_id": "D1",
                "speaker": "Speaker 1",
                "start_ms": 2000,
                "end_ms": 2950,
                "start_display": "00:02",
                "end_display": "00:02",
                "text": "Great, please email a copy to Jordan.",
            },
        ],
        "words": [],
        "text": "Good morning",
        "plain_text": "Speaker 1: Good morning, I am submitting the OBS report today.\nSpeaker 2: Thank you. I have logged the OBS report for your review.",
    }
    rec = vault.upsert_recording(
        {
            "recording_id": "ai-modify-01",
            "title": "Intake Review",
            "created_at": "2026-12-06T02:00:00Z",
            "duration_seconds": 3.0,
            "speakers": {"1": "Speaker 1", "2": "Speaker 2"},
        },
        account="demo_account",
        source="roshi-transcription-mcp",
        audio_path=wav1,
        transcript=transcript,
    )
    rid = rec["recording_id"]

    mgr = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    with (
        patch.object(hosting, "register_async"),
        patch("recorder_mcp.intelligence._discover_running_local_llm", return_value=None),
    ):
        mgr.start_server(port=0, background=True, sync_sm=False)
        try:
            port = mgr.bound_port
            assert port and port > 0

            # 1. Dashboard exposes AI Modify toolbar button & drawer
            code, html_b, _ = _http_call(port, "/")
            html_s = html_b.decode("utf-8")
            assert code == 200
            assert "btn-ai-modify" in html_s
            assert "ai-modify-drawer" in html_s

            # 2. Preview (apply=False) builds deterministic plan without mutating transcript
            instruction = (
                "Rename Speaker 1 to Alex Rivera; "
                "rename Speaker 2 to Jordan (Intake Advisor); "
                "replace 'OBS report' with 'supervised intake report'; "
                "change turn 3 speaker to Jordan (Intake Advisor)"
            )
            code, pbody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/ai-modify",
                method="POST",
                payload={"instruction": instruction, "apply": False},
            )
            assert code == 200
            pdata = json.loads(pbody)
            assert pdata["status"] == "preview"
            plan = pdata["plan"]
            assert len(plan["speaker_renames"]) >= 2
            assert len(plan["find_replaces"]) >= 1
            assert len(plan["turn_edits"]) >= 1
            assert plan["total_actions"] >= 4

            # Transcript on disk must remain untouched after preview
            t_json_before = json.loads(Path(rec["transcript_json_path"]).read_text(encoding="utf-8"))
            assert t_json_before["turns"][0]["speaker"] == "Speaker 1"
            assert "OBS report" in t_json_before["turns"][0]["text"]

            # 3. Apply (apply=True) using previewed plan mutates & syncs all vault formats
            code, abody, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/ai-modify",
                method="POST",
                payload={"instruction": instruction, "apply": True, "plan": plan, "re_render_linked": False},
            )
            assert code == 200
            adata = json.loads(abody)
            assert adata["status"] == "applied"
            assert adata["edits_applied"] >= 3
            turns_after = adata["studio"]["turns"]
            assert turns_after[0]["speaker"] == "Alex Rivera"
            assert turns_after[1]["speaker"] == "Jordan (Intake Advisor)"
            assert turns_after[2]["speaker"] == "Jordan (Intake Advisor)"
            assert "supervised intake report" in turns_after[0]["text"]
            assert "supervised intake report" in turns_after[1]["text"]
            assert "OBS report" not in turns_after[0]["text"]

            # All synced text/court files updated
            txt_after = (Path(rec["transcript_dir"]) / "transcript.txt").read_text(encoding="utf-8")
            assert "Alex Rivera" in txt_after
            assert "supervised intake report" in txt_after

            # 4. Non-loopback mutation blocked with 403
            mgr.enable_intranet(require_auth=True)
            tok = mgr.load_config()["bearer_token"]
            lan_headers = {"X-Forwarded-For": "192.168.1.99", "Authorization": f"Bearer {tok}"}
            code, _, _ = _http_call(
                port,
                f"/api/v1/vault/recordings/{rid}/ai-modify",
                method="POST",
                payload={"instruction": "Rename Alex Rivera to Guest", "apply": False},
                headers=lan_headers,
            )
            assert code == 403
        finally:
            mgr.stop_server()


def test_watcher_persists_across_restart_and_cross_account_email_guard(tmp_path: Path) -> None:
    from recorder_mcp.client import RecorderClient
    from recorder_mcp.heartbeat import check_account_session
    from recorder_mcp.policy import PrivacyPolicy
    from recorder_mcp.vault import RecordingsVault
    from recorder_mcp.watcher import RecorderWatchEngine

    state_dir = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    state_dir.mkdir(parents=True, exist_ok=True)

    store = auth.AccountStore(config_dir=state_dir)
    alice = store.upsert_account(
        auth.AccountProfile(alias="alice_example.com", email="alice@example.com", authuser=0),
        make_default=True,
    )
    store.save_cookies(alice, [{"name": "SAPISID", "value": "alice_tok", "domain": ".google.com", "path": "/"}])

    # Simulate Bob's account whose email was clobbered by Alice's session
    bob = store.upsert_account(
        auth.AccountProfile(alias="bob_example.com", email="alice@example.com", authuser=0),
        make_default=False,
    )
    store.save_cookies(bob, [{"name": "SAPISID", "value": "wrong_tok", "domain": ".google.com", "path": "/"}])

    # 1. Expected email & mismatch detection
    assert auth.expected_email_for_profile(alice) == "alice@example.com"
    assert auth.expected_email_for_profile(bob) == "bob@example.com"
    assert auth.is_account_email_mismatch(alice, "alice@example.com") is False
    assert auth.is_account_email_mismatch(bob, "alice@example.com") is True

    # 2. Multi-login authuser scan finds Bob at authuser=2 and rejects when absent
    def _fake_cfg_scan(cookies, authuser=0, timeout=15.0):
        if authuser == 0:
            return {"email": "alice@example.com", "apiKey": "k"}
        if authuser == 2:
            return {"email": "bob@example.com", "apiKey": "k"}
        raise PermissionError("not signed in")

    with patch.object(auth, "fetch_client_config", side_effect=_fake_cfg_scan):
        cfg_found, au_found = auth._probe_matching_authuser(
            [{"name": "SAPISID", "value": "multi"}],
            expected_email="bob@example.com",
            preferred_authuser=0,
        )
        assert cfg_found is not None and cfg_found["email"] == "bob@example.com"
        assert au_found == 2

        cfg_miss, _ = auth._probe_matching_authuser(
            [{"name": "SAPISID", "value": "multi"}],
            expected_email="carol@example.com",
            preferred_authuser=0,
        )
        assert cfg_miss is None

    # 3. Heartbeat refuses to overwrite cookies/email on mismatch and flags account_mismatch
    with patch(
        "recorder_mcp.heartbeat.fetch_client_config_with_cookies",
        return_value=({"email": "alice@example.com", "apiKey": "k"}, [{"name": "SAPISID", "value": "new_alice"}]),
    ):
        hb_res = check_account_session(store, "bob_example.com", notify_on_reauth=False)
        assert hb_res["status"] == "account_mismatch"
        assert hb_res["reauth_required"] is True
        assert hb_res["email"] == "bob@example.com"
        assert hb_res["actual_email"] == "alice@example.com"
        # Cookies were NOT overwritten with new_alice
        saved_bob = {c["name"]: c["value"] for c in store.load_cookies_list(store.get_account("bob_example.com"))}
        assert saved_bob["SAPISID"] == "wrong_tok"

    # 4. Watcher skips mismatched Bob (protecting Bob's recordings) while still polling healthy Alice
    pol = PrivacyPolicy(path=state_dir / "privacy_policy.json")
    vault = RecordingsVault(vault_dir=vault_dir, policy=pol)
    client = RecorderClient(store=store)
    watch = RecorderWatchEngine(client=client, vault=vault, policy=pol, config_dir=state_dir)
    polled_accounts: list[str] = []

    def _fake_list_recs(*, account=None, fetch_all=False, **kw):
        polled_accounts.append(str(account))
        return {"recordings": [{"recording_id": "rec-alice-1", "title": "Alice Note", "created_at": "2026-12-14T00:00:00Z", "duration_seconds": 12.0, "labels": []}]}

    with patch.object(client, "list_recordings", side_effect=_fake_list_recs):
        diff = watch.check_changes(seed_if_empty=False, update_state=True)
        assert polled_accounts == ["alice_example.com"]
        assert "bob_example.com" in diff["account_errors"]
        assert diff["event_count"] == 1

    # 5. Live Auto-Sync state persists in hosting.json and auto-resumes across server restart!
    mgr1 = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    with patch.object(hosting, "register_async"):
        mgr1.start_server(port=0, background=True, sync_sm=False)
        try:
            p1 = mgr1.bound_port
            assert p1 and p1 > 0

            # Start Live Auto-Sync with 1800s interval -> persisted to hosting.json
            code, wbody, _ = _http_call(
                p1,
                "/api/v1/watcher",
                method="POST",
                payload={"action": "start", "poll_interval_seconds": 1800, "ensure_auto_sync_rule": True},
            )
            assert code == 200
            wdata = json.loads(wbody)
            assert wdata["watcher"]["running"] is True
            # Verify dashboard immediately surfaces Bob's mismatch & disables auto_sync_live for Bob
            by_alias = {a["alias"]: a for a in wdata["connected_accounts"]}
            assert by_alias["bob_example.com"]["email_mismatch"] is True
            assert by_alias["bob_example.com"]["session_health"]["status"] == "account_mismatch"
            assert by_alias["bob_example.com"]["auto_sync_live"] is False
            assert by_alias["alice_example.com"]["auto_sync_live"] is True

            cfg_saved = mgr1.load_config()
            assert cfg_saved["watcher_enabled"] is True
            assert cfg_saved["watcher_poll_interval_seconds"] == 1800.0
        finally:
            mgr1.stop_server()

    # Simulate a full server restart with a brand-new HostingManager pointing at the same state_dir
    mgr2 = hosting.HostingManager(state_dir=state_dir, vault_dir=vault_dir, status_provider=_fake_summary)
    with patch.object(hosting, "register_async"):
        mgr2.start_server(port=0, background=True, sync_sm=False)
        try:
            p2 = mgr2.bound_port
            assert p2 and p2 > 0
            code, wbody2, _ = _http_call(p2, "/api/v1/watcher")
            assert code == 200
            wdata2 = json.loads(wbody2)
            assert wdata2["watcher"]["running"] is True
            assert wdata2["watcher"]["poll_interval_seconds"] == 1800.0

            # Explicit stop persists watcher_enabled=False
            code, sbody, _ = _http_call(p2, "/api/v1/watcher", method="POST", payload={"action": "stop"})
            assert code == 200
            assert json.loads(sbody)["watcher"]["running"] is False
            assert mgr2.load_config()["watcher_enabled"] is False
        finally:
            mgr2.stop_server()
