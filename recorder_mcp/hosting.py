"""Unified Local-Only / Intranet (LAN) Hosting & Sanctuary Status Dashboard for Roshi's Recorder MCP.

Provides:
- Atomic, restrictive (`0600` on POSIX) persistence at `~/.roshi-recorder-mcp/hosting.json`
  (overridable via `ROSHI_RECORDER_STATE_DIR` or explicit `state_dir`).
- Strict `local_only` (`127.0.0.1`) default with opt-in `intranet` (`0.0.0.0`) LAN hosting.
- Automatic `rsh_...` Bearer token generation on Intranet enablement, masked previews
  (`rsh_...abcd`) in all status payloads, Bearer auth enforcement on non-loopback requests,
  and loopback-only `reveal_token`.
- Zero-extra-dependency stdlib `ThreadingHTTPServer` serving:
    - `GET /`                : Roshi Sanctuary Status & Hosting Dashboard
    - `GET /api/v1/health`   : Minimal health & canonical URL probe
    - `GET /api/v1/hosting`  : Safe hosting config + service status summary
    - `POST /api/v1/hosting` : Live mode switching, token rotation, loopback-only reveal/stop
    - `GET /assets/<file>`   : Whitelisted visual assets (logo, Zen mokugyo loader)
- Automatic exposure sync with `roshi-server-manager-mcp` (`https://roshi.servers.local/`).
- Optional Streamable HTTP MCP transport (`serve_mcp_http`) for remote LAN MCP clients.
"""

from __future__ import annotations

import datetime as _dt
import gzip
import hmac
import html as _html
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .roshi_ecosystem import (
    SERVER_MANAGER_URL,
    register_async,
    register_with_server_manager,
)

SERVICE_ID = "roshi-recorder-mcp"
SERVICE_NAME = "Roshi's Recorder MCP"
SERVICE_SUBTITLE = "Google Recorder & Local SHA-256 Audio Vault"
SERVICE_BLURB = "Google Recorder & local SHA-256 audio vault with transcript search, clips, and watch automations."
SERVICE_CATEGORY = "media"
SERVICE_AVATAR_PRESET = "media-wave"
LOCAL_HOSTNAME = "roshi.recorder.local"
CANONICAL_URL = f"https://{LOCAL_HOSTNAME}/"
DEFAULT_PORT = 8786
DEFAULT_MCP_HTTP_PORT = 8886
CLI_NAME = "roshi-recorder-cli"
VALID_MODES = ("local_only", "intranet")

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
ALLOWED_ASSETS = {
    "logo.png",
    "mokugyo.png",
    "mokugyo-mallet.png",
    "roshi-recorder-mcp-header.png",
}

_RFC1918_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

_COOKIE_SECRET_RE = re.compile(
    r"(?i)(SAPISIDHASH\s+\S+|SAPISID1PHASH\s+\S+|SAPISID3PHASH\s+\S+|"
    r"(?:__Secure-[13]PAPISID|SAPISID|SID|HSID|SSID|APISID|OSID)\s*=\s*[^;\s,'\"]+)"
)


def _sanitize_error_text(msg: str) -> str:
    """Strip any accidental Google session cookie or SAPISIDHASH tokens from error strings."""
    return _COOKIE_SECRET_RE.sub("[REDACTED]", str(msg or "").strip())


def _render_docx_preview_html(file_path: Path) -> str:
    """Render a local .docx file into a clean, sanitized print-paper HTML preview using stdlib only."""
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def _render_paragraph(p_el: ET.Element) -> str:
        parts: list[str] = []
        p_style = ""
        ppr = p_el.find(f"{w_ns}pPr")
        if ppr is not None:
            ps = ppr.find(f"{w_ns}pStyle")
            if ps is not None:
                p_style = str(ps.attrib.get(f"{w_ns}val") or "")
        for child in p_el:
            if child.tag == f"{w_ns}r":
                rpr = child.find(f"{w_ns}rPr")
                is_bold = rpr is not None and rpr.find(f"{w_ns}b") is not None
                is_italic = rpr is not None and rpr.find(f"{w_ns}i") is not None
                for rc in child:
                    if rc.tag == f"{w_ns}t" and rc.text:
                        txt = _html.escape(rc.text)
                        if is_bold:
                            txt = f"<strong>{txt}</strong>"
                        if is_italic:
                            txt = f"<em>{txt}</em>"
                        parts.append(txt)
                    elif rc.tag == f"{w_ns}tab":
                        parts.append("&emsp;&emsp;")
                    elif rc.tag == f"{w_ns}br":
                        if rc.attrib.get(f"{w_ns}type") == "page":
                            parts.append('</p><hr class="page-break"><p>')
                        else:
                            parts.append("<br>")
        inner = "".join(parts)
        if not inner.strip():
            return '<p class="blank">&nbsp;</p>'
        if p_style.lower().startswith("heading"):
            return f"<h2>{inner}</h2>"
        return f"<p>{inner}</p>"

    blocks: list[str] = []
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        body = root.find(f"{w_ns}body")
        if body is not None:
            for el in body:
                if el.tag == f"{w_ns}p":
                    blocks.append(_render_paragraph(el))
                elif el.tag == f"{w_ns}tbl":
                    rows_html: list[str] = []
                    for tr in el.findall(f"{w_ns}tr"):
                        cells: list[str] = []
                        for tc in tr.findall(f"{w_ns}tc"):
                            cell_ps = [_render_paragraph(p) for p in tc.findall(f"{w_ns}p")]
                            cells.append("<td>" + "".join(cell_ps) + "</td>")
                        rows_html.append("<tr>" + "".join(cells) + "</tr>")
                    blocks.append("<table>" + "".join(rows_html) + "</table>")
    except Exception as exc:
        blocks.append(f"<p>Could not render DOCX preview: {_html.escape(str(exc))}</p>")

    title_esc = _html.escape(file_path.name)
    body_html = "\n".join(blocks) or "<p>(Empty document)</p>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title_esc}</title>
<style>
  html, body {{ margin: 0; padding: 0; background: #141923; color: #1a202c; font-family: "Courier New", Courier, monospace; }}
  .paper {{
    max-width: 820px; margin: 20px auto; padding: 38px 46px; background: #fcfbf7;
    box-shadow: 0 12px 36px rgba(0,0,0,0.45); border-radius: 6px; line-height: 1.55; font-size: 13.5px;
    white-space: pre-wrap; word-break: break-word;
  }}
  .paper h2 {{ font-family: Georgia, serif; font-size: 16px; margin: 14px 0 8px; color: #0f172a; }}
  .paper p {{ margin: 0 0 6px; }}
  .paper p.blank {{ margin: 0 0 4px; line-height: 0.9; }}
  .paper table {{ width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 12.5px; }}
  .paper td {{ border: 1px solid #cbd5e1; padding: 6px 8px; vertical-align: top; }}
  .paper hr.page-break {{ border: 0; border-top: 2px dashed #94a3b8; margin: 22px 0; }}
</style>
</head>
<body><article class="paper">{body_html}</article></body>
</html>"""


def _safe_account_entry(prof_or_dict: Any) -> dict[str, Any]:
    """Serialize an AccountProfile or dict to strictly safe, secret-free metadata."""
    if hasattr(prof_or_dict, "safe_dict") and callable(prof_or_dict.safe_dict):
        raw = prof_or_dict.safe_dict()
    elif isinstance(prof_or_dict, dict):
        raw = prof_or_dict
    else:
        raw = {}
    labels_raw = raw.get("labels")
    labels = [str(x).strip() for x in labels_raw if str(x).strip()] if isinstance(labels_raw, (list, tuple)) else []
    try:
        authuser = int(raw.get("authuser", 0) or 0)
    except (TypeError, ValueError):
        authuser = 0
    return {
        "alias": str(raw.get("alias") or ""),
        "email": str(raw.get("email") or ""),
        "authuser": authuser,
        "labels": labels,
        "is_default": bool(raw.get("is_default", False)),
        "has_cookies": bool(raw.get("has_cookies", False)),
        "has_browser_profile": bool(raw.get("has_browser_profile", False)),
        "has_avatar": bool(raw.get("has_avatar", False)),
        "avatar_url": f"/api/v1/accounts/avatar/{urllib.parse.quote(str(raw.get('alias') or ''), safe='')}" if raw.get("alias") else "",
        "last_verified_at": str(raw.get("last_verified_at") or ""),
        "last_sync_at": str(raw.get("last_sync_at") or ""),
    }


def _utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def get_state_dir(state_dir: Path | str | None = None) -> Path:
    """Return private state directory for Roshi's Recorder MCP."""
    if state_dir is not None:
        return Path(state_dir).expanduser().resolve()
    env_dir = os.environ.get("ROSHI_RECORDER_STATE_DIR") or os.environ.get("RECORDER_MCP_CONFIG_DIR")
    if env_dir and env_dir.strip():
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".roshi-recorder-mcp").resolve()


def hosting_config_path(state_dir: Path | str | None = None) -> Path:
    return get_state_dir(state_dir) / "hosting.json"


def hosting_pid_path(state_dir: Path | str | None = None) -> Path:
    return get_state_dir(state_dir) / "hosting.pid"


def mask_bearer_token(token: str | None) -> str:
    """Return a non-reversible masked preview such as `rsh_...abcd`."""
    if not token:
        return ""
    s = str(token).strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return f"{s[:4]}...{s[-4:]}"


def generate_bearer_token() -> str:
    return f"rsh_{secrets.token_urlsafe(24)}"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        if os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
        if os.name != "nt":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _default_config() -> dict[str, Any]:
    return {
        "mode": "local_only",
        "port": DEFAULT_PORT,
        "mcp_http_port": DEFAULT_MCP_HTTP_PORT,
        "require_auth": True,
        "bearer_token": "",
        "watcher_enabled": False,
        "watcher_poll_interval_seconds": 3600.0,
        "watcher_account": "",
        "updated_at": "",
    }


def _normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    base = _default_config()
    if not isinstance(raw, dict):
        return base
    mode = str(raw.get("mode") or "local_only").strip().lower()
    base["mode"] = mode if mode in VALID_MODES else "local_only"
    try:
        port = int(raw.get("port", DEFAULT_PORT))
        base["port"] = port if 0 <= port <= 65535 else DEFAULT_PORT
    except (TypeError, ValueError):
        base["port"] = DEFAULT_PORT
    try:
        mcp_port = int(raw.get("mcp_http_port", DEFAULT_MCP_HTTP_PORT))
        base["mcp_http_port"] = mcp_port if 1 <= mcp_port <= 65535 else DEFAULT_MCP_HTTP_PORT
    except (TypeError, ValueError):
        base["mcp_http_port"] = DEFAULT_MCP_HTTP_PORT
    base["require_auth"] = bool(raw.get("require_auth", True))
    base["bearer_token"] = str(raw.get("bearer_token") or "").strip()
    base["watcher_enabled"] = bool(raw.get("watcher_enabled", False))
    try:
        iv = float(raw.get("watcher_poll_interval_seconds", 3600.0))
        base["watcher_poll_interval_seconds"] = max(5.0, iv)
    except (TypeError, ValueError):
        base["watcher_poll_interval_seconds"] = 3600.0
    base["watcher_account"] = str(raw.get("watcher_account") or "").strip()
    base["updated_at"] = str(raw.get("updated_at") or "").strip()
    return base


def load_hosting_config(state_dir: Path | str | None = None) -> dict[str, Any]:
    path = hosting_config_path(state_dir)
    if not path.is_file():
        return _default_config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return _default_config()
    return _normalize_config(raw)


def save_hosting_config(cfg: dict[str, Any], state_dir: Path | str | None = None) -> dict[str, Any]:
    normalized = _normalize_config(cfg)
    normalized["updated_at"] = _utc_now_iso()
    _atomic_write_json(hosting_config_path(state_dir), normalized)
    return normalized


def is_rfc1918_ipv4(ip_str: str) -> bool:
    """Return True strictly for RFC 1918 private LAN IPv4 addresses."""
    try:
        addr = ipaddress.IPv4Address(str(ip_str).strip())
    except ValueError:
        return False
    return any(addr in net for net in _RFC1918_NETWORKS)


def detect_lan_ipv4_addresses() -> list[str]:
    """Detect local private RFC 1918 IPv4 addresses without sending external network packets."""
    found: list[str] = []

    def _add(candidate: str) -> None:
        c = str(candidate or "").strip()
        if c and c not in found and is_rfc1918_ipv4(c):
            found.append(c)

    # 1. Primary outbound interface route lookup (UDP connect sends zero packets)
    for target in (("10.255.255.255", 1), ("192.0.2.1", 1)):
        sock: socket.socket | None = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.15)
            sock.connect(target)
            _add(sock.getsockname()[0])
        except OSError:
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    # 2. Optional psutil enumeration if installed
    try:
        import psutil  # type: ignore

        for addrs in psutil.net_if_addrs().values():
            for snic in addrs:
                if getattr(snic, "family", None) == socket.AF_INET:
                    _add(getattr(snic, "address", ""))
    except Exception:
        pass

    # 3. Hostname resolution fallback
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            if info and info[4]:
                _add(info[4][0])
    except OSError:
        pass

    return found


def _is_loopback_ip(ip_str: str) -> bool:
    raw = str(ip_str or "").strip()
    if not raw:
        return False
    if raw.lower() == "localhost":
        return True
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if "%" in raw:
        raw = raw.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def is_loopback_request(client_ip: str, headers: Any = None) -> bool:
    """Return True only when the socket peer AND any forwarded client IP are loopback."""
    if not _is_loopback_ip(client_ip):
        return False
    if headers is not None:
        xff = headers.get("X-Forwarded-For")
        if xff:
            first_hop = str(xff).split(",", 1)[0].strip()
            if first_hop and not _is_loopback_ip(first_hop):
                return False
        xri = headers.get("X-Real-IP")
        if xri and not _is_loopback_ip(str(xri).strip()):
            return False
    return True


def extract_bearer_token(headers: Any) -> str:
    if headers is None:
        return ""
    auth = str(headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    alt = str(headers.get("X-Roshi-Token") or "").strip()
    return alt


def verify_bearer_token(provided: str, expected: str) -> bool:
    p = str(provided or "").strip()
    e = str(expected or "").strip()
    return bool(p and e and hmac.compare_digest(p, e))


def bind_host_for_mode(mode: str) -> str:
    return "0.0.0.0" if mode == "intranet" else "127.0.0.1"


def default_recorder_summary(state_dir: Path | str | None = None) -> dict[str, Any]:
    """Collect a safe, secret-free runtime summary for Roshi's Recorder MCP."""
    summary: dict[str, Any] = {
        "accounts_count": 0,
        "default_account": None,
        "vault_recordings": 0,
        "vault_size_mb": 0.0,
        "privacy_locked": False,
        "redaction_enabled": False,
        "watcher_running": False,
        "watcher_rules": 0,
        "transcription_bridge_ready": False,
    }
    try:
        from .auth import AccountStore
        from .policy import PrivacyPolicy
        from .sync import detect_transcription_mcp
        from .vault import RecordingsVault
        from .watcher import RecorderWatchEngine

        pol = PrivacyPolicy()
        st = AccountStore(config_dir=state_dir) if state_dir is not None else AccountStore()
        accts = st.list_accounts()
        summary["accounts_count"] = len(accts)
        summary["default_account"] = st.get_default_alias()
        summary["privacy_locked"] = bool(pol.locked)
        summary["redaction_enabled"] = bool(pol._data.get("redaction", {}).get("enabled", False))

        v = RecordingsVault(policy=pol)
        vstats = v.stats()
        summary["vault_recordings"] = int(vstats.get("total_recordings", 0) or 0)
        total_bytes = int(vstats.get("total_audio_bytes", 0) or 0)
        summary["vault_size_mb"] = round(total_bytes / (1024 * 1024), 2)

        bridge = detect_transcription_mcp()
        summary["transcription_bridge_ready"] = bool(bridge.get("installed"))

        # Check watcher rules safely without launching threads
        try:
            from .client import RecorderClient

            w = RecorderWatchEngine(client=RecorderClient(store=st), vault=v, policy=pol)
            wstatus = w.status()
            summary["watcher_running"] = bool(wstatus.get("running", False))
            summary["watcher_rules"] = int(wstatus.get("rule_count", len(w.list_rules())) or 0)
        except Exception:
            pass
    except Exception:
        pass
    return summary


def sync_server_manager(
    cfg: dict[str, Any],
    *,
    port_override: int | None = None,
    async_call: bool = True,
) -> dict[str, Any]:
    """Notify `roshi-server-manager-mcp` of current exposure, bind host, port, and canonical hostname."""
    mode = cfg.get("mode", "local_only")
    port = int(port_override if port_override is not None else cfg.get("port", DEFAULT_PORT))
    kwargs: dict[str, Any] = {
        "server_id": SERVICE_ID,
        "name": SERVICE_NAME,
        "blurb": SERVICE_BLURB,
        "local_hostname": LOCAL_HOSTNAME,
        "port": port,
        "bind_host": bind_host_for_mode(mode),
        "expected_exposure": mode,
        "category": SERVICE_CATEGORY,
        "avatar_preset": SERVICE_AVATAR_PRESET,
        "health_url": f"https://{LOCAL_HOSTNAME}/api/v1/health",
        "tags": ["roshi-mcp", "twin", "recorder", mode],
    }
    if async_call:
        register_async(**kwargs)
        return {"queued": True, "expected_exposure": mode, "port": port, "local_hostname": LOCAL_HOSTNAME}
    return register_with_server_manager(**kwargs)


def _render_install_widget() -> str:
    from .desktop_app import APP_NAME, render_app_install_widget

    return render_app_install_widget(APP_NAME, CANONICAL_URL)


def render_dashboard_html() -> str:
    """Render the Sanctuary Vault and Transcript Studio Dashboard."""
    from .dashboard_studio import render_studio_dashboard_html

    return render_studio_dashboard_html(
        service_name=SERVICE_NAME,
        canonical_url=CANONICAL_URL,
        local_hostname=LOCAL_HOSTNAME,
        server_manager_url=SERVER_MANAGER_URL.rstrip("/") + "/",
        cli_name=CLI_NAME,
        version=__version__,
        install_widget_html=_render_install_widget(),
    )


class _SanctuaryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


class HostingManager:
    """Manages persistent hosting config, live HTTP status dashboard, and Server Manager sync."""

    def __init__(
        self,
        *,
        state_dir: Path | str | None = None,
        vault_dir: Path | str | None = None,
        status_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._state_dir = state_dir
        self._vault_dir = Path(vault_dir) if vault_dir is not None else None
        self._status_provider = status_provider or (lambda: default_recorder_summary(self.state_dir))
        self._lock = threading.RLock()
        self._server: _SanctuaryHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._bound_host: str | None = None
        self._bound_port: int | None = None
        self._rebind_done = threading.Event()
        self._rebind_done.set()
        self._connect_jobs: dict[str, dict[str, Any]] = {}
        self._connect_jobs_lock = threading.Lock()
        self._latest_connect_job_id: str | None = None
        self._watcher: Any = None
        self._sync_job: dict[str, Any] | None = None
        self._sync_job_lock = threading.Lock()
        self._activity_feed: list[dict[str, Any]] = []
        self._activity_lock = threading.Lock()
        self._transcribe_jobs: dict[str, dict[str, Any]] = {}
        self._transcribe_lock = threading.Lock()
        # Pre-warm Roshi Model Manager LLM discovery in the background so interactive LLM buttons respond immediately
        try:
            from .intelligence import _discover_running_local_llm
            threading.Thread(target=_discover_running_local_llm, daemon=True, name="roshi-llm-warmup").start()
        except Exception:
            pass
        self._analyzing_ids: set[str] = set()
        self._batch_analyze_job: dict[str, Any] | None = None
        self._batch_analyze_lock = threading.Lock()

    def wait_for_rebind(self, timeout: float = 3.0) -> bool:
        """Wait until any in-flight background bind-host switch completes."""
        return self._rebind_done.wait(timeout=timeout)

    @property
    def state_dir(self) -> Path:
        return get_state_dir(self._state_dir)

    def load_config(self) -> dict[str, Any]:
        return load_hosting_config(self.state_dir)

    def save_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        return save_hosting_config(cfg, self.state_dir)

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def bound_port(self) -> int | None:
        with self._lock:
            return self._bound_port

    @property
    def bound_host(self) -> str | None:
        with self._lock:
            return self._bound_host

    def _safe_summary(self) -> dict[str, Any]:
        try:
            res = self._status_provider()
            data = dict(res) if isinstance(res, dict) else {}
        except Exception:
            data = {}
        w = getattr(self, "_watcher", None)
        if w is not None:
            try:
                wst = w.status()
                data["watcher_running"] = bool(wst.get("running"))
                data["watcher_rules"] = int(wst.get("rule_count", data.get("watcher_rules", 0)))
            except Exception:
                pass
        return data

    def _account_store(self) -> Any:
        from .auth import AccountStore

        return AccountStore(config_dir=self.state_dir)

    def _policy(self) -> Any:
        from .policy import PrivacyPolicy

        if self._state_dir is not None:
            return PrivacyPolicy(path=self.state_dir / "privacy_policy.json")
        return PrivacyPolicy()

    def _vault(self) -> Any:
        from .vault import RecordingsVault

        return RecordingsVault(vault_dir=self._vault_dir, policy=self._policy())

    def _ensure_watcher(self) -> Any:
        w = getattr(self, "_watcher", None)
        if w is None:
            from .client import RecorderClient
            from .watcher import RecorderWatchEngine

            client = RecorderClient(store=self._account_store())
            w = RecorderWatchEngine(
                client,
                self._vault(),
                self._policy(),
                config_dir=self.state_dir,
            )
            self._watcher = w
        return w

    def _stop_watcher(self) -> None:
        w = getattr(self, "_watcher", None)
        if w is not None:
            try:
                w.stop()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Vault, Audio Streaming, Transcript Studio & Auto-Sync Watcher APIs
    # ------------------------------------------------------------------

    @staticmethod
    def _audio_mime_for_path(path: Path) -> str:
        ext = path.suffix.lower()
        return {
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".oga": "audio/ogg",
            ".opus": "audio/opus",
            ".webm": "audio/webm",
            ".flac": "audio/flac",
            ".aac": "audio/aac",
        }.get(ext, mimetypes.guess_type(str(path))[0] or "application/octet-stream")

    def _vault_account_counts(self, vault: Any) -> list[dict[str, Any]]:
        all_recs = vault.list_recordings(include_deleted_remotely=True, limit=100_000, offset=0)
        counts: dict[str, dict[str, Any]] = {}
        for r in all_recs:
            acct = str(r.get("account") or "local")
            bucket = counts.setdefault(acct, {"account": acct, "count": 0, "sources": set()})
            bucket["count"] += 1
            src = str(r.get("source") or "")
            if src:
                bucket["sources"].add(src)
        out = [
            {"account": k, "count": v["count"], "sources": sorted(v["sources"])}
            for k, v in counts.items()
        ]
        out.sort(key=lambda item: (-item["count"], item["account"].lower()))
        return out

    def _get_active_transcription_for(self, recording_id: str, transcript_dir: str = "") -> dict[str, Any] | None:
        from .content_tags import read_transcribing_marker

        with self._transcribe_lock:
            job = self._transcribe_jobs.get(recording_id)
            if job and job.get("status") == "running":
                snap = dict(job)
                if snap.get("started_epoch"):
                    snap["elapsed_seconds"] = max(0, int(time.time() - float(snap["started_epoch"])))
                return snap
        return read_transcribing_marker(transcript_dir)

    def _vault_transcript_snippets(self, vault: Any) -> dict[str, str]:
        """Load first 4500 chars of each recording's transcript_text in one fast SQLite query."""
        out: dict[str, str] = {}
        try:
            with vault._connect() as conn:
                for rid, txt in conn.execute("SELECT recording_id, SUBSTR(transcript_text, 1, 4500) FROM recordings"):
                    if rid:
                        out[str(rid)] = str(txt or "")
        except Exception:
            pass
        return out

    def list_vault_recordings(
        self,
        *,
        q: str = "",
        account: str = "",
        source: str = "",
        tag: str = "",
        limit: int = 300,
        offset: int = 0,
    ) -> dict[str, Any]:
        from .content_tags import (
            classify_recording_tags,
            compute_lifecycle_status,
            load_cached_analysis,
        )
        from .intelligence import title_has_date_noise

        vault = self._vault()
        stats = vault.stats()
        account_counts = self._vault_account_counts(vault)
        connected_aliases = {p.alias.lower() for p in self._account_store().list_accounts()}
        connected_emails = {str(p.email or "").lower() for p in self._account_store().list_accounts() if p.email}
        connected_locals = {e.split("@", 1)[0] for e in connected_emails if "@" in e}
        snippets = self._vault_transcript_snippets(vault)

        sync_snap = self._get_sync_job_snapshot()
        active_dl_title = ""
        if sync_snap and sync_snap.get("status") == "running":
            prog = sync_snap.get("progress") or {}
            if prog.get("current_action") == "downloading":
                active_dl_title = str(prog.get("current_title") or "").strip().lower()

        lim = max(1, min(int(limit or 300), 1000))
        off = max(0, int(offset or 0))
        query = str(q or "").strip()
        acct_filter = str(account or "").strip() or None
        src_filter = str(source or "").strip() or None
        tag_filter = str(tag or "").strip().lower()

        if query:
            items = vault.search_vault(
                query,
                account=acct_filter,
                limit=max(lim, 500),
            )
            if src_filter:
                items = [it for it in items if str(it.get("source") or "") == src_filter]
        else:
            items = vault.list_recordings(
                account=acct_filter,
                source=src_filter,
                include_deleted_remotely=True,
                limit=max(lim, 1000) if tag_filter else lim,
                offset=0 if tag_filter else off,
            )

        tag_buckets: dict[str, dict[str, Any]] = {}
        active_transcriptions: list[dict[str, Any]] = []
        enriched_all: list[dict[str, Any]] = []
        generic_title_count = 0

        with self._batch_analyze_lock:
            analyzing_snapshot = set(self._analyzing_ids)
            batch_job_snap = dict(self._batch_analyze_job) if self._batch_analyze_job else None

        for it in items:
            rid = str(it.get("recording_id") or "")
            audio_p = str(it.get("audio_path") or "")
            tjson_p = str(it.get("transcript_json_path") or "")
            tdir_p = str(it.get("transcript_dir") or "")
            job_p = str(it.get("transcription_job_dir") or "")
            has_audio = bool(audio_p and Path(audio_p).is_file())
            has_transcript = bool(tjson_p and Path(tjson_p).is_file())
            has_court_job = bool(job_p and Path(job_p).is_dir())
            tx_active = self._get_active_transcription_for(rid, tdir_p)
            cached_an = load_cached_analysis(tdir_p)
            title_str = str(it.get("title") or "")
            is_gen_title = title_has_date_noise(title_str) and not bool(
                (cached_an or {}).get("user_modified_title") or (cached_an or {}).get("title_applied")
            )
            if is_gen_title:
                generic_title_count += 1
            is_dl = bool(active_dl_title and title_str.strip().lower() == active_dl_title)
            is_an = rid in analyzing_snapshot

            if tx_active:
                active_transcriptions.append(
                    {
                        "recording_id": rid,
                        "title": title_str or rid,
                        "profile": str(tx_active.get("profile") or "dual"),
                        "stage": str(tx_active.get("stage") or "transcribing"),
                        "started_at": str(tx_active.get("started_at") or ""),
                        "elapsed_seconds": int(tx_active.get("elapsed_seconds") or 0),
                    }
                )

            lifecycle = compute_lifecycle_status(
                has_audio=has_audio,
                has_transcript=has_transcript,
                has_court_job=has_court_job,
                has_analysis=bool(cached_an),
                is_downloading=is_dl,
                active_transcription=tx_active,
                is_analyzing=is_an,
            )
            ctags = classify_recording_tags(
                it,
                transcript_text=snippets.get(rid, ""),
                active_transcription=tx_active,
                cached_analysis=cached_an,
            )
            for tg in ctags:
                b = tag_buckets.setdefault(
                    tg["id"],
                    {"id": tg["id"], "label": tg["label"], "category": tg["category"], "count": 0},
                )
                b["count"] += 1

            acct_low = str(it.get("account") or "").lower()
            entry = dict(it)
            entry["has_audio"] = has_audio
            entry["has_transcript"] = has_transcript
            entry["has_court_job"] = has_court_job
            entry["transcribing"] = tx_active
            entry["lifecycle"] = lifecycle
            entry["is_generic_title"] = is_gen_title
            entry["has_analysis"] = bool(cached_an)
            entry["gist_preview"] = str((cached_an or {}).get("gist") or "")[:160]
            entry["sentiment"] = str((cached_an or {}).get("sentiment") or "")
            entry["has_safety_flags"] = any(t["category"] == "safety" for t in ctags)
            entry["content_tags"] = ctags
            entry["audio_url"] = f"/api/v1/vault/audio/{urllib.parse.quote(rid, safe='')}" if has_audio else ""
            entry["account_avatar_url"] = (
                f"/api/v1/accounts/avatar/{urllib.parse.quote(str(it.get('account') or ''), safe='')}"
                if it.get("account")
                else ""
            )
            entry["account_connected"] = (
                acct_low in connected_aliases or acct_low in connected_emails or acct_low in connected_locals
            )
            enriched_all.append(entry)

        if tag_filter:
            enriched = [
                e
                for e in enriched_all
                if any(t["id"] == tag_filter for t in e.get("content_tags", []))
                or str((e.get("lifecycle") or {}).get("id") or "") == tag_filter
            ][off : off + lim]
        else:
            enriched = enriched_all[:lim]

        cat_order = {
            "transcribing": 0,
            "safety": 1,
            "emotion": 2,
            "topic": 3,
            "custom": 4,
            "audio_event": 5,
            "format": 6,
            "status": 7,
        }
        tag_counts = sorted(
            tag_buckets.values(),
            key=lambda item: (cat_order.get(item["category"], 9), -item["count"], item["label"].lower()),
        )

        return {
            "status": "ok",
            "query": query,
            "account": acct_filter or "",
            "source": src_filter or "",
            "tag": tag_filter,
            "count": len(enriched),
            "total_vault_recordings": stats.get("total_recordings", len(enriched)),
            "generic_title_count": generic_title_count,
            "stats": stats,
            "account_counts": account_counts,
            "tag_counts": tag_counts,
            "active_transcriptions": active_transcriptions,
            "batch_analyze_job": batch_job_snap,
            "recordings": enriched,
        }

    def get_vault_recording_studio(self, recording_id: str) -> dict[str, Any]:
        from .content_tags import (
            classify_recording_tags,
            compute_lifecycle_status,
            load_cached_analysis,
        )
        from .intelligence import analyze_recording, title_has_date_noise
        from .sync import detect_transcription_mcp
        from .transcript_editor import load_recording_studio_payload

        vault = self._vault()
        pol = self._policy()
        payload = load_recording_studio_payload(vault, pol, recording_id)
        rec = payload.get("recording") or {}
        rid = str(rec.get("recording_id") or recording_id)
        tdir = str(rec.get("transcript_dir") or "")
        tx_active = self._get_active_transcription_for(rid, tdir)
        plain_text = " ".join(str(t.get("text") or "") for t in (payload.get("turns") or []))

        cached_an = load_cached_analysis(tdir)
        title_just_applied = False
        needs_first_auto_title = bool(
            payload.get("turns")
            and (
                cached_an is None
                or (
                    not cached_an.get("user_modified_title")
                    and not cached_an.get("title_applied")
                    and title_has_date_noise(str(rec.get("title") or ""))
                )
            )
        )
        if needs_first_auto_title:
            try:
                # Fast (<15ms) local extractive gist + one-time smart title + safety flags on first open
                cached_an = analyze_recording(
                    vault,
                    pol,
                    rid,
                    apply_smart_title_if_generic=True,
                    prefer_local_llm=False,
                )
                if cached_an.get("title_just_applied"):
                    title_just_applied = True
                    updated_rec = vault.get_recording(rid)
                    if updated_rec:
                        rec["title"] = updated_rec["title"]
            except Exception:
                pass

        has_court = bool(payload.get("court", {}).get("has_job_court_files")) or bool(rec.get("transcription_job_dir"))
        lifecycle = compute_lifecycle_status(
            has_audio=bool(payload.get("has_audio")),
            has_transcript=bool(payload.get("turns")),
            has_court_job=has_court,
            has_analysis=bool(cached_an),
            active_transcription=tx_active,
            is_analyzing=(rid in self._analyzing_ids),
        )
        payload["transcribing"] = tx_active
        payload["account_avatar_url"] = (
            f"/api/v1/accounts/avatar/{urllib.parse.quote(str(rec.get('account') or ''), safe='')}"
            if rec.get("account")
            else ""
        )
        payload["lifecycle"] = lifecycle
        payload["is_generic_title"] = title_has_date_noise(str(rec.get("title") or ""))
        payload["title_just_applied"] = title_just_applied
        payload["analysis"] = cached_an
        payload["content_tags"] = classify_recording_tags(
            rec,
            transcript_text=plain_text,
            active_transcription=tx_active,
            cached_analysis=cached_an,
            edited=bool(payload.get("correction_count")),
        )
        payload["transcription_bridge_ready"] = bool(detect_transcription_mcp().get("installed"))
        return payload

    def analyze_vault_recording(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .intelligence import analyze_recording

        vault = self._vault()
        pol = self._policy()
        apply_title = bool(body.get("apply_smart_title_if_generic", False))
        prefer_llm = bool(body.get("prefer_local_llm", True))
        self._analyzing_ids.add(recording_id)
        try:
            analysis = analyze_recording(
                vault,
                pol,
                recording_id,
                apply_smart_title_if_generic=apply_title,
                prefer_local_llm=prefer_llm,
            )
        finally:
            self._analyzing_ids.discard(recording_id)
        self._record_activity(
            "analyze",
            f"Analyzed: {analysis.get('suggested_title') or recording_id}",
            detail=f"Engine: {analysis.get('engine', 'local')} · Sentiment: {analysis.get('sentiment', '—')}",
            status="ok",
        )
        return {
            "status": "ok",
            "analysis": analysis,
            "studio": self.get_vault_recording_studio(recording_id),
        }

    def rename_vault_recording(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .intelligence import rename_recording_title

        new_title = str(body.get("title") or "").strip()
        res = rename_recording_title(self._vault(), self._policy(), recording_id, new_title)
        self._record_activity(
            "rename",
            f"Renamed recording: {new_title}",
            detail=f"Previous title: {res.get('previous_title', '')}",
            status="ok",
        )
        res["studio"] = self.get_vault_recording_studio(recording_id)
        return res

    def start_batch_analyze_job(self, body: dict[str, Any]) -> dict[str, Any]:
        from .content_tags import load_cached_analysis
        from .intelligence import analyze_recording, title_has_date_noise
        from .sync import _check_ram_headroom_and_pace

        only_generic = bool(body.get("only_generic_titles", True))
        apply_titles = bool(body.get("apply_smart_titles", True))
        prefer_llm = bool(body.get("prefer_local_llm", False))
        profile = str(body.get("resource_profile") or "balanced").strip().lower()

        with self._batch_analyze_lock:
            if self._batch_analyze_job and self._batch_analyze_job.get("status") == "running":
                return {"status": "already_running", "job": dict(self._batch_analyze_job)}
            job_id = f"analyze_{secrets.token_hex(5)}"
            self._batch_analyze_job = {
                "job_id": job_id,
                "status": "running",
                "current": 0,
                "total": 0,
                "retitled": 0,
                "analyzed": 0,
                "current_title": "",
                "message": "Scanning vault for timestamp-only titles & unanalyzed recordings…",
                "started_at": _utc_now_iso(),
                "finished_at": "",
            }

        def _worker() -> None:
            vault = self._vault()
            pol = self._policy()
            try:
                all_recs = vault.list_recordings(include_deleted_remotely=True, limit=10_000, offset=0)
                targets = []
                for r in all_recs:
                    an_prev = load_cached_analysis(r.get("transcript_dir"))
                    if an_prev and (an_prev.get("user_modified_title") or an_prev.get("title_applied")):
                        continue
                    gen = title_has_date_noise(str(r.get("title") or ""))
                    has_an = bool(an_prev)
                    if (only_generic and gen) or (not only_generic and (gen or not has_an)):
                        targets.append(r)

                with self._batch_analyze_lock:
                    if self._batch_analyze_job and self._batch_analyze_job["job_id"] == job_id:
                        self._batch_analyze_job["total"] = len(targets)

                retitled = 0
                analyzed = 0
                for idx, rec in enumerate(targets, start=1):
                    rid = str(rec["recording_id"])
                    _check_ram_headroom_and_pace(profile)
                    with self._batch_analyze_lock:
                        self._analyzing_ids.add(rid)
                        if self._batch_analyze_job and self._batch_analyze_job["job_id"] == job_id:
                            self._batch_analyze_job["current"] = idx
                            self._batch_analyze_job["current_title"] = str(rec.get("title") or rid)
                            self._batch_analyze_job["message"] = (
                                f"Smart-titling & analyzing {idx}/{len(targets)}: {rec.get('title', '')}"
                            )
                    try:
                        out = analyze_recording(
                            vault,
                            pol,
                            rid,
                            apply_smart_title_if_generic=apply_titles,
                            prefer_local_llm=prefer_llm,
                        )
                        analyzed += 1
                        if out.get("title_applied"):
                            retitled += 1
                    except Exception:
                        pass
                    finally:
                        with self._batch_analyze_lock:
                            self._analyzing_ids.discard(rid)
                            if self._batch_analyze_job and self._batch_analyze_job["job_id"] == job_id:
                                self._batch_analyze_job["analyzed"] = analyzed
                                self._batch_analyze_job["retitled"] = retitled

                with self._batch_analyze_lock:
                    if self._batch_analyze_job and self._batch_analyze_job["job_id"] == job_id:
                        self._batch_analyze_job["status"] = "completed"
                        self._batch_analyze_job["finished_at"] = _utc_now_iso()
                        self._batch_analyze_job["message"] = (
                            f"Smart-Title & Gist complete: {analyzed} analyzed, {retitled} generic title(s) renamed."
                        )
                self._record_activity(
                    "analyze",
                    f"Batch Smart-Title complete ({retitled} renamed, {analyzed} analyzed)",
                    detail="Original timestamp titles preserved in analysis.json",
                    status="ok",
                )
            except Exception as exc:
                with self._batch_analyze_lock:
                    if self._batch_analyze_job and self._batch_analyze_job["job_id"] == job_id:
                        self._batch_analyze_job["status"] = "failed"
                        self._batch_analyze_job["finished_at"] = _utc_now_iso()
                        self._batch_analyze_job["message"] = f"Batch analyze failed: {_sanitize_error_text(str(exc))}"

        threading.Thread(target=_worker, daemon=True, name=f"{SERVICE_ID}-batch-analyze").start()
        with self._batch_analyze_lock:
            return {"status": "started", "job": dict(self._batch_analyze_job or {})}

    def update_vault_recording_tags(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        vault = self._vault()
        pol = self._policy()
        raw = vault.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found in vault.")
        pub = vault._row_to_public(raw)
        pol.ensure_recording_allowed(
            account=pub.get("account"),
            recording_id=pub.get("recording_id"),
            title=pub.get("title"),
            labels=pub.get("labels", []) + pub.get("local_tags", []),
            transcript_text=raw.get("transcript_text", ""),
        )
        add_tags = [str(x).strip() for x in (body.get("add_tags") or []) if str(x).strip()]
        remove_tags = [str(x).strip() for x in (body.get("remove_tags") or []) if str(x).strip()]
        vault.update_local_metadata(raw["recording_id"], add_tags=add_tags or None, remove_tags=remove_tags or None)
        return {
            "status": "ok",
            "recording_id": raw["recording_id"],
            "studio": self.get_vault_recording_studio(raw["recording_id"]),
        }

    def start_transcribe_recording_job(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .content_tags import ANALYSIS_FILENAME, clear_transcribing_marker, write_transcribing_marker
        from .intelligence import analyze_recording
        from .sync import detect_transcription_mcp, transcribe_vault_recording

        vault = self._vault()
        pol = self._policy()
        raw = vault.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found in vault.")
        pub = vault._row_to_public(raw)
        pol.ensure_recording_allowed(
            account=pub.get("account"),
            recording_id=pub.get("recording_id"),
            title=pub.get("title"),
            labels=pub.get("labels", []) + pub.get("local_tags", []),
            transcript_text=raw.get("transcript_text", ""),
        )
        if not raw.get("audio_path") or not Path(raw["audio_path"]).is_file():
            raise FileNotFoundError(f"Local audio file missing for {recording_id!r}.")
        bridge = detect_transcription_mcp()
        if not bridge.get("installed"):
            raise RuntimeError(str(bridge.get("agent_instruction") or "roshi-transcription-mcp is not installed."))

        rid = str(raw["recording_id"])
        title = str(pub.get("title") or rid)
        profile = str(body.get("profile") or "dual").strip().lower()
        if profile not in ("fast", "dual", "court"):
            profile = "dual"
        label_style = str(body.get("label_style") or "court_standard").strip()
        roster_raw = body.get("roster")
        roster = [str(x).strip() for x in roster_raw if str(x).strip()] if isinstance(roster_raw, list) else None
        reset_analysis = bool(body.get("reset_analysis", False))
        reset_title = bool(body.get("reset_title", False))
        stage_label = str(body.get("stage_label") or f"GPU diarization & ASR ({profile})")
        if roster:
            stage_label = f"GPU re-diarizing with roster ({', '.join(roster[:3])})"

        with self._transcribe_lock:
            existing = self._transcribe_jobs.get(rid)
            if existing and existing.get("status") == "running":
                return {"status": "already_running", "job": dict(existing)}
            job = {
                "recording_id": rid,
                "title": title,
                "status": "running",
                "profile": profile,
                "stage": stage_label,
                "roster": roster or [],
                "started_at": _utc_now_iso(),
                "started_epoch": time.time(),
                "finished_at": "",
                "error": "",
            }
            self._transcribe_jobs[rid] = job

        write_transcribing_marker(
            raw.get("transcript_dir") or "",
            recording_id=rid,
            title=title,
            profile=profile,
            stage=job["stage"],
        )
        self._record_activity(
            "transcribe",
            f"Transcribing: {title}",
            account=str(pub.get("account") or ""),
            detail=f"Started {stage_label}",
            status="new",
        )

        def _worker() -> None:
            try:
                v_local = self._vault()
                p_local = self._policy()
                if reset_analysis and raw.get("transcript_dir"):
                    ap = Path(str(raw["transcript_dir"])) / ANALYSIS_FILENAME
                    if reset_title and ap.is_file():
                        try:
                            adata = json.loads(ap.read_text(encoding="utf-8"))
                            orig_t = str(adata.get("original_title") or "").strip()
                            if orig_t:
                                v_local.update_local_metadata(rid, title=orig_t)
                        except Exception:
                            pass
                    try:
                        ap.unlink(missing_ok=True)
                    except OSError:
                        pass

                def _on_tx_progress(evt: dict[str, Any]) -> None:
                    with self._transcribe_lock:
                        entry = self._transcribe_jobs.get(rid)
                        if entry:
                            c_done = int(evt.get("completed_chunks") or 0)
                            c_tot = int(evt.get("total_chunks") or 0)
                            cov = str(evt.get("covered_display") or "")
                            entry["completed_chunks"] = c_done
                            entry["total_chunks"] = c_tot
                            entry["chain_head_sha256"] = str(evt.get("chain_head_sha256") or "")
                            if c_tot > 0:
                                entry["stage"] = f"Safe-vault chunk {c_done}/{c_tot} ({cov})"

                tx_kwargs: dict[str, Any] = {
                    "profile": profile,
                    "label_style": label_style,
                    "roster": roster,
                    "update_vault_transcript": True,
                }
                if "chunk_seconds" in body and body["chunk_seconds"] is not None:
                    tx_kwargs["chunk_seconds"] = float(body["chunk_seconds"])
                if "overlap_seconds" in body and body["overlap_seconds"] is not None:
                    tx_kwargs["overlap_seconds"] = float(body["overlap_seconds"])
                if "stream_chunks" in body and body["stream_chunks"] is not None:
                    tx_kwargs["stream_chunks"] = bool(body["stream_chunks"])
                if "resume" in body and body["resume"] is not None:
                    tx_kwargs["resume"] = bool(body["resume"])
                if "resource_profile" in body and body["resource_profile"] is not None:
                    tx_kwargs["resource_profile"] = str(body["resource_profile"])
                # Pass progress callback only when caller is not invoking a minimal fake mock without **kwargs
                import inspect as _inspect

                sig = _inspect.signature(transcribe_vault_recording)
                if "progress_callback" in sig.parameters:
                    tx_kwargs["progress_callback"] = _on_tx_progress

                res = transcribe_vault_recording(
                    v_local,
                    rid,
                    **tx_kwargs,
                )
                try:
                    analyze_recording(
                        v_local,
                        p_local,
                        rid,
                        apply_smart_title_if_generic=bool(reset_title),
                        prefer_local_llm=False,
                    )
                except Exception:
                    pass
                with self._transcribe_lock:
                    entry = self._transcribe_jobs.get(rid)
                    if entry:
                        entry["status"] = "completed"
                        entry["stage"] = "completed"
                        entry["finished_at"] = _utc_now_iso()
                        entry["job_dir"] = str(res.get("job_dir") or "")
                self._record_activity(
                    "transcribe",
                    f"Transcription ready: {title}",
                    account=str(pub.get("account") or ""),
                    detail="Court PDF/DOCX/MD/TXT, speaker diarization & Gist synced to vault",
                    status="ok",
                )
            except Exception as exc:
                safe_err = _sanitize_error_text(str(exc)) or "Transcription failed"
                with self._transcribe_lock:
                    entry = self._transcribe_jobs.get(rid)
                    if entry:
                        entry["status"] = "failed"
                        entry["stage"] = "failed"
                        entry["error"] = safe_err
                        entry["finished_at"] = _utc_now_iso()
                self._record_activity(
                    "error",
                    f"Transcription failed: {title}",
                    account=str(pub.get("account") or ""),
                    detail=safe_err,
                    status="error",
                )
            finally:
                clear_transcribing_marker(raw.get("transcript_dir") or "")

        threading.Thread(target=_worker, daemon=True, name=f"{SERVICE_ID}-transcribe-{rid[:8]}").start()
        return {"status": "started", "job": dict(job)}

    def ai_modify_vault_recording(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .transcript_editor import ai_modify_transcript

        vault = self._vault()
        pol = self._policy()
        instruction = str(body.get("instruction") or "").strip()
        apply_flag = bool(body.get("apply", False))
        provided_plan = body.get("plan") if isinstance(body.get("plan"), dict) else None
        re_render = bool(body.get("re_render_linked", True))
        return ai_modify_transcript(
            vault,
            pol,
            recording_id,
            instruction=instruction,
            apply=apply_flag,
            provided_plan=provided_plan,
            re_render_job=re_render,
        )

    def answer_vault_question(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .transcript_editor import answer_verification_question

        return answer_verification_question(
            self._vault(),
            self._policy(),
            recording_id,
            question_id=str(body.get("question_id") or ""),
            kind=str(body.get("kind") or ""),
            answer=str(body.get("answer") or ""),
            target_speaker=str(body.get("target_speaker") or ""),
            find_text=str(body.get("find_text") or ""),
            dismiss=bool(body.get("dismiss", False)),
            re_render_job=bool(body.get("re_render_linked", True)),
        )

    def reanalyze_vault_speakers(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .intelligence import analyze_recording
        from .transcript_editor import (
            _load_normalized_transcript,
            extract_confirmed_speaker_roster,
            reanalyze_speakers_in_transcript,
        )

        mode = str(body.get("mode") or "fast").strip().lower()
        vault = self._vault()
        pol = self._policy()

        if mode in ("gpu", "gpu_rediarize", "rediarize"):
            raw = vault.get_recording_raw(recording_id)
            if not raw:
                raise LookupError(f"Recording {recording_id!r} not found in vault.")
            pub = vault.get_recording(recording_id) or {}
            transcript = _load_normalized_transcript(vault, raw)
            roster = body.get("roster")
            if not isinstance(roster, list) or not roster:
                roster = extract_confirmed_speaker_roster(transcript.get("turns") or [], pub.get("speakers"))
            job_res = self.start_transcribe_recording_job(
                recording_id,
                {
                    "profile": str(body.get("profile") or "dual"),
                    "roster": roster,
                    "reset_analysis": False,
                    "reset_title": False,
                    "stage_label": f"GPU speaker re-diarization ({len(roster)} roster name(s))",
                },
            )
            return {
                "status": job_res.get("status", "started"),
                "mode": "gpu_rediarize",
                "roster": roster,
                "job": job_res.get("job"),
            }

        res = reanalyze_speakers_in_transcript(
            vault,
            pol,
            recording_id,
            re_render_job=bool(body.get("re_render_linked", True)),
        )
        try:
            analyze_recording(
                vault,
                pol,
                recording_id,
                apply_smart_title_if_generic=False,
                prefer_local_llm=False,
            )
        except Exception:
            pass
        self._record_activity(
            "speakers",
            f"Re-analyzed speakers ({res.get('turns_updated', 0)} turn(s) updated)",
            detail=f"Speakers: {', '.join(res.get('speakers') or [])}",
            status="ok",
        )
        res["mode"] = "fast"
        res["studio"] = self.get_vault_recording_studio(recording_id)
        return res

    def reanalyze_vault_audio(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .intelligence import analyze_recording
        from .transcript_editor import (
            _load_normalized_transcript,
            extract_confirmed_speaker_roster,
            reset_transcript_to_original,
        )

        mode = str(body.get("mode") or "gpu_fresh").strip().lower()
        reset_title = bool(body.get("reset_title", False))
        vault = self._vault()
        pol = self._policy()

        if mode in ("reset_original", "revert", "reset"):
            res = reset_transcript_to_original(
                vault,
                pol,
                recording_id,
                reset_title=reset_title,
                re_render_job=bool(body.get("re_render_linked", True)),
            )
            try:
                analyze_recording(
                    vault,
                    pol,
                    recording_id,
                    apply_smart_title_if_generic=bool(reset_title),
                    prefer_local_llm=False,
                )
            except Exception:
                pass
            self._record_activity(
                "reanalyze",
                "Reset edits & re-analyzed from untouched source",
                detail=f"Restored from {res.get('restored_from', 'original')}",
                status="ok",
            )
            res["mode"] = "reset_original"
            res["studio"] = self.get_vault_recording_studio(recording_id)
            return res

        # Full fresh GPU re-analysis from original untouched audio file
        roster: list[str] = []
        if bool(body.get("keep_roster", False)):
            raw = vault.get_recording_raw(recording_id)
            if raw:
                pub = vault.get_recording(recording_id) or {}
                transcript = _load_normalized_transcript(vault, raw)
                roster = extract_confirmed_speaker_roster(transcript.get("turns") or [], pub.get("speakers"))
        job_res = self.start_transcribe_recording_job(
            recording_id,
            {
                "profile": str(body.get("profile") or "dual"),
                "roster": roster or None,
                "reset_analysis": True,
                "reset_title": reset_title,
                "stage_label": f"Full fresh GPU audio re-analysis ({str(body.get('profile') or 'dual')})",
            },
        )
        return {
            "status": job_res.get("status", "started"),
            "mode": "gpu_fresh",
            "reset_title": reset_title,
            "roster": roster,
            "job": job_res.get("job"),
        }

    def edit_vault_recording_transcript(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .transcript_editor import edit_and_sync_transcript

        vault = self._vault()
        pol = self._policy()
        re_render = bool(body.get("re_render_linked", body.get("re_render_job", True)))
        res = edit_and_sync_transcript(
            vault,
            pol,
            recording_id,
            turn_edits=body.get("turn_edits") if isinstance(body.get("turn_edits"), list) else None,
            find_text=str(body["find_text"]) if body.get("find_text") is not None else None,
            replace_text=str(body["replace_text"]) if body.get("replace_text") is not None else None,
            case_sensitive=bool(body.get("case_sensitive", False)),
            rename_speaker_from=(
                str(body["rename_speaker_from"]) if body.get("rename_speaker_from") is not None else None
            ),
            rename_speaker_to=(
                str(body["rename_speaker_to"]) if body.get("rename_speaker_to") is not None else None
            ),
            re_render_job=re_render,
        )
        job_sync = res.get("job_sync") or {}
        res["changes_applied"] = int(res.get("edits_applied", 0))
        res["updated_files"] = list(res.get("synced_files", []))
        res["linked_job"] = {
            "updated": bool(job_sync.get("turns_json_updated") or job_sync.get("speaker_map_updated")),
            "rerendered": bool(job_sync.get("rendered_formats")),
            "rendered_formats": list(job_sync.get("rendered_formats", [])),
            "render_error": str(job_sync.get("render_error") or ""),
        }
        res["status"] = "ok"
        return res

    def clip_vault_recording(self, recording_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from .audio import extract_clip

        vault = self._vault()
        pol = self._policy()
        raw = vault.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found in vault.")
        pub = vault._row_to_public(raw)
        pol.ensure_recording_allowed(
            account=pub.get("account"),
            recording_id=pub.get("recording_id"),
            title=pub.get("title"),
            labels=pub.get("labels", []) + pub.get("local_tags", []),
            transcript_text=raw.get("transcript_text", ""),
        )
        audio_path = Path(str(raw.get("audio_path") or ""))
        if not audio_path.is_file():
            raise FileNotFoundError(f"Audio file not found for {recording_id!r}.")
        try:
            start_s = max(0.0, float(body.get("start_seconds", 0.0)))
            end_s = float(body.get("end_seconds", 0.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("start_seconds and end_seconds must be numbers.") from exc
        if end_s <= start_s:
            raise ValueError("end_seconds must be greater than start_seconds.")
        fmt = str(body.get("output_format") or "mp3").strip().lower()
        if fmt not in ("mp3", "wav", "m4a"):
            raise ValueError("output_format must be one of: mp3, wav, m4a.")
        safe_rid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw["recording_id"]))[:48]
        clip_name = f"{safe_rid}_{int(start_s * 1000)}_{int(end_s * 1000)}.{fmt}"
        out_path = vault.clips_dir / clip_name
        clip_res = extract_clip(
            audio_path,
            start_seconds=start_s,
            end_seconds=end_s,
            output_path=out_path,
            output_format=fmt,
        )
        return {
            "status": "ok",
            "recording_id": raw["recording_id"],
            "clip_filename": out_path.name,
            "clip_path": str(out_path),
            "download_url": f"/api/v1/vault/clips/{urllib.parse.quote(out_path.name, safe='')}",
            **clip_res,
        }

    def resolve_vault_audio_path(self, recording_id: str) -> tuple[Path, str]:
        vault = self._vault()
        pol = self._policy()
        raw = vault.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found.")
        pub = vault._row_to_public(raw)
        pol.ensure_recording_allowed(
            account=pub.get("account"),
            recording_id=pub.get("recording_id"),
            title=pub.get("title"),
            labels=pub.get("labels", []) + pub.get("local_tags", []),
            transcript_text=raw.get("transcript_text", ""),
        )
        ap = Path(str(raw.get("audio_path") or ""))
        if not ap.is_file():
            raise FileNotFoundError(f"Local audio file not found for {recording_id!r}.")
        return ap, self._audio_mime_for_path(ap)

    def resolve_vault_export_path(self, recording_id: str, kind: str) -> tuple[Path, str, str]:
        from .transcript_editor import discover_export_files

        vault = self._vault()
        pol = self._policy()
        raw = vault.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found.")
        pub = vault._row_to_public(raw)
        pol.ensure_recording_allowed(
            account=pub.get("account"),
            recording_id=pub.get("recording_id"),
            title=pub.get("title"),
            labels=pub.get("labels", []) + pub.get("local_tags", []),
            transcript_text=raw.get("transcript_text", ""),
        )
        exports = discover_export_files(raw)
        target_path_str = exports.get(kind)
        if not target_path_str:
            raise LookupError(f"Export {kind!r} not available for recording {recording_id!r}.")
        ep = Path(target_path_str)
        if not ep.is_file():
            raise FileNotFoundError(f"Export file missing: {ep.name}")
        mime_map = {
            ".pdf": "application/pdf",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".txt": "text/plain; charset=utf-8",
            ".md": "text/markdown; charset=utf-8",
            ".srt": "text/plain; charset=utf-8",
            ".vtt": "text/vtt; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }
        mime = mime_map.get(ep.suffix.lower()) or mimetypes.guess_type(str(ep))[0] or "application/octet-stream"
        return ep, mime, ep.name

    def resolve_clip_path(self, filename: str) -> tuple[Path, str]:
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            raise LookupError("Invalid clip filename.")
        vault = self._vault()
        cp = (vault.clips_dir / filename).resolve()
        if cp.parent != vault.clips_dir.resolve() or not cp.is_file():
            raise LookupError("Clip not found.")
        return cp, self._audio_mime_for_path(cp)

    def _record_activity(
        self,
        kind: str,
        title: str,
        *,
        account: str = "",
        detail: str = "",
        status: str = "ok",
    ) -> None:
        entry = {
            "at": _utc_now_iso(),
            "kind": kind,
            "account": account,
            "title": _sanitize_error_text(title),
            "detail": _sanitize_error_text(detail),
            "status": status,
        }
        with self._activity_lock:
            self._activity_feed.append(entry)
            if len(self._activity_feed) > 80:
                self._activity_feed = self._activity_feed[-80:]

    def _get_activity_feed(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._activity_lock:
            return list(reversed(self._activity_feed[-limit:]))

    def _get_sync_job_snapshot(self) -> dict[str, Any] | None:
        with self._sync_job_lock:
            return dict(self._sync_job) if self._sync_job is not None else None

    def watcher_overview_payload(self) -> dict[str, Any]:
        store = self._account_store()
        vault = self._vault()
        watcher = self._ensure_watcher()
        wst = watcher.status()
        rules = watcher.list_rules()
        hb = self.heartbeat_status()
        hb_accounts = hb.get("accounts") if isinstance(hb.get("accounts"), dict) else {}
        account_counts = self._vault_account_counts(vault)
        count_map = {c["account"].lower(): c for c in account_counts}
        sync_snap = self._get_sync_job_snapshot()
        sync_running = bool(sync_snap and sync_snap.get("status") == "running")
        sync_acct = str((sync_snap or {}).get("progress", {}).get("account") or (sync_snap or {}).get("account") or "").lower()

        # Compute live countdown to next watcher poll when running
        next_poll_in: float | None = None
        if wst.get("running"):
            interval = float(wst.get("poll_interval_seconds") or 30.0)
            last_p = str(wst.get("last_poll_at") or "").strip()
            if last_p:
                try:
                    dt_last = _dt.datetime.fromisoformat(last_p.replace("Z", "+00:00"))
                    elapsed = (_dt.datetime.now(_dt.timezone.utc) - dt_last).total_seconds()
                    next_poll_in = max(0.0, round(interval - elapsed, 1))
                except Exception:
                    next_poll_in = interval
            else:
                next_poll_in = interval
        wst["next_poll_in_seconds"] = next_poll_in

        from .auth import expected_email_for_profile, is_account_email_mismatch

        connected: list[dict[str, Any]] = []
        connected_keys: set[str] = set()
        for prof in store.list_accounts():
            safe = _safe_account_entry(prof)
            expected_em = expected_email_for_profile(prof)
            mismatched = is_account_email_mismatch(prof, prof.email)
            safe["expected_email"] = expected_em or safe.get("email", "")
            safe["email_mismatch"] = mismatched
            alias_low = safe["alias"].lower()
            email_low = str(safe.get("email") or "").lower()
            exp_low = expected_em.lower()
            local_part = exp_low.split("@", 1)[0] if "@" in exp_low else (email_low.split("@", 1)[0] if "@" in email_low else "")
            connected_keys.add(alias_low)
            if exp_low:
                connected_keys.add(exp_low)
            elif email_low:
                connected_keys.add(email_low)
            if local_part:
                connected_keys.add(local_part)
            matched_count = 0
            for key_cand in {alias_low, exp_low or email_low, local_part}:
                if key_cand and key_cand in count_map:
                    matched_count += int(count_map[key_cand]["count"])
            has_matching_rule = any(
                r.get("enabled", True)
                and (not r.get("account") or str(r.get("account")).lower() == alias_low)
                and r.get("action") in ("sync", "transcribe")
                for r in rules
            )
            hb_info = hb_accounts.get(safe["alias"]) if isinstance(hb_accounts, dict) else None
            safe["vault_recording_count"] = matched_count
            safe["auto_sync_configured"] = bool(safe.get("has_cookies") and not mismatched)
            safe["auto_sync_live"] = bool(wst.get("running") and safe.get("has_cookies") and not mismatched and (has_matching_rule or not rules))
            safe["tracked_remote_count"] = int(wst.get("tracked_accounts", {}).get(safe["alias"], 0))
            safe["is_syncing"] = bool(sync_running and (sync_acct in ("all", alias_low)))
            if mismatched:
                safe["session_health"] = {
                    "status": "account_mismatch",
                    "checked_at": str((hb_info or {}).get("checked_at") or safe.get("last_verified_at", "")),
                    "reauth_required": True,
                    "reason": f"Signed in as {safe.get('email')}, expected {expected_em} — reconnect in Chrome",
                }
            else:
                safe["session_health"] = (
                    {
                        "status": str(hb_info.get("status") or "healthy"),
                        "checked_at": str(hb_info.get("checked_at") or ""),
                        "reauth_required": bool(hb_info.get("reauth_required")),
                    }
                    if isinstance(hb_info, dict)
                    else {"status": "ready" if safe.get("has_cookies") else "unauthenticated", "checked_at": safe.get("last_verified_at", ""), "reauth_required": False}
                )
            connected.append(safe)

        vault_only = [
            c for c in account_counts if c["account"].lower() not in connected_keys
        ]

        return {
            "status": "ok",
            "watcher": wst,
            "rules": rules,
            "heartbeat": hb,
            "connected_accounts": connected,
            "vault_only_accounts": vault_only,
            "sync_job": sync_snap,
            "activity_feed": self._get_activity_feed(40),
            "privacy": {
                "locked": bool(self._policy().locked),
                "redaction_enabled": bool(getattr(self._policy(), "redaction_enabled", False)),
            },
        }

    def control_watcher(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action") or "status").strip().lower()
        watcher = self._ensure_watcher()

        if action == "status":
            return self.watcher_overview_payload()

        if action == "start":
            interval = float(body.get("poll_interval_seconds", 30.0))
            acct = str(body.get("account") or "").strip() or None
            if bool(body.get("ensure_auto_sync_rule", True)):
                existing = [
                    r for r in watcher.list_rules()
                    if r.get("enabled", True) and r.get("action") in ("sync", "transcribe")
                ]
                if not existing:
                    watcher.add_rule(
                        name="Auto-sync new recordings",
                        action="sync",
                        event_types=["recording_added", "recording_updated"],
                        account=acct,
                        cooldown_seconds=5.0,
                        enabled=True,
                    )
            if watcher.status().get("running") and abs(float(watcher.status().get("poll_interval_seconds", 0)) - interval) > 0.5:
                watcher.stop()
            watcher.start(poll_interval_seconds=interval, account=acct)
            cfg = self.load_config()
            cfg["watcher_enabled"] = True
            cfg["watcher_poll_interval_seconds"] = max(5.0, interval)
            cfg["watcher_account"] = acct or ""
            self.save_config(cfg)
            iv_sec = int(max(5, interval))
            if iv_sec >= 3600 and iv_sec % 3600 == 0:
                iv_label = f"{iv_sec // 3600}h"
            elif iv_sec >= 60 and iv_sec % 60 == 0:
                iv_label = f"{iv_sec // 60}m"
            else:
                iv_label = f"{iv_sec}s"
            self._record_activity(
                "watcher",
                "Live Auto-Sync started (persisted)",
                account=acct or "all accounts",
                detail=f"Polling every {iv_label} for new or updated recordings (auto-resumes on restart)",
                status="live",
            )
            res = self.watcher_overview_payload()
            res["message"] = f"Live auto-sync watcher started (polling every {iv_label}, persisted across restarts)."
            return res

        if action == "stop":
            watcher.stop()
            cfg = self.load_config()
            cfg["watcher_enabled"] = False
            self.save_config(cfg)
            self._record_activity(
                "watcher",
                "Live Auto-Sync paused",
                detail="Background polling stopped; manual Sync Now remains available",
                status="info",
            )
            res = self.watcher_overview_payload()
            res["message"] = "Live auto-sync watcher stopped."
            return res

        if action == "run_once":
            acct = str(body.get("account") or "").strip() or None
            dry = bool(body.get("dry_run", False))
            run_res = watcher.run_once(account=acct, dry_run=dry, seed_if_empty=False)
            ev_c = int(run_res.get("event_count", 0))
            tr_c = int(run_res.get("triggered_count", 0))
            self._record_activity(
                "poll",
                f"Cloud check complete ({ev_c} change(s), {tr_c} action(s))",
                account=acct or "all accounts",
                detail="No new recordings detected" if ev_c == 0 else f"Detected {ev_c} change(s) and triggered {tr_c} sync action(s)",
                status="ok",
            )
            res = self.watcher_overview_payload()
            res["run_result"] = run_res
            res["message"] = (
                f"Poll complete: {ev_c} event(s), {tr_c} action(s) triggered."
            )
            return res

        if action == "sync_now":
            acct = str(body.get("account") or "").strip() or None
            profile = str(body.get("resource_profile") or "balanced").strip().lower()
            if profile not in ("gentle", "balanced", "max"):
                profile = "balanced"
            with self._sync_job_lock:
                if self._sync_job and self._sync_job.get("status") == "running":
                    raise RuntimeError("A vault sync job is already running.")
                job_id = f"sync_{secrets.token_hex(5)}"
                self._sync_job = {
                    "job_id": job_id,
                    "status": "running",
                    "account": acct or "all",
                    "resource_profile": profile,
                    "message": (
                        f"Syncing recordings from {acct}…" if acct else "Syncing recordings from all connected accounts…"
                    ),
                    "started_at": _utc_now_iso(),
                    "finished_at": "",
                    "progress": {
                        "stage": "starting",
                        "account": acct or "all",
                        "account_email": "",
                        "account_index": 1,
                        "accounts_total": 1,
                        "current": 0,
                        "total": 0,
                        "pct": 0,
                        "current_title": "",
                        "current_action": "starting",
                        "downloaded_count": 0,
                        "updated_count": 0,
                        "skipped_count": 0,
                        "error_count": 0,
                        "last_error": "",
                        "recent_log": [],
                    },
                    "result": None,
                    "error": "",
                }

            def _on_progress(ev: dict[str, Any]) -> None:
                now_hms = _dt.datetime.now().strftime("%H:%M:%S")
                with self._sync_job_lock:
                    if not self._sync_job or self._sync_job.get("job_id") != job_id:
                        return
                    prog = self._sync_job.setdefault("progress", {})
                    cur = int(ev.get("current", prog.get("current", 0)) or 0)
                    tot = int(ev.get("total", prog.get("total", 0)) or 0)
                    pct = int(round((cur / tot) * 100)) if tot > 0 else 0
                    prog["stage"] = str(ev.get("stage") or prog.get("stage") or "syncing")
                    prog["account"] = str(ev.get("account") or prog.get("account") or "")
                    prog["account_email"] = str(ev.get("account_email") or prog.get("account_email") or "")
                    if "account_index" in ev:
                        prog["account_index"] = int(ev["account_index"])
                    if "accounts_total" in ev:
                        prog["accounts_total"] = int(ev["accounts_total"])
                    prog["current"] = cur
                    prog["total"] = tot
                    prog["pct"] = min(100, max(0, pct))
                    prog["current_title"] = str(ev.get("current_title") or "")
                    prog["current_action"] = str(ev.get("current_action") or "")
                    prog["downloaded_count"] = int(ev.get("downloaded_count", prog.get("downloaded_count", 0)) or 0)
                    prog["updated_count"] = int(ev.get("updated_count", prog.get("updated_count", 0)) or 0)
                    prog["skipped_count"] = int(ev.get("skipped_count", prog.get("skipped_count", 0)) or 0)
                    prog["error_count"] = int(ev.get("error_count", prog.get("error_count", 0)) or 0)
                    if ev.get("last_error"):
                        prog["last_error"] = _sanitize_error_text(str(ev["last_error"]))
                    if ev.get("log_line"):
                        logs = list(prog.get("recent_log") or [])
                        logs.append(f"[{now_hms}] {_sanitize_error_text(str(ev['log_line']))}")
                        prog["recent_log"] = logs[-40:]
                        act = str(ev.get("current_action") or "")
                        if act in ("downloaded", "error") or str(ev.get("stage") or "") == "listing":
                            self._record_activity(
                                "download" if act == "downloaded" else ("error" if act == "error" else "sync"),
                                str(ev.get("current_title") or ev.get("log_line")),
                                account=str(ev.get("account_email") or ev.get("account") or ""),
                                detail=str(ev.get("log_line")),
                                status="error" if act == "error" else ("new" if act == "downloaded" else "info"),
                            )
                    acct_label = prog["account_email"] or prog["account"] or "vault"
                    if tot > 0:
                        self._sync_job["message"] = (
                            f"Syncing {acct_label}: {cur}/{tot} ({prog['pct']}%) — "
                            f"{prog['downloaded_count']} new, {prog['updated_count']} in vault"
                            + (f", {prog['error_count']} error(s)" if prog["error_count"] else "")
                        )
                    else:
                        self._sync_job["message"] = f"Listing cloud recordings for {acct_label}…"

            def _sync_worker() -> None:
                from .client import RecorderClient
                from .sync import sync_account, sync_all_accounts

                try:
                    store = self._account_store()
                    client = RecorderClient(store=store)
                    vault = self._vault()
                    pol = self._policy()
                    if acct:
                        out = sync_account(
                            client,
                            vault,
                            pol,
                            account=acct,
                            resource_profile=profile,
                            progress_callback=_on_progress,
                        )
                    else:
                        out = sync_all_accounts(
                            client,
                            vault,
                            pol,
                            resource_profile=profile,
                            progress_callback=_on_progress,
                        )
                    with self._sync_job_lock:
                        if self._sync_job and self._sync_job.get("job_id") == job_id:
                            self._sync_job["status"] = "completed"
                            self._sync_job["finished_at"] = _utc_now_iso()
                            self._sync_job["result"] = out
                            if isinstance(out.get("results"), list):
                                items = [a for a in out["results"] if isinstance(a, dict)]
                            else:
                                items = [out] if isinstance(out, dict) else []
                            dl = sum(int(a.get("downloaded_audio_count", 0)) for a in items)
                            upd = sum(int(a.get("updated_metadata_count", 0)) for a in items)
                            errs = sum(int(a.get("error_count", 0)) for a in items)
                            tot_cloud = sum(int(a.get("cloud_total", 0)) for a in items)
                            prog = self._sync_job.setdefault("progress", {})
                            prog["stage"] = "completed"
                            prog["pct"] = 100
                            prog["current"] = tot_cloud
                            prog["total"] = tot_cloud
                            prog["downloaded_count"] = dl
                            prog["updated_count"] = upd
                            prog["error_count"] = errs
                            self._sync_job["message"] = (
                                f"Sync complete ({tot_cloud} checked): {dl} new downloaded, {upd} already in vault"
                                + (f", {errs} error(s)." if errs else ".")
                            )
                            self._record_activity(
                                "sync",
                                f"Sync complete ({dl} new, {upd} in vault)",
                                account=acct or "all accounts",
                                detail=self._sync_job["message"],
                                status="error" if errs else "ok",
                            )
                except Exception as exc:
                    safe_err = _sanitize_error_text(str(exc)) or "Sync failed"
                    with self._sync_job_lock:
                        if self._sync_job and self._sync_job.get("job_id") == job_id:
                            self._sync_job["status"] = "failed"
                            self._sync_job["finished_at"] = _utc_now_iso()
                            self._sync_job["error"] = safe_err
                            self._sync_job.setdefault("progress", {})["stage"] = "failed"
                            self._sync_job["message"] = f"Sync failed: {safe_err}"
                    self._record_activity(
                        "error",
                        "Vault sync failed",
                        account=acct or "all accounts",
                        detail=safe_err,
                        status="error",
                    )

            threading.Thread(target=_sync_worker, daemon=True, name=f"{SERVICE_ID}-sync").start()
            res = self.watcher_overview_payload()
            res["message"] = "Vault sync started in background."
            return res

        raise ValueError(f"Unknown watcher action {action!r}. Expected: status, start, stop, run_once, sync_now.")

    def list_safe_accounts(self) -> list[dict[str, Any]]:
        store = self._account_store()
        return [_safe_account_entry(prof) for prof in store.list_accounts()]

    def get_active_account_job(self) -> dict[str, Any] | None:
        """Return safe metadata for the currently running or most recent connect/refresh job."""
        with self._connect_jobs_lock:
            running = [j for j in self._connect_jobs.values() if j.get("status") == "running"]
            if running:
                target = running[-1]
            elif self._latest_connect_job_id and self._latest_connect_job_id in self._connect_jobs:
                target = self._connect_jobs[self._latest_connect_job_id]
            else:
                return None
            snap = dict(target)
            if isinstance(snap.get("account"), dict):
                snap["account"] = _safe_account_entry(snap["account"])
            return snap

    def resolve_account_avatar(self, account_key: str) -> tuple[bytes, str]:
        """Return locally cached Google account avatar bytes (or a crisp generated SVG initials fallback)."""
        from . import auth as auth_mod

        store = self._account_store()
        cached = auth_mod.find_cached_avatar_path(store, account_key)
        if cached is None:
            # Lazily cache once if this matches a connected account with saved cookies
            raw_low = str(account_key or "").strip().lower()
            stripped = raw_low[:-6] if raw_low.endswith("_drive") else raw_low
            for prof in store.list_accounts():
                alias_low = prof.alias.lower()
                email_low = str(prof.email or "").lower()
                local_part = email_low.split("@", 1)[0] if "@" in email_low else ""
                if raw_low in {alias_low, email_low, local_part} or stripped in {alias_low, email_low, local_part}:
                    cached = auth_mod.fetch_and_cache_account_avatar(store, prof)
                    break
        if cached is not None and cached.is_file():
            mime = mimetypes.guess_type(str(cached))[0] or "image/jpeg"
            return cached.read_bytes(), mime

        # Deterministic crisp circular SVG initials fallback (zero external network calls)
        clean = re.sub(r"_drive$|_gmail\.com$", "", str(account_key or "?").strip(), flags=re.I)
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", clean) if p]
        initials = (parts[0][0] + (parts[1][0] if len(parts) > 1 else (parts[0][1] if len(parts[0]) > 1 else ""))).upper() if parts else "?"
        palette = ("#d4a853", "#38bdf8", "#34d399", "#c084fc", "#fb923c", "#f472b6")
        h = sum(ord(ch) for ch in clean.lower()) % len(palette)
        ring = palette[h]
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">'
            f'<circle cx="32" cy="32" r="30" fill="#0f1b2e" stroke="{ring}" stroke-width="3"/>'
            f'<text x="32" y="39" text-anchor="middle" font-family="Segoe UI,sans-serif" '
            f'font-size="22" font-weight="700" fill="{ring}">{_html.escape(initials)}</text>'
            f"</svg>"
        ).encode("utf-8")
        return svg, "image/svg+xml; charset=utf-8"

    def accounts_payload(self) -> dict[str, Any]:
        store = self._account_store()
        accounts = [_safe_account_entry(prof) for prof in store.list_accounts()]
        return {
            "status": "ok",
            "accounts": accounts,
            "default_account": store.get_default_alias(),
            "active_job": self.get_active_account_job(),
            "dashboard_url": CANONICAL_URL,
        }

    def auth_browsers_payload(self) -> dict[str, Any]:
        from . import auth as auth_mod

        browsers = auth_mod.detect_installed_browsers()
        preferred = auth_mod.get_preferred_browser(self.state_dir)
        effective = auth_mod.resolve_browser_choice(None, state_dir=self.state_dir, require_chromium=True)
        return {
            "status": "ok",
            "browsers": browsers,
            "preferred_browser": preferred,
            "effective_browser": effective,
        }

    def save_preferred_browser(self, browser: str | None) -> dict[str, Any]:
        from . import auth as auth_mod

        res = auth_mod.set_preferred_browser(browser, state_dir=self.state_dir)
        return {"status": "ok", **res}

    def open_remote_debugging(self, browser: str | None = None) -> dict[str, Any]:
        from . import auth as auth_mod

        res = auth_mod.open_remote_debugging_setup(browser, state_dir=self.state_dir)
        return {"status": "ok", **res}

    def _prune_connect_jobs_locked(self, max_entries: int = 25) -> None:
        if len(self._connect_jobs) <= max_entries:
            return
        finished_ids = [
            jid for jid, job in self._connect_jobs.items()
            if job.get("status") != "running" and jid != self._latest_connect_job_id
        ]
        for jid in finished_ids[: max(0, len(self._connect_jobs) - max_entries)]:
            self._connect_jobs.pop(jid, None)

    def _launch_account_job(
        self,
        *,
        kind: str,
        alias_arg: str | None,
        display_alias: str,
        authuser: int,
        label: str = "",
        make_default: bool = False,
        browser: str | None = None,
        use_live_browser: bool | None = None,
    ) -> dict[str, Any]:
        with self._connect_jobs_lock:
            for existing in self._connect_jobs.values():
                if existing.get("status") == "running" and existing.get("alias") == display_alias:
                    raise RuntimeError(
                        f"A {existing.get('kind', 'connect')} job is already running for account {display_alias!r}."
                    )
            job_id = f"{kind}_{secrets.token_hex(6)}"
            self._connect_jobs[job_id] = {
                "job_id": job_id,
                "kind": kind,
                "alias": display_alias,
                "status": "running",
                "message": (
                    f"Waiting for Google Recorder sign-in ({display_alias}) — click Allow if Chrome prompts…"
                    if kind == "connect"
                    else f"Silently refreshing Google Recorder session ({display_alias})…"
                ),
                "started_at": _utc_now_iso(),
                "finished_at": "",
                "account": None,
                "error": "",
            }
            self._latest_connect_job_id = job_id
            self._prune_connect_jobs_locked()

        def _worker() -> None:
            from . import auth as auth_mod

            try:
                store = self._account_store()
                call_kwargs: dict[str, Any] = {
                    "alias": alias_arg,
                    "authuser": authuser,
                    "headless": (kind == "refresh"),
                }
                if browser:
                    call_kwargs["browser"] = browser
                if use_live_browser is not None:
                    call_kwargs["use_live_browser"] = use_live_browser
                res = auth_mod.browser_login_and_capture(store, **call_kwargs)
                if isinstance(res, dict) and res.get("status") == "needs_remote_debugging_toggle":
                    with self._connect_jobs_lock:
                        entry = self._connect_jobs.get(job_id)
                        if entry is not None:
                            entry["status"] = "needs_remote_debugging_toggle"
                            entry["finished_at"] = _utc_now_iso()
                            entry["message"] = str(res.get("message") or "Enable remote debugging in your browser first.")
                            entry["inspect_url"] = str(res.get("inspect_url") or "")
                            entry["browser_name"] = str(res.get("browser_name") or "")
                    return
                raw_acct = res.get("account") if isinstance(res, dict) else None
                final_alias = (
                    (str(raw_acct.get("alias")).strip() if isinstance(raw_acct, dict) and raw_acct.get("alias") else "")
                    or (alias_arg or "")
                    or display_alias
                )
                if kind == "connect" and final_alias:
                    if label:
                        for lbl in [part.strip() for part in label.split(",") if part.strip()]:
                            try:
                                store.add_label(final_alias, lbl)
                            except LookupError:
                                pass
                    if make_default:
                        try:
                            store.set_default_account(final_alias)
                        except LookupError:
                            pass

                safe_acct: dict[str, Any] | None = None
                if final_alias:
                    try:
                        safe_acct = _safe_account_entry(store.get_account(final_alias))
                    except LookupError:
                        safe_acct = _safe_account_entry(raw_acct) if isinstance(raw_acct, dict) else None
                elif isinstance(raw_acct, dict):
                    safe_acct = _safe_account_entry(raw_acct)

                with self._connect_jobs_lock:
                    entry = self._connect_jobs.get(job_id)
                    if entry is not None:
                        resolved_alias = (safe_acct or {}).get("alias") or final_alias
                        entry["status"] = "completed"
                        entry["alias"] = resolved_alias
                        entry["account"] = safe_acct
                        entry["auth_source"] = str(res.get("auth_source") or "") if isinstance(res, dict) else ""
                        entry["finished_at"] = _utc_now_iso()
                        email_str = f" ({safe_acct['email']})" if safe_acct and safe_acct.get("email") else ""
                        src_note = " via Live Browser Profile" if entry["auth_source"] == "live_browser_cdp" else ""
                        entry["message"] = (
                            f"Connected Google Recorder account {resolved_alias}{email_str}{src_note}."
                            if kind == "connect"
                            else f"Silently refreshed session for {resolved_alias}{email_str}."
                        )
            except Exception as exc:
                safe_err = _sanitize_error_text(str(exc)) or "Unknown error"
                with self._connect_jobs_lock:
                    entry = self._connect_jobs.get(job_id)
                    if entry is not None:
                        entry["status"] = "failed"
                        entry["error"] = safe_err
                        entry["finished_at"] = _utc_now_iso()
                        entry["message"] = f"{kind.capitalize()} failed for {display_alias}: {safe_err}"

        t = threading.Thread(
            target=_worker,
            daemon=True,
            name=f"{SERVICE_ID}-{kind}-{display_alias}",
        )
        t.start()
        return {
            "status": "started",
            "job_id": job_id,
            "alias": display_alias,
            "kind": kind,
        }

    def start_connect_account_job(
        self,
        *,
        alias: str = "",
        label: str = "",
        make_default: bool = False,
        authuser: int = 0,
        browser: str | None = None,
        use_live_browser: bool | None = None,
    ) -> dict[str, Any]:
        from .auth import slugify_account

        try:
            authuser_int = int(authuser)
        except (TypeError, ValueError) as exc:
            raise ValueError("authuser must be a non-negative integer.") from exc
        if authuser_int < 0:
            raise ValueError("authuser must be a non-negative integer.")

        raw_alias = str(alias or "").strip()
        alias_arg = slugify_account(raw_alias) if raw_alias else None
        display_alias = alias_arg or f"account_{authuser_int}"
        browser_clean = str(browser or "").strip() or None
        return self._launch_account_job(
            kind="connect",
            alias_arg=alias_arg,
            display_alias=display_alias,
            authuser=authuser_int,
            label=str(label or "").strip(),
            make_default=bool(make_default),
            browser=browser_clean,
            use_live_browser=use_live_browser,
        )

    def start_refresh_account_job(self, *, account: str = "") -> dict[str, Any]:
        store = self._account_store()
        prof = store.get_account(str(account or "").strip() or None)
        return self._launch_account_job(
            kind="refresh",
            alias_arg=prof.alias,
            display_alias=prof.alias,
            authuser=int(prof.authuser),
        )

    def handle_account_action(self, *, action: str, account: str, label: str = "") -> dict[str, Any]:
        act = str(action or "").strip().lower()
        acct = str(account or "").strip()
        lbl = str(label or "").strip()
        if act not in ("set_default", "add_label", "remove_label", "remove"):
            raise ValueError(
                f"Unknown account action {act!r}. Expected one of: set_default, add_label, remove_label, remove."
            )
        if not acct:
            raise ValueError("account is required.")
        store = self._account_store()
        if act == "set_default":
            prof = store.set_default_account(acct)
            return {
                "status": "ok",
                "action": act,
                "account": _safe_account_entry(prof),
                "default_account": store.get_default_alias(),
                "accounts": self.list_safe_accounts(),
            }
        if act == "add_label":
            if not lbl:
                raise ValueError("label is required for add_label.")
            prof = store.add_label(acct, lbl)
            return {
                "status": "ok",
                "action": act,
                "account": _safe_account_entry(prof),
                "default_account": store.get_default_alias(),
                "accounts": self.list_safe_accounts(),
            }
        if act == "remove_label":
            if not lbl:
                raise ValueError("label is required for remove_label.")
            prof = store.remove_label(acct, lbl)
            return {
                "status": "ok",
                "action": act,
                "account": _safe_account_entry(prof),
                "default_account": store.get_default_alias(),
                "accounts": self.list_safe_accounts(),
            }
        # act == "remove" — never deletes local vault audio files
        removed = store.remove_account(acct)
        return {
            "status": "ok",
            "action": act,
            "removed": _safe_account_entry(removed.get("removed", {})),
            "vault_preserved": bool(removed.get("vault_preserved", True)),
            "default_account": removed.get("default_account"),
            "accounts": self.list_safe_accounts(),
        }

    def health_payload(self) -> dict[str, Any]:
        cfg = self.load_config()
        return {
            "status": "ok",
            "service": SERVICE_ID,
            "name": SERVICE_NAME,
            "mode": cfg["mode"],
            "running": self.is_running,
            "dashboard_url": CANONICAL_URL,
        }

    def hosting_status(self, *, include_summary: bool = True) -> dict[str, Any]:
        cfg = self.load_config()
        mode = cfg["mode"]
        active_port = self._bound_port if self.is_running and self._bound_port else cfg["port"]
        active_host = self._bound_host if self.is_running and self._bound_host else bind_host_for_mode(mode)
        lan_ips = detect_lan_ipv4_addresses()
        lan_urls = [f"http://{ip}:{active_port}/" for ip in lan_ips] if mode == "intranet" else []
        mcp_http_port = cfg["mcp_http_port"]
        mcp_http_urls = [f"http://{ip}:{mcp_http_port}/mcp" for ip in lan_ips] if mode == "intranet" else []
        token_configured = bool(cfg.get("bearer_token"))
        token_preview = mask_bearer_token(cfg.get("bearer_token"))

        payload: dict[str, Any] = {
            "status": "ok",
            "service": SERVICE_ID,
            "name": SERVICE_NAME,
            "version": __version__,
            "mode": mode,
            "expected_exposure": mode,
            "running": self.is_running,
            "bind_host": active_host,
            "port": active_port,
            "mcp_http_port": mcp_http_port,
            "local_hostname": LOCAL_HOSTNAME,
            "dashboard_url": CANONICAL_URL,
            "canonical_url": CANONICAL_URL,
            "health_url": f"https://{LOCAL_HOSTNAME}/api/v1/health",
            "hosting_api_url": f"https://{LOCAL_HOSTNAME}/api/v1/hosting",
            "lan_ips": lan_ips,
            "lan_urls": lan_urls,
            "mcp_http_urls": mcp_http_urls,
            "require_auth": bool(cfg["require_auth"]),
            "token_configured": token_configured,
            "token_preview": token_preview,
            "auth": {
                "require_auth": bool(cfg["require_auth"]),
                "token_configured": token_configured,
                "token_preview": token_preview,
            },
            "server_manager_url": SERVER_MANAGER_URL.rstrip("/") + "/",
            "config_path": str(hosting_config_path(self.state_dir)),
            "updated_at": cfg.get("updated_at", ""),
        }
        if include_summary:
            payload["summary"] = self._safe_summary()
        return payload

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        mgr = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover - keep stdio clean
                return

            def _send_bytes(self, status: int, content_type: str, body: bytes, extra_headers: dict[str, str] | None = None) -> None:
                # Drain any unread small POST body before closing so Windows Winsock never sends TCP RST (WinError 10053)
                if getattr(self, "command", "") == "POST" and not getattr(self, "_body_consumed", False):
                    try:
                        clen = int(self.headers.get("Content-Length") or 0)
                        if 0 < clen <= 262_144:
                            self.rfile.read(clen)
                        self._body_consumed = True
                    except Exception:
                        pass
                payload_bytes = body
                use_gzip = False
                if (
                    len(body) > 1024
                    and "gzip" in str(self.headers.get("Accept-Encoding") or "").lower()
                    and any(
                        ct in content_type.lower()
                        for ct in ("application/json", "text/html", "text/plain", "text/markdown", "image/svg+xml")
                    )
                ):
                    try:
                        compressed = gzip.compress(body, compresslevel=5)
                        if len(compressed) < len(body):
                            payload_bytes = compressed
                            use_gzip = True
                    except Exception:
                        payload_bytes = body
                        use_gzip = False
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                if use_gzip:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Content-Length", str(len(payload_bytes)))
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(payload_bytes)

            def _send_json(self, payload: dict[str, Any], status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send_bytes(status, "application/json; charset=utf-8", raw, extra_headers=extra_headers)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                self._body_consumed = True
                if length <= 0:
                    return {}
                if length > 262_144:
                    raise ValueError("Request body too large.")
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object.")
                return data

            def _check_access(self, query_token: str = "") -> tuple[bool, bool]:
                """Return (allowed, is_loopback); writes 401/403 response if disallowed."""
                cfg = mgr.load_config()
                loopback = is_loopback_request(self.client_address[0], self.headers)
                if loopback:
                    return True, True
                if cfg["mode"] != "intranet":
                    self._send_json(
                        {"status": "error", "error": "Service is in local_only mode; non-loopback requests are forbidden."},
                        status=403,
                    )
                    return False, False
                if cfg.get("require_auth", True):
                    provided = extract_bearer_token(self.headers) or str(query_token or "").strip()
                    if not verify_bearer_token(provided, cfg.get("bearer_token", "")):
                        self._send_json(
                            {"status": "error", "error": "Bearer authentication required for Intranet (LAN) access."},
                            status=401,
                            extra_headers={"WWW-Authenticate": 'Bearer realm="Roshi Recorder MCP"'},
                        )
                        return False, False
                return True, False

            def _stream_file_range(
                self,
                file_path: Path,
                content_type: str,
                *,
                head_only: bool = False,
                disposition: str | None = None,
            ) -> None:
                total = file_path.stat().st_size
                range_hdr = str(self.headers.get("Range") or "").strip()
                start = 0
                end = max(0, total - 1)
                status = 200

                if range_hdr and total > 0 and range_hdr.lower().startswith("bytes="):
                    spec = range_hdr[6:].split(",", 1)[0].strip()
                    if "-" in spec:
                        s_part, e_part = spec.split("-", 1)
                        try:
                            if s_part == "" and e_part:
                                suffix = int(e_part)
                                start = max(0, total - suffix)
                                end = total - 1
                            else:
                                start = int(s_part)
                                end = int(e_part) if e_part else (total - 1)
                        except ValueError:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{total}")
                            self.send_header("Content-Length", "0")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            return
                        if start < 0 or start >= total or end < start:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{total}")
                            self.send_header("Content-Length", "0")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            return
                        end = min(end, total - 1)
                        status = 206

                length = max(0, (end - start + 1) if total > 0 else 0)
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                if disposition:
                    self.send_header("Content-Disposition", disposition)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Connection", "close")
                self.end_headers()
                if head_only or length == 0:
                    return
                try:
                    with file_path.open("rb") as fh:
                        fh.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = fh.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return

            def do_HEAD(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)
                qtok = (qs.get("token") or [""])[0]
                if path.startswith("/api/v1/vault/audio/"):
                    allowed, _ = self._check_access(query_token=qtok)
                    if not allowed:
                        return
                    rid = urllib.parse.unquote(path[len("/api/v1/vault/audio/"):]).strip("/")
                    try:
                        ap, mime = mgr.resolve_vault_audio_path(rid)
                    except PermissionError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=403)
                        return
                    except (LookupError, FileNotFoundError) as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=404)
                        return
                    self._stream_file_range(ap, mime, head_only=True)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path

                if path == "/api/v1/health":
                    self._send_json(mgr.health_payload(), status=200)
                    return

                if path in ("/", "/index.html", "/setup"):
                    cfg = mgr.load_config()
                    loopback = is_loopback_request(self.client_address[0], self.headers)
                    if not loopback and cfg["mode"] != "intranet":
                        self._send_json(
                            {"status": "error", "error": "Service is in local_only mode."},
                            status=403,
                        )
                        return
                    html_bytes = render_dashboard_html().encode("utf-8")
                    self._send_bytes(200, "text/html; charset=utf-8", html_bytes)
                    return

                if path == "/manifest.webmanifest":
                    cfg = mgr.load_config()
                    loopback = is_loopback_request(self.client_address[0], self.headers)
                    if not loopback and cfg["mode"] != "intranet":
                        self._send_json(
                            {"status": "error", "error": "Service is in local_only mode."},
                            status=403,
                        )
                        return
                    from .desktop_app import build_manifest_json

                    manifest_bytes = json.dumps(build_manifest_json(), indent=2, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(200, "application/manifest+json; charset=utf-8", manifest_bytes)
                    return

                if path == "/sw.js":
                    cfg = mgr.load_config()
                    loopback = is_loopback_request(self.client_address[0], self.headers)
                    if not loopback and cfg["mode"] != "intranet":
                        self._send_json(
                            {"status": "error", "error": "Service is in local_only mode."},
                            status=403,
                        )
                        return
                    from .desktop_app import SERVICE_WORKER_JS

                    self._send_bytes(
                        200,
                        "application/javascript; charset=utf-8",
                        SERVICE_WORKER_JS.encode("utf-8"),
                        extra_headers={"Service-Worker-Allowed": "/"},
                    )
                    return

                if path == "/api/v1/app/status":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    from .desktop_app import find_installed_pwa_or_app, get_desktop_session_info

                    info = find_installed_pwa_or_app(state_dir=mgr.state_dir)
                    info["status"] = "ok"
                    info["desktop_session"] = get_desktop_session_info()
                    self._send_json(info, status=200)
                    return

                if path.startswith("/assets/"):
                    fname = path[len("/assets/"):]
                    if "/" in fname or "\\" in fname or fname not in ALLOWED_ASSETS:
                        self._send_json({"status": "error", "error": "Asset not found."}, status=404)
                        return
                    asset_path = ASSETS_DIR / fname
                    if not asset_path.is_file():
                        self._send_json({"status": "error", "error": "Asset not found."}, status=404)
                        return
                    ctype, _ = mimetypes.guess_type(str(asset_path))
                    self._send_bytes(200, ctype or "application/octet-stream", asset_path.read_bytes())
                    return

                if path == "/api/v1/heartbeat":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    self._send_json(mgr.heartbeat_status(), status=200)
                    return

                if path == "/api/v1/hosting":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    self._send_json(mgr.hosting_status(), status=200)
                    return

                if path == "/api/v1/accounts":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    self._send_json(mgr.accounts_payload(), status=200)
                    return

                if path.startswith("/api/v1/accounts/avatar/"):
                    qs = urllib.parse.parse_qs(parsed.query)
                    allowed, _ = self._check_access(query_token=(qs.get("token") or [""])[0])
                    if not allowed:
                        return
                    acct_key = urllib.parse.unquote(path[len("/api/v1/accounts/avatar/"):]).strip("/")
                    body_bytes, ctype = mgr.resolve_account_avatar(acct_key)
                    self._send_bytes(
                        200,
                        ctype,
                        body_bytes,
                        extra_headers={"Cache-Control": "private, max-age=3600"},
                    )
                    return

                if path == "/api/v1/auth/browsers":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    self._send_json(mgr.auth_browsers_payload(), status=200)
                    return

                if path == "/api/v1/watcher":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    self._send_json(mgr.watcher_overview_payload(), status=200)
                    return

                if path == "/api/v1/vault/recordings":
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    qs = urllib.parse.parse_qs(parsed.query)
                    try:
                        payload = mgr.list_vault_recordings(
                            q=(qs.get("q") or [""])[0],
                            account=(qs.get("account") or [""])[0],
                            source=(qs.get("source") or [""])[0],
                            tag=(qs.get("tag") or [""])[0],
                            limit=int((qs.get("limit") or ["300"])[0]),
                            offset=int((qs.get("offset") or ["0"])[0]),
                        )
                        self._send_json(payload, status=200)
                    except Exception as exc:
                        self._send_json({"status": "error", "error": _sanitize_error_text(str(exc))}, status=500)
                    return

                if path.startswith("/api/v1/vault/recordings/"):
                    allowed, _ = self._check_access()
                    if not allowed:
                        return
                    rid = urllib.parse.unquote(path[len("/api/v1/vault/recordings/"):]).strip("/")
                    if not rid or "/" in rid:
                        self._send_json({"status": "error", "error": "Invalid recording ID."}, status=400)
                        return
                    try:
                        payload = mgr.get_vault_recording_studio(rid)
                        self._send_json(payload, status=200)
                    except PermissionError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=403)
                    except LookupError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=404)
                    except Exception as exc:
                        self._send_json({"status": "error", "error": _sanitize_error_text(str(exc))}, status=500)
                    return

                if path.startswith("/api/v1/vault/audio/"):
                    qs = urllib.parse.parse_qs(parsed.query)
                    allowed, _ = self._check_access(query_token=(qs.get("token") or [""])[0])
                    if not allowed:
                        return
                    rid = urllib.parse.unquote(path[len("/api/v1/vault/audio/"):]).strip("/")
                    try:
                        ap, mime = mgr.resolve_vault_audio_path(rid)
                    except PermissionError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=403)
                        return
                    except (LookupError, FileNotFoundError) as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=404)
                        return
                    self._stream_file_range(ap, mime, head_only=False)
                    return

                if path.startswith("/api/v1/vault/export/"):
                    qs = urllib.parse.parse_qs(parsed.query)
                    allowed, _ = self._check_access(query_token=(qs.get("token") or [""])[0])
                    if not allowed:
                        return
                    rest = path[len("/api/v1/vault/export/"):].strip("/")
                    parts = rest.split("/", 1)
                    if len(parts) != 2:
                        self._send_json({"status": "error", "error": "Expected /api/v1/vault/export/<id>/<kind>."}, status=400)
                        return
                    rid = urllib.parse.unquote(parts[0])
                    kind = urllib.parse.unquote(parts[1])
                    try:
                        ep, mime, fname = mgr.resolve_vault_export_path(rid, kind)
                    except PermissionError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=403)
                        return
                    except (LookupError, FileNotFoundError) as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=404)
                        return
                    preview_mode = (qs.get("preview") or [""])[0].strip().lower()
                    if preview_mode == "html" and ep.suffix.lower() == ".docx":
                        html_doc = _render_docx_preview_html(ep)
                        self._send_bytes(200, "text/html; charset=utf-8", html_doc.encode("utf-8"))
                        return
                    dl = (qs.get("download") or ["0"])[0] in ("1", "true", "yes")
                    safe_name = re.sub(r'[^A-Za-z0-9._ -]+', "_", fname)
                    disp = f'{"attachment" if dl else "inline"}; filename="{safe_name}"'
                    self._stream_file_range(ep, mime, head_only=False, disposition=disp)
                    return

                if path.startswith("/api/v1/vault/clips/"):
                    qs = urllib.parse.parse_qs(parsed.query)
                    allowed, _ = self._check_access(query_token=(qs.get("token") or [""])[0])
                    if not allowed:
                        return
                    fname = urllib.parse.unquote(path[len("/api/v1/vault/clips/"):]).strip("/")
                    try:
                        cp, mime = mgr.resolve_clip_path(fname)
                    except LookupError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=404)
                        return
                    safe_name = re.sub(r'[^A-Za-z0-9._ -]+', "_", cp.name)
                    self._stream_file_range(cp, mime, head_only=False, disposition=f'attachment; filename="{safe_name}"')
                    return

                self._send_json({"status": "error", "error": "Not found."}, status=404)

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path

                if path in ("/api/v1/app/install", "/api/v1/app/dismiss-install", "/api/v1/app/open"):
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": f"{path} is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception as exc:
                        self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                        return
                    from . import desktop_app as dapp

                    cfg = mgr.load_config()
                    active_port = mgr.bound_port or cfg["port"]

                    if path == "/api/v1/app/dismiss-install":
                        self._send_json(dapp.dismiss_app_install(state_dir=mgr.state_dir), status=200)
                        return

                    if path == "/api/v1/app/install":
                        create_desk = bool(body.get("create_desktop_shortcut", True))
                        res = dapp.install_local_desktop_app(
                            port=active_port,
                            logo_path=ASSETS_DIR / "logo.png",
                            state_dir=mgr.state_dir,
                            create_desktop_shortcut=create_desk,
                        )
                        self._send_json(res, status=200 if res.get("status") == "ok" else 400)
                        return

                    if path == "/api/v1/app/open":
                        res = dapp.open_dashboard_window(
                            port=active_port,
                            state_dir=mgr.state_dir,
                            start_server_fn=lambda: mgr.hosting_status(),
                            allow_delegate=False,
                        )
                        self._send_json(res, status=200)
                        return

                if path == "/api/v1/heartbeat":
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": "/api/v1/heartbeat POST is restricted to loopback."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception:
                        body = {}
                    res = mgr.run_heartbeat_once(
                        account=str(body.get("account") or "").strip() or None,
                        allow_headless_refresh=bool(body.get("allow_headless_refresh", True)),
                    )
                    self._send_json(res, status=200)
                    return

                if path in ("/api/v1/auth/browser", "/api/v1/auth/open-remote-debugging"):
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": f"{path} is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception as exc:
                        self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                        return
                    try:
                        if path == "/api/v1/auth/browser":
                            res = mgr.save_preferred_browser(str(body.get("browser") or ""))
                        else:
                            res = mgr.open_remote_debugging(str(body.get("browser") or "").strip() or None)
                        self._send_json(res, status=200)
                    except ValueError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=400)
                    except Exception as exc:
                        self._send_json({"status": "error", "error": _sanitize_error_text(str(exc))}, status=500)
                    return

                if path in ("/api/v1/accounts/connect", "/api/v1/accounts/refresh", "/api/v1/accounts/action"):
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": f"{path} is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception as exc:
                        self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                        return

                    if path == "/api/v1/accounts/connect":
                        try:
                            ulb = body.get("use_live_browser", None)
                            if ulb is not None:
                                ulb = bool(ulb)
                            res = mgr.start_connect_account_job(
                                alias=str(body.get("alias") or ""),
                                label=str(body.get("label") or ""),
                                make_default=bool(body.get("make_default", False)),
                                authuser=body.get("authuser", 0),
                                browser=str(body.get("browser") or "").strip() or None,
                                use_live_browser=ulb,
                            )
                            self._send_json(res, status=200)
                        except ValueError as exc:
                            self._send_json({"status": "error", "error": str(exc)}, status=400)
                        except RuntimeError as exc:
                            self._send_json(
                                {
                                    "status": "error",
                                    "error": str(exc),
                                    "active_job": mgr.get_active_account_job(),
                                },
                                status=409,
                            )
                        return

                    if path == "/api/v1/accounts/refresh":
                        try:
                            res = mgr.start_refresh_account_job(
                                account=str(body.get("account") or body.get("alias") or ""),
                            )
                            self._send_json(res, status=200)
                        except LookupError as exc:
                            self._send_json({"status": "error", "error": str(exc)}, status=404)
                        except RuntimeError as exc:
                            self._send_json(
                                {
                                    "status": "error",
                                    "error": str(exc),
                                    "active_job": mgr.get_active_account_job(),
                                },
                                status=409,
                            )
                        return

                    if path == "/api/v1/accounts/action":
                        try:
                            res = mgr.handle_account_action(
                                action=str(body.get("action") or ""),
                                account=str(body.get("account") or body.get("alias") or ""),
                                label=str(body.get("label") or ""),
                            )
                            self._send_json(res, status=200)
                        except LookupError as exc:
                            self._send_json({"status": "error", "error": str(exc)}, status=404)
                        except ValueError as exc:
                            self._send_json({"status": "error", "error": str(exc)}, status=400)
                        return

                if path == "/api/v1/watcher":
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": "/api/v1/watcher POST is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception as exc:
                        self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                        return
                    try:
                        res = mgr.control_watcher(body)
                        self._send_json(res, status=200)
                    except ValueError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=400)
                    except RuntimeError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=409)
                    except Exception as exc:
                        self._send_json({"status": "error", "error": _sanitize_error_text(str(exc))}, status=500)
                    return

                if path == "/api/v1/vault/batch-analyze":
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": "/api/v1/vault/batch-analyze is strictly restricted to loopback."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception as exc:
                        self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                        return
                    self._send_json(mgr.start_batch_analyze_job(body), status=200)
                    return

                if path.startswith("/api/v1/vault/recordings/") and (
                    path.endswith("/edit")
                    or path.endswith("/clip")
                    or path.endswith("/tags")
                    or path.endswith("/transcribe")
                    or path.endswith("/analyze")
                    or path.endswith("/rename")
                    or path.endswith("/reanalyze-speakers")
                    or path.endswith("/reanalyze-audio")
                    or path.endswith("/ai-modify")
                    or path.endswith("/answer-question")
                ):
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json(
                            {"status": "error", "error": f"{path} is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    try:
                        body = self._read_json()
                    except Exception as exc:
                        self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                        return
                    action_suffix = path.rsplit("/", 1)[-1]
                    rid = urllib.parse.unquote(
                        path[len("/api/v1/vault/recordings/") : -(len(action_suffix) + 1)]
                    ).strip("/")
                    if not rid or "/" in rid:
                        self._send_json({"status": "error", "error": "Invalid recording ID."}, status=400)
                        return
                    try:
                        if action_suffix == "edit":
                            res = mgr.edit_vault_recording_transcript(rid, body)
                        elif action_suffix == "clip":
                            res = mgr.clip_vault_recording(rid, body)
                        elif action_suffix == "tags":
                            res = mgr.update_vault_recording_tags(rid, body)
                        elif action_suffix == "analyze":
                            res = mgr.analyze_vault_recording(rid, body)
                        elif action_suffix == "rename":
                            res = mgr.rename_vault_recording(rid, body)
                        elif action_suffix == "reanalyze-speakers":
                            res = mgr.reanalyze_vault_speakers(rid, body)
                        elif action_suffix == "reanalyze-audio":
                            res = mgr.reanalyze_vault_audio(rid, body)
                        elif action_suffix == "ai-modify":
                            res = mgr.ai_modify_vault_recording(rid, body)
                        elif action_suffix == "answer-question":
                            res = mgr.answer_vault_question(rid, body)
                        else:
                            res = mgr.start_transcribe_recording_job(rid, body)
                        self._send_json(res, status=200)
                    except PermissionError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=403)
                    except (LookupError, FileNotFoundError) as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=404)
                    except ValueError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=400)
                    except RuntimeError as exc:
                        self._send_json({"status": "error", "error": str(exc)}, status=409)
                    except Exception as exc:
                        self._send_json({"status": "error", "error": _sanitize_error_text(str(exc))}, status=500)
                    return

                if path != "/api/v1/hosting":
                    self._send_json({"status": "error", "error": "Not found."}, status=404)
                    return

                allowed, loopback = self._check_access()
                if not allowed:
                    return

                try:
                    body = self._read_json()
                except Exception as exc:
                    self._send_json({"status": "error", "error": f"Invalid JSON payload: {exc}"}, status=400)
                    return

                action = str(body.get("action") or "").strip().lower()
                mode_arg = str(body.get("mode") or body.get("expected_exposure") or "").strip().lower()
                if not action and mode_arg:
                    if mode_arg == "intranet":
                        action = "enable_intranet"
                    elif mode_arg == "local_only":
                        action = "disable_intranet"
                    else:
                        self._send_json(
                            {"status": "error", "error": f"Unsupported mode: {mode_arg!r}"},
                            status=400,
                        )
                        return
                if not action:
                    action = "status"

                if action == "reveal_token":
                    if not loopback:
                        self._send_json(
                            {"status": "error", "error": "reveal_token is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    cfg = mgr.load_config()
                    raw_tok = cfg.get("bearer_token", "")
                    self._send_json(
                        {
                            "status": "ok",
                            "bearer_token": raw_tok,
                            "token_configured": bool(raw_tok),
                            "token_preview": mask_bearer_token(raw_tok),
                        },
                        status=200,
                    )
                    return

                if action == "stop":
                    if not loopback:
                        self._send_json(
                            {"status": "error", "error": "stop is strictly restricted to loopback requests."},
                            status=403,
                        )
                        return
                    self._send_json({"status": "ok", "stopping": True, "service": SERVICE_ID}, status=200)
                    threading.Thread(target=mgr._deferred_stop, daemon=True, name="roshi-recorder-stop").start()
                    return

                if action == "status":
                    self._send_json(mgr.hosting_status(), status=200)
                    return

                if action == "enable_intranet":
                    req_auth = bool(body.get("require_auth", True))
                    res, need_rebind = mgr._apply_mode_change("intranet", require_auth=req_auth, rebind_now=False)
                    if need_rebind:
                        mgr._rebind_done.clear()
                    self._send_json(res, status=200)
                    if need_rebind:
                        threading.Thread(target=mgr._deferred_rebind, daemon=True, name="roshi-recorder-rebind").start()
                    return

                if action == "disable_intranet":
                    res, need_rebind = mgr._apply_mode_change("local_only", require_auth=True, rebind_now=False)
                    if need_rebind:
                        mgr._rebind_done.clear()
                    self._send_json(res, status=200)
                    if need_rebind:
                        threading.Thread(target=mgr._deferred_rebind, daemon=True, name="roshi-recorder-rebind").start()
                    return

                if action == "rotate_token":
                    res = mgr.rotate_token()
                    self._send_json(res, status=200)
                    return

                self._send_json(
                    {
                        "status": "error",
                        "error": (
                            f"Unknown action {action!r}. Expected one of: status, enable_intranet, "
                            "disable_intranet, rotate_token, reveal_token, stop."
                        ),
                    },
                    status=400,
                )

        return _Handler

    def _deferred_stop(self) -> None:
        time.sleep(0.08)
        self.stop_server()

    def _deferred_rebind(self) -> None:
        try:
            time.sleep(0.03)
            with self._lock:
                if not self.is_running:
                    return
                cfg = self.load_config()
                target_port = self._bound_port or cfg["port"]
                self.stop_server()
                try:
                    self.start_server(port=target_port, background=True, sync_sm=True)
                except OSError:
                    pass
        finally:
            self._rebind_done.set()

    def _apply_mode_change(
        self,
        new_mode: str,
        *,
        require_auth: bool = True,
        rebind_now: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        with self._lock:
            cfg = self.load_config()
            cfg["mode"] = new_mode
            if new_mode == "intranet":
                cfg["require_auth"] = bool(require_auth)
                if not cfg.get("bearer_token"):
                    cfg["bearer_token"] = generate_bearer_token()
            cfg = self.save_config(cfg)

            desired_host = bind_host_for_mode(new_mode)
            need_rebind = bool(self.is_running and self._bound_host != desired_host)
            if need_rebind and rebind_now:
                target_port = self._bound_port or cfg["port"]
                self.stop_server()
                self.start_server(port=target_port, background=True, sync_sm=False)
                need_rebind = False

            sync_server_manager(cfg, port_override=self._bound_port or cfg["port"], async_call=True)
            status = self.hosting_status()
            status["bind_host"] = desired_host
            return status, need_rebind

    def enable_intranet(self, *, require_auth: bool = True) -> dict[str, Any]:
        status, _ = self._apply_mode_change("intranet", require_auth=require_auth, rebind_now=True)
        return status

    def disable_intranet(self) -> dict[str, Any]:
        status, _ = self._apply_mode_change("local_only", require_auth=True, rebind_now=True)
        return status

    def rotate_token(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.load_config()
            cfg["bearer_token"] = generate_bearer_token()
            self.save_config(cfg)
            return self.hosting_status()

    def start_server(
        self,
        *,
        port: int | None = None,
        background: bool = True,
        sync_sm: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            cfg = self.load_config()
            bind_host = bind_host_for_mode(cfg["mode"])
            target_port = int(cfg["port"] if port is None else port)

            if self.is_running:
                if self._bound_host == bind_host and (port is None or self._bound_port == target_port):
                    if sync_sm:
                        sync_server_manager(cfg, port_override=self._bound_port, async_call=True)
                    return self.hosting_status()
                self.stop_server()

            if port is not None and port > 0 and cfg["port"] != target_port:
                cfg["port"] = target_port
                cfg = self.save_config(cfg)

            handler_cls = self._build_handler()
            from .lan_share import wrap_handler_with_lan_share

            def _lan_state(_h: Any) -> dict[str, Any]:
                c = self.load_config()
                mode_v = c.get("mode") if isinstance(c, dict) else getattr(c, "mode", "local_only")
                req_v = c.get("require_auth", True) if isinstance(c, dict) else getattr(c, "require_auth", True)
                tok_v = c.get("bearer_token", "") if isinstance(c, dict) else getattr(c, "bearer_token", "")
                port_v = self._bound_port or (c.get("port") if isinstance(c, dict) else getattr(c, "port", target_port))
                return {
                    "intranet_enabled": str(mode_v or "local_only") == "intranet" or bind_host in ("0.0.0.0", "::"),
                    "require_auth": bool(req_v),
                    "bearer_token": str(tok_v or "").strip(),
                    "port": int(port_v or target_port),
                }

            handler_cls = wrap_handler_with_lan_share(
                handler_cls,
                service_name=SERVICE_NAME,
                local_hostname=LOCAL_HOSTNAME,
                get_state_fn=_lan_state,
            )
            from .lan_share import bind_http_server_with_fallback

            httpd, _actual_p, _fell_back = bind_http_server_with_fallback(
                _SanctuaryHTTPServer, bind_host, target_port, handler_cls
            )
            actual_port = int(httpd.server_address[1])
            self._server = httpd
            self._bound_host = bind_host
            self._bound_port = actual_port

            if sync_sm:
                sync_server_manager(cfg, port_override=actual_port, async_call=True)

            self._start_heartbeat()
            self._restore_watcher_if_enabled()

            if background:
                t = threading.Thread(
                    target=httpd.serve_forever,
                    kwargs={"poll_interval": 0.25},
                    daemon=True,
                    name=f"{SERVICE_ID}-hosting",
                )
                self._thread = t
                t.start()
                return self.hosting_status()

        # Foreground blocking mode
        try:
            self._write_pid_file(actual_port)
            httpd.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop_server()
            self._clear_pid_file()
        return self.hosting_status()

    def _ensure_heartbeat(self) -> Any:
        hb = getattr(self, "_heartbeat", None)
        if hb is None:
            from .auth import AccountStore
            from .heartbeat import SessionHeartbeat

            hb = SessionHeartbeat(store=AccountStore(config_dir=self.state_dir))
            self._heartbeat = hb
        return hb

    def _start_heartbeat(self) -> None:
        try:
            self._ensure_heartbeat().start()
        except Exception:
            pass

    def _restore_watcher_if_enabled(self) -> None:
        """Auto-resume Live Auto-Sync Watcher on server startup when persisted as enabled."""
        try:
            cfg = self.load_config()
            if not cfg.get("watcher_enabled"):
                return
            watcher = self._ensure_watcher()
            interval = max(5.0, float(cfg.get("watcher_poll_interval_seconds") or 3600.0))
            acct = str(cfg.get("watcher_account") or "").strip() or None
            existing = [
                r for r in watcher.list_rules()
                if r.get("enabled", True) and r.get("action") in ("sync", "transcribe")
            ]
            if not existing:
                watcher.add_rule(
                    name="Auto-sync new recordings",
                    action="sync",
                    event_types=["recording_added", "recording_updated"],
                    account=acct,
                    cooldown_seconds=5.0,
                    enabled=True,
                )
            watcher.start(
                poll_interval_seconds=interval,
                account=acct,
                initial_delay_seconds=8.0,
            )
            self._record_activity(
                "watcher",
                "Live Auto-Sync auto-resumed on startup",
                account=acct or "all accounts",
                detail=f"Restored persisted polling interval ({int(interval)}s)",
                status="live",
            )
        except Exception:
            pass

    def _stop_heartbeat(self) -> None:
        hb = getattr(self, "_heartbeat", None)
        if hb is not None:
            try:
                hb.stop()
            except Exception:
                pass

    def heartbeat_status(self) -> dict[str, Any]:
        return self._ensure_heartbeat().status()

    def run_heartbeat_once(
        self, *, account: str | None = None, allow_headless_refresh: bool = True
    ) -> dict[str, Any]:
        res = self._ensure_heartbeat().run_once(
            account=account, allow_headless_refresh=allow_headless_refresh
        )
        accts = res.get("accounts") if isinstance(res.get("accounts"), dict) else {}
        healthy = sum(1 for v in accts.values() if isinstance(v, dict) and v.get("status") == "healthy")
        self._record_activity(
            "heartbeat",
            f"Session Heartbeat: {healthy}/{len(accts)} account(s) healthy",
            account=account or "all accounts",
            detail=f"Status: {res.get('status', 'ok')}",
            status="ok" if healthy == len(accts) else "error",
        )
        return res

    def stop_server(self) -> dict[str, Any]:
        self._stop_heartbeat()
        self._stop_watcher()
        with self._lock:
            srv = self._server
            th = self._thread
            self._server = None
            self._thread = None
            self._bound_host = None
            self._bound_port = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if th is not None and th is not threading.current_thread():
            try:
                th.join(timeout=2.0)
            except Exception:
                pass
        return self.hosting_status()

    def _write_pid_file(self, port: int) -> None:
        try:
            _atomic_write_json(
                hosting_pid_path(self.state_dir),
                {"pid": os.getpid(), "port": port, "service": SERVICE_ID, "started_at": _utc_now_iso()},
            )
        except Exception:
            pass

    def _clear_pid_file(self) -> None:
        try:
            hosting_pid_path(self.state_dir).unlink(missing_ok=True)
        except OSError:
            pass

    def manage(self, action: str = "status", *, require_auth: bool = True, port: int | None = None) -> dict[str, Any]:
        act = str(action or "status").strip().lower()
        if act == "status":
            return self.hosting_status()
        if act == "enable_intranet":
            return self.enable_intranet(require_auth=require_auth)
        if act == "disable_intranet":
            return self.disable_intranet()
        if act == "start":
            return self.start_server(port=port, background=True, sync_sm=True)
        if act == "stop":
            return self.stop_server()
        if act == "rotate_token":
            return self.rotate_token()
        raise ValueError(
            "action must be one of: 'status', 'enable_intranet', 'disable_intranet', 'start', 'stop', 'rotate_token'."
        )


_DEFAULT_MANAGER = HostingManager()


def get_default_manager() -> HostingManager:
    return _DEFAULT_MANAGER


def hosting_status() -> dict[str, Any]:
    return _DEFAULT_MANAGER.hosting_status()


def start_hosting_server(*, port: int | None = None, background: bool = True) -> dict[str, Any]:
    return _DEFAULT_MANAGER.start_server(port=port, background=background)


def stop_hosting_server() -> dict[str, Any]:
    return _DEFAULT_MANAGER.stop_server()


def enable_intranet(*, require_auth: bool = True) -> dict[str, Any]:
    return _DEFAULT_MANAGER.enable_intranet(require_auth=require_auth)


def disable_intranet() -> dict[str, Any]:
    return _DEFAULT_MANAGER.disable_intranet()


def rotate_token() -> dict[str, Any]:
    return _DEFAULT_MANAGER.rotate_token()


def manage_hosting_action(
    action: str = "status",
    *,
    require_auth: bool = True,
    port: int | None = None,
) -> dict[str, Any]:
    return _DEFAULT_MANAGER.manage(action=action, require_auth=require_auth, port=port)


def start_detached_hosting_process(
    *,
    port: int | None = None,
    state_dir: Path | str | None = None,
    wait_seconds: float = 3.0,
) -> dict[str, Any]:
    """Launch the Sanctuary Status & Hosting Dashboard as a detached background process (for CLI `hosting start`)."""
    sdir = get_state_dir(state_dir)
    cfg = load_hosting_config(sdir)
    target_port = int(cfg["port"] if port is None else port)
    if port is not None and port > 0 and cfg["port"] != target_port:
        cfg["port"] = target_port
        save_hosting_config(cfg, sdir)

    # If already healthy on target port, return live status
    live = _probe_loopback_hosting(target_port)
    if live is not None:
        return live

    _launch_py = sys.executable
    _brand_env: dict[str, str] = {}
    try:
        from .process_identity import ensure_branded_launcher as _ebl
        _vd = Path(sys.executable).resolve().parent.parent
        if not (_vd / "pyvenv.cfg").exists():
            _cand = Path.home() / ".cache" / "roshi-recorder-mcp" / "venv"
            if (_cand / "pyvenv.cfg").exists():
                _vd = _cand
        _logo = Path(__file__).resolve().parent.parent / "assets" / "logo.png"
        _bexe, _benv = _ebl(plugin_id="roshi-recorder-mcp", display_name="Roshi's Recorder MCP", venv_dir=_vd, logo_png_path=_logo if _logo.exists() else None)
        if _bexe.exists():
            _launch_py = str(_bexe)
            _brand_env.update(_benv)
    except Exception:
        pass
    cmd = [_launch_py, "-m", "recorder_mcp.cli", "hosting", "serve", "--port", str(target_port)]
    env = os.environ.copy()
    env.update(_brand_env)
    env["ROSHI_RECORDER_STATE_DIR"] = str(sdir)
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pkg_parent}{os.pathsep}{existing_pp}" if existing_pp else pkg_parent
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
    }
    if os.name == "nt":
        creation = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        kwargs["creationflags"] = creation
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **kwargs)
    deadline = time.monotonic() + max(0.5, wait_seconds)
    while time.monotonic() < deadline:
        live = _probe_loopback_hosting(target_port)
        if live is not None:
            live["pid"] = proc.pid
            return live
        if proc.poll() is not None:
            break
        time.sleep(0.1)

    st = HostingManager(state_dir=sdir).hosting_status()
    st["pid"] = proc.pid
    return st


def stop_detached_hosting_process(*, state_dir: Path | str | None = None) -> dict[str, Any]:
    """Stop either an in-process or detached Sanctuary Hosting server cleanly."""
    _DEFAULT_MANAGER.stop_server()
    sdir = get_state_dir(state_dir)
    cfg = load_hosting_config(sdir)
    pid_file = hosting_pid_path(sdir)
    port = cfg["port"]
    recorded_pid: int | None = None
    if pid_file.is_file():
        try:
            pdata = json.loads(pid_file.read_text(encoding="utf-8"))
            recorded_pid = int(pdata.get("pid")) if pdata.get("pid") else None
            if pdata.get("port"):
                port = int(pdata["port"])
        except Exception:
            pass

    stopped_via_http = False
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/v1/hosting",
            data=json.dumps({"action": "stop"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=0.8) as resp:
            stopped_via_http = 200 <= resp.status < 300
    except Exception:
        stopped_via_http = False

    if not stopped_via_http and recorded_pid and recorded_pid != os.getpid():
        try:
            os.kill(recorded_pid, signal.SIGTERM)
        except OSError:
            pass

    try:
        pid_file.unlink(missing_ok=True)
    except OSError:
        pass

    st = HostingManager(state_dir=sdir).hosting_status()
    st["stopped"] = True
    return st


def _probe_loopback_hosting(port: int) -> dict[str, Any] | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/hosting", method="GET")
        with opener.open(req, timeout=0.45) as resp:
            if 200 <= resp.status < 300:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    return None


def serve_mcp_http(
    mcp_server: Any,
    *,
    mode: str | None = None,
    port: int | None = None,
    streamable_http_path: str = "/mcp",
    require_auth: bool = True,
    state_dir: Path | str | None = None,
) -> None:
    """Run the MCP server over Streamable HTTP for local or Intranet (LAN) MCP clients."""
    sdir = get_state_dir(state_dir)
    cfg = load_hosting_config(sdir)
    active_mode = mode if mode in VALID_MODES else cfg["mode"]
    if active_mode != cfg["mode"] or (active_mode == "intranet" and not cfg.get("bearer_token")):
        cfg["mode"] = active_mode
        cfg["require_auth"] = bool(require_auth)
        if active_mode == "intranet" and not cfg.get("bearer_token"):
            cfg["bearer_token"] = generate_bearer_token()
        cfg = save_hosting_config(cfg, sdir)

    bind_host = bind_host_for_mode(active_mode)
    target_port = int(cfg["mcp_http_port"] if port is None else port)
    sync_server_manager(cfg, port_override=target_port, async_call=True)

    print(
        f"[{SERVICE_ID}] Starting Streamable HTTP MCP server "
        f"(mode={active_mode}, port={target_port}, path={streamable_http_path}, canonical={CANONICAL_URL})",
        file=sys.stderr,
    )
    mcp_server.run(
        transport="streamable-http",
        host=bind_host,
        port=target_port,
        streamable_http_path=streamable_http_path,
    )
