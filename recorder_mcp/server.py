"""Roshi's Recorder MCP — Antigravity / MCP 2.x Server for Google Recorder & Local Vault.

Capabilities:
- Direct Google Recorder (`recorder.google.com`) API via `pixelrecorder-pa.clients6.google.com`
  with persistent browser profile auth, multi-account support, and silent headless refresh
- Browse, read, and search cloud recordings + word-timestamped speaker transcripts + audio tags
- Crash-safe, resumable local vault (`~/RoshiRecordings/`) with SQLite FTS5 instant search,
  SHA-256 chain-of-custody hashes, and non-destructive remote deletion preservation
- Play full recordings, listen to any timestamp/turn/phrase section, and extract MP3/WAV/M4A clips
- Import external audio from any device into the unified local vault & hand off to local GPU
  `roshi-transcription-mcp` for Nemotron-3-Diarization & court-reporter transcripts
- Cloud organization (rename, labels/favorites, speaker names, safeguarded sharing & deletion)
- Strict lockable privacy policy (ignore lists + PII/custom redaction)
- Declarative watch & trigger automation engine (`recording_added`, `recording_updated`,
  `recording_removed`, `transcript_matched` -> `sync`, `transcribe`, `antigravity_task`, `command`)
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import __version__
from .audio import (
    extract_clip,
    find_ffmpeg,
    find_ffprobe,
    open_in_player,
    resolve_section_window,
)
from .auth import (
    AccountStore,
    browser_login_and_capture,
    detect_system_browser_channel,
    import_cookies_for_account,
)
from .client import RecorderClient
from .hosting import (
    DEFAULT_PORT as HOSTING_DEFAULT_PORT,
    bind_host_for_mode,
    load_hosting_config,
    manage_hosting_action,
)
from .jspb import AUDIO_TAG_ENUM, format_transcript
from .longform_transcribe import get_longform_checkpoint_status
from .policy import PrivacyPolicy
from .sync import (
    detect_transcription_mcp,
    download_single_recording,
    sync_account,
    sync_all_accounts,
    transcribe_vault_recording,
)
from .vault import RecordingsVault, sanitize_filename
from .watcher import RecorderWatchEngine

policy = PrivacyPolicy()
store = AccountStore()
client = RecorderClient(store=store)
vault = RecordingsVault(policy=policy)
watcher = RecorderWatchEngine(client=client, vault=vault, policy=policy)

mcp = MCPServer(
    name="roshi-recorder-mcp",
    instructions=(
        "Manage, search, listen to, clip, sync, watch, and archive Google Recorder "
        "(recorder.google.com) recordings and local audio vaults across devices. "
        "MANDATORY SPEAKER INFERENCE POLICY: When transcribing, diarizing, or analyzing speakers, always do "
        "your best to infer the title, name, or both of every speaker based on full context (self-introductions, "
        "greeting/direct-address reply pairing across nearby turns, legal/police/medical/counseling/family/service "
        "role cues, recording title/account metadata, and known speaker rosters). Never leave speakers as generic "
        "'Speaker' / 'Speaker 1' when context supports an honest inferred name, title/role, or both; pass any known "
        "names as `roster` to `transcribe_recording` and disclose provenance without fabricating unsupported names. "
        "Note: recorder.google.com has no web upload/create-recording endpoint; use "
        "import_local_recording to bring external audio from any device into the unified local vault. "
        "If `transcribe_recording` (or auto-transcription) returns `status='transcription_mcp_not_installed'`, "
        "follow its `agent_instruction` to install and set up Roshi's Transcription MCP from "
        "https://github.com/RIAEvangelist/roshi-transcription-mcp.git and then retry transcription. "
        "Never leak cookies/tokens, and confirm with the user before running delete_recording or "
        "manage_sharing with dry_run=False."
    ),
)


def _ensure_local_audio_and_transcript(
    recording_id: str, account: str | None = None
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Ensure recording audio is available locally, auto-downloading from cloud if needed."""
    raw = vault.get_recording_raw(recording_id)
    if raw and raw.get("audio_path") and Path(raw["audio_path"]).exists():
        pub = vault.get_recording(recording_id)
        if not pub:
            raise LookupError(f"Recording {recording_id!r} not found.")
        return pub, vault.load_transcript(recording_id)

    res = download_single_recording(
        client,
        vault,
        policy,
        recording_id,
        account=account or (raw["account"] if raw else None),
        include_audio=True,
        include_transcript=True,
        skip_existing=True,
    )
    rec = res["recording"]
    return rec, vault.load_transcript(rec["recording_id"])


def _resolve_vault_account(account: str | None) -> str | None:
    """Resolve an explicit account alias/email/label to its canonical alias for vault filters."""
    if not account:
        return None
    try:
        return store.get_account(account).alias
    except LookupError:
        return account


# ----------------------------------------------------------------------
# 1. Auth, Accounts & Diagnostics (5 tools)
# ----------------------------------------------------------------------


@mcp.tool(
    title="Recorder Doctor",
    description=(
        "Inspect Roshi's Recorder MCP readiness: Python version, Playwright & Chrome/Edge availability, "
        "FFmpeg/ffprobe, connected Google Recorder accounts, local vault stats, privacy lock status, "
        "watcher status, and roshi-transcription-mcp bridge readiness."
    ),
    annotations=ToolAnnotations(
        title="Recorder Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def recorder_doctor() -> dict[str, Any]:
    """Return full local runtime, browser, FFmpeg, accounts, and vault health diagnostics."""
    channel, browser_path = detect_system_browser_channel()
    accounts = [a.safe_dict() for a in store.list_accounts()]
    return {
        "version": __version__,
        "python": sys.version.split()[0],
        "playwright_installed": bool(importlib.util.find_spec("playwright")),
        "system_browser": {"channel": channel, "path": browser_path},
        "ffmpeg": find_ffmpeg(),
        "ffprobe": find_ffprobe(),
        "accounts_count": len(accounts),
        "default_account": store.get_default_alias(),
        "accounts": accounts,
        "vault": vault.stats(),
        "privacy": {
            "locked": policy.locked,
            "redaction_enabled": bool(policy._data["redaction"].get("enabled", False)),
            "policy_path": str(policy.path),
        },
        "watcher": watcher.status(),
        "transcription_bridge": detect_transcription_mcp(),
        "upload_note": (
            "Google Recorder (recorder.google.com) does not expose a web upload/create-recording RPC; "
            "use `import_local_recording` to ingest external audio into the unified local vault."
        ),
    }


@mcp.tool(
    title="List Connected Accounts",
    description=(
        "List all configured Google Recorder account profiles with custom labels and default status "
        "(safe metadata only — never returns cookies)."
    ),
    annotations=ToolAnnotations(
        title="List Connected Accounts",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def list_accounts() -> dict[str, Any]:
    """List connected Google Recorder accounts, labels, active default, and env override."""
    default_alias = store.get_default_alias()
    accounts = [a.safe_dict(is_default=(a.alias == default_alias)) for a in store.list_accounts()]
    env_override = (
        (os.environ.get("ROSHI_ACCOUNT") or "").strip()
        or (os.environ.get("AGY_ACCOUNT") or "").strip()
        or None
    )
    return {
        "default_account": default_alias,
        "env_account": env_override,
        "count": len(accounts),
        "accounts": accounts,
    }


@mcp.tool(
    title="Manage Connected Accounts",
    description=(
        "Manage connected Google Recorder accounts: `action='list'` (safe metadata with labels & default), "
        "`action='set_default'` (switch active default account), `action='add_label'` / `action='remove_label'` "
        "(attach/remove custom labels like 'personal', 'work', or 'field' for lookup via `account`, "
        "`ROSHI_ACCOUNT`, or `AGY_ACCOUNT`), or `action='remove'` (disconnect account credentials while "
        "preserving all local vault audio files)."
    ),
    annotations=ToolAnnotations(
        title="Manage Connected Accounts",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def manage_accounts(
    action: str = "list",
    account: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """List, label, switch default, or disconnect Google Recorder accounts (never deletes vault audio)."""
    act = action.strip().lower()
    if act == "list":
        return list_accounts()
    if act == "set_default":
        if not account:
            raise ValueError("action='set_default' requires `account`.")
        prof = store.set_default_account(account)
        return {
            "status": "default_updated",
            "default_account": prof.alias,
            "account": prof.safe_dict(is_default=True),
        }
    if act == "add_label":
        if not account or not label:
            raise ValueError("action='add_label' requires `account` and `label`.")
        prof = store.add_label(account, label)
        return {
            "status": "label_added",
            "label": label.strip(),
            "account": prof.safe_dict(),
        }
    if act == "remove_label":
        if not account or not label:
            raise ValueError("action='remove_label' requires `account` and `label`.")
        prof = store.remove_label(account, label)
        return {
            "status": "label_removed",
            "label": label.strip(),
            "account": prof.safe_dict(),
        }
    if act == "remove":
        if not account:
            raise ValueError("action='remove' requires `account`.")
        res = store.remove_account(account)
        return {
            "status": "account_removed",
            **res,
        }
    raise ValueError("action must be one of: list, set_default, add_label, remove_label, remove.")


@mcp.tool(
    title="Connect Google Recorder Account",
    description=(
        "Connect a Google Recorder account using your live already-signed-in Chrome/Edge browser profile "
        "(zero password re-typing via user-consented DevToolsActivePort CDP), a clean zero-flag dedicated "
        "local browser profile, OR by importing session cookies directly. Supports multiple accounts via "
        "distinct aliases and `?authuser=` indices."
    ),
    annotations=ToolAnnotations(
        title="Connect Google Recorder Account",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def connect_account(
    alias: str | None = None,
    authuser: int = 0,
    headless: bool = False,
    timeout_seconds: int = 180,
    browser: str | None = None,
    use_live_browser: bool | None = None,
    cookie_header_or_json: str | None = None,
) -> dict[str, Any]:
    """Sign into Google Recorder and save an account profile (never returns raw cookie values)."""
    if cookie_header_or_json:
        return import_cookies_for_account(
            store,
            cookie_header_or_json=cookie_header_or_json,
            alias=alias,
            authuser=authuser,
            verify=True,
        )
    return browser_login_and_capture(
        store,
        alias=alias,
        authuser=authuser,
        headless=headless,
        timeout_seconds=timeout_seconds,
        browser=browser,
        use_live_browser=use_live_browser,
    )


@mcp.tool(
    title="Refresh Account Session",
    description=(
        "Verify a Google Recorder account's saved session via `/clientconfig` and optionally perform a "
        "silent headless browser cookie refresh if expired."
    ),
    annotations=ToolAnnotations(
        title="Refresh Account Session",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def refresh_account_session(
    account: str | None = None,
    force_headless_refresh: bool = False,
) -> dict[str, Any]:
    """Verify or silently refresh session cookies for a connected account."""
    profile = store.get_account(account)
    if not force_headless_refresh:
        try:
            return client.verify_session(profile.alias)
        except Exception:
            pass
    return browser_login_and_capture(
        store,
        alias=profile.alias,
        authuser=profile.authuser,
        headless=True,
        timeout_seconds=40,
    )


# ----------------------------------------------------------------------
# 2. Browse, Read & Search (6 tools)
# ----------------------------------------------------------------------


@mcp.tool(
    title="List Recordings",
    description=(
        "List recordings from live `recorder.google.com` (`source='cloud'`), the local synced/imported vault "
        "(`source='vault'`), or `source='auto'` (cloud if connected, else local vault). Supports favorites/label "
        "filters, date ranges, and pagination."
    ),
    annotations=ToolAnnotations(
        title="List Recordings",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def list_recordings(
    account: str | None = None,
    source: str = "auto",
    favorites_only: bool = False,
    label: str | None = None,
    since: str | None = None,
    until: str | None = None,
    include_deleted_remotely: bool = True,
    limit: int = 50,
    offset: int = 0,
    cursor_epoch: float | None = None,
) -> dict[str, Any]:
    """List recordings from Google Recorder cloud and/or local vault."""
    src = source.strip().lower()
    if src == "auto":
        src = "cloud" if store.list_accounts() else "vault"

    if src == "vault":
        lbl = "favorite" if favorites_only else label
        recs = vault.list_recordings(
            account=_resolve_vault_account(account),
            label=lbl,
            since=since,
            until=until,
            include_deleted_remotely=include_deleted_remotely,
            limit=limit,
            offset=offset,
        )
        return {"source": "vault", "count": len(recs), "recordings": recs}

    label_filter = ""
    if favorites_only:
        label_filter = "label=favorite"
    elif label:
        label_filter = f"label={label.strip()}"

    cloud = client.list_recordings(
        account=account,
        limit=limit,
        label_filter=label_filter,
        cursor_epoch=cursor_epoch,
    )
    filtered: list[dict[str, Any]] = []
    for rec in cloud["recordings"]:
        if policy.is_recording_ignored(
            account=rec.get("account"),
            recording_id=rec.get("recording_id"),
            title=rec.get("title"),
            labels=rec.get("labels", []),
        ):
            continue
        local_row = vault.get_recording_raw(rec["recording_id"])
        rec["synced_locally"] = bool(local_row and local_row.get("audio_path"))
        filtered.append(policy.redact_recording_dict(rec))

    return {
        "source": "cloud",
        "account": cloud["account"],
        "account_email": cloud["account_email"],
        "count": len(filtered),
        "has_more": cloud["has_more"],
        "next_cursor_epoch": cloud["next_cursor_epoch"],
        "recordings": filtered,
    }


@mcp.tool(
    title="Get Recording Details",
    description=(
        "Get complete metadata for a recording (title, created timestamp, duration, location, speakers, "
        "labels, share state, audio URL, local vault path, SHA-256 hash, and linked Nemotron job)."
    ),
    annotations=ToolAnnotations(
        title="Get Recording Details",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def get_recording(
    recording_id: str,
    account: str | None = None,
    source: str = "auto",
) -> dict[str, Any]:
    """Fetch full metadata for a single recording from cloud or local vault."""
    src = source.strip().lower()
    local_pub = vault.get_recording(recording_id)
    if src == "vault" or (src == "auto" and local_pub and local_pub.get("source") == "local_import"):
        if not local_pub:
            raise LookupError(f"Recording {recording_id!r} not found in local vault.")
        return {"source": "vault", "recording": local_pub}

    try:
        info = client.get_recording_info(recording_id, account=account)
        policy.ensure_recording_allowed(
            account=info.get("account"),
            recording_id=info.get("recording_id"),
            title=info.get("title"),
            labels=info.get("labels", []),
        )
        if local_pub:
            info["local_vault"] = {
                "audio_path": local_pub.get("audio_path", ""),
                "audio_sha256": local_pub.get("audio_sha256", ""),
                "transcript_dir": local_pub.get("transcript_dir", ""),
                "local_tags": local_pub.get("local_tags", []),
                "notes": local_pub.get("notes", ""),
                "transcription_job_dir": local_pub.get("transcription_job_dir", ""),
            }
        return {"source": "cloud", "recording": policy.redact_recording_dict(info)}
    except PermissionError:
        raise
    except Exception:
        if local_pub:
            return {"source": "vault_fallback", "recording": local_pub}
        raise


@mcp.tool(
    title="Get Recording Transcript",
    description=(
        "Fetch speaker-labeled, timestamped transcript for a recording in `structured`, `markdown`, `text`, "
        "`srt`, `vtt`, or `words` (word-level millisecond timestamps) format. Enforces privacy policy automatically."
    ),
    annotations=ToolAnnotations(
        title="Get Recording Transcript",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def get_transcript(
    recording_id: str,
    account: str | None = None,
    format: str = "structured",
    include_words: bool = False,
    source: str = "auto",
) -> dict[str, Any]:
    """Retrieve a recording's speaker-diarized transcript from Google Recorder or local vault."""
    src = source.strip().lower()
    local_raw = vault.get_recording_raw(recording_id)
    local_t = vault.load_transcript(recording_id)

    title = local_raw["title"] if local_raw else ""
    acct = account or (local_raw["account"] if local_raw else None)
    labels: list[str] = []
    parsed: dict[str, Any] | None = None
    used_source = "vault"

    if src == "vault" or (src == "auto" and local_t is not None):
        parsed = local_t
        if local_raw:
            pub = vault.get_recording(recording_id)
            if pub:
                title = pub["title"]
                labels = pub["labels"] + pub["local_tags"]
    if parsed is None:
        info = client.get_recording_info(recording_id, account=acct)
        title = info.get("title", "")
        labels = list(info.get("labels", []))
        acct = info.get("account")
        parsed = client.get_transcription(recording_id, account=acct, speakers=info.get("speakers"))
        used_source = "cloud"

    policy.ensure_recording_allowed(
        account=acct,
        recording_id=recording_id,
        title=title,
        labels=labels,
        transcript_text=parsed.get("plain_text", ""),
    )

    # Apply redaction to turns & words
    red_turns = []
    for t in parsed.get("turns", []):
        ct = dict(t)
        ct["speaker"] = policy.redact_text(str(ct.get("speaker", "")))
        ct["text"] = policy.redact_text(str(ct.get("text", "")))
        red_turns.append(ct)

    red_parsed = {
        "languages": parsed.get("languages", ["en-US"]),
        "word_count": parsed.get("word_count", 0),
        "turn_count": len(red_turns),
        "turns": red_turns,
    }
    if include_words or format.strip().lower() == "words":
        red_parsed["words"] = [
            {
                **w,
                "word": policy.redact_text(str(w.get("word", ""))),
                "speaker": policy.redact_text(str(w.get("speaker", ""))),
            }
            for w in parsed.get("words", [])
        ]

    fmt_low = format.strip().lower()
    red_title = policy.redact_text(title)
    if fmt_low in ("text", "markdown", "srt", "vtt"):
        return {
            "recording_id": recording_id,
            "title": red_title,
            "source": used_source,
            "format": fmt_low,
            "turn_count": len(red_turns),
            "content": format_transcript(red_parsed, fmt_low, title=red_title),
        }

    return {
        "recording_id": recording_id,
        "title": red_title,
        "source": used_source,
        "format": fmt_low,
        **red_parsed,
    }


@mcp.tool(
    title="Get Audio Tags & Waveform",
    description=(
        "Retrieve Google Recorder's sound-event timeline (SPEECH, MUSIC, LAUGHTER, APPLAUSE, TELEPHONE, "
        "KNOCK, DOG, etc.) and optionally the recording's waveform amplitude peaks."
    ),
    annotations=ToolAnnotations(
        title="Get Audio Tags & Waveform",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def get_audio_tags(
    recording_id: str,
    account: str | None = None,
    include_waveform: bool = False,
) -> dict[str, Any]:
    """Get detected sound events and optional waveform peaks for a recording."""
    info = client.get_recording_info(recording_id, account=account)
    policy.ensure_recording_allowed(
        account=info.get("account"),
        recording_id=info.get("recording_id"),
        title=info.get("title"),
        labels=info.get("labels", []),
    )
    tags = client.get_audio_tags(recording_id, account=info.get("account"))
    out: dict[str, Any] = {
        "recording_id": recording_id,
        "title": policy.redact_text(info.get("title", "")),
        "available_tag_types": list(AUDIO_TAG_ENUM.values()),
        "event_count": len(tags),
        "events": tags,
    }
    if include_waveform:
        wf = client.get_waveform(recording_id, account=info.get("account"))
        out["waveform_points"] = len(wf)
        out["waveform"] = wf
    return out


@mcp.tool(
    title="Search Recordings & Transcripts",
    description=(
        "Search recordings and transcripts across the local SQLite FTS5 vault (`source='vault'`, supports "
        "regex, speaker filter, date range, and ±N surrounding context turns), live Google Recorder cloud "
        "(`source='cloud'`, supports audio_tags like MUSIC/LAUGHTER/TELEPHONE), or both (`source='both'`)."
    ),
    annotations=ToolAnnotations(
        title="Search Recordings & Transcripts",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def search_recordings(
    query: str,
    account: str | None = None,
    source: str = "both",
    audio_tags: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    label: str | None = None,
    speaker: str | None = None,
    regex: bool = False,
    context_turns: int = 1,
    limit: int = 25,
) -> dict[str, Any]:
    """Search transcripts, titles, notes, labels, and audio tags across vault and/or cloud."""
    src = source.strip().lower()
    vault_hits: list[dict[str, Any]] = []
    cloud_hits: dict[str, Any] | None = None

    if src in ("vault", "both"):
        vault_hits = vault.search_vault(
            query,
            account=_resolve_vault_account(account),
            since=since,
            until=until,
            label=label,
            speaker=speaker,
            regex=regex,
            context_turns=context_turns,
            limit=limit,
        )

    if src in ("cloud", "both") and store.list_accounts() and not regex:
        try:
            raw_cloud = client.search_cloud(
                query,
                account=account,
                audio_tags=audio_tags,
                page_size=min(limit, 50),
            )
            allowed_recs = []
            allowed_ids: set[str] = set()
            for r in raw_cloud["recordings"]:
                if policy.is_recording_ignored(
                    account=r.get("account"),
                    recording_id=r.get("recording_id"),
                    title=r.get("title"),
                    labels=r.get("labels", []),
                ):
                    continue
                allowed_ids.add(r["recording_id"])
                allowed_recs.append(policy.redact_recording_dict(r))
            cloud_hits = {
                "account": raw_cloud["account"],
                "recordings": allowed_recs,
                "hits": [h for h in raw_cloud["hits"] if h["recording_id"] in allowed_ids],
                "next_page_token": raw_cloud["next_page_token"],
            }
        except Exception as exc:
            cloud_hits = {"error": str(exc), "recordings": [], "hits": []}

    return {
        "query": query,
        "source": src,
        "vault_count": len(vault_hits),
        "vault_matches": vault_hits,
        "cloud_matches": cloud_hits,
    }


@mcp.tool(
    title="Search Inside a Single Recording",
    description=(
        "Search inside one specific recording for exact spoken phrases, regex matches, or audio tags, "
        "returning exact `start_ms`/`end_ms` timestamps ready for `listen_to_section` or `extract_audio_clip`."
    ),
    annotations=ToolAnnotations(
        title="Search Inside a Single Recording",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def search_in_recording(
    recording_id: str,
    query: str,
    account: str | None = None,
    audio_tags: list[str] | None = None,
    regex: bool = False,
    context_turns: int = 1,
) -> dict[str, Any]:
    """Find timestamped hits inside a single recording."""
    import re as _re

    t_res = get_transcript(recording_id, account=account, format="structured")
    turns = t_res.get("turns", [])
    rx = _re.compile(query if regex else _re.escape(query), _re.IGNORECASE)
    turn_matches = []
    for idx, t in enumerate(turns):
        if rx.search(t["text"]):
            lo = max(0, idx - max(0, context_turns))
            hi = min(len(turns), idx + max(0, context_turns) + 1)
            turn_matches.append(
                {
                    "turn_index": t["turn_index"],
                    "speaker": t["speaker"],
                    "start_ms": t["start_ms"],
                    "end_ms": t["end_ms"],
                    "start_display": t["start_display"],
                    "end_display": t["end_display"],
                    "text": t["text"],
                    "context": turns[lo:hi],
                }
            )

    cloud_hits: list[dict[str, Any]] = []
    if not regex and store.list_accounts():
        try:
            cloud_hits = client.search_in_recording_cloud(
                recording_id, query, account=account, audio_tags=audio_tags
            )
        except Exception:
            cloud_hits = []

    return {
        "recording_id": recording_id,
        "title": t_res["title"],
        "query": query,
        "turn_match_count": len(turn_matches),
        "turn_matches": turn_matches,
        "cloud_hits": cloud_hits,
    }


# ----------------------------------------------------------------------
# 3. Download, Sync Vault, Local Import & GPU Transcription Bridge (4 tools)
# ----------------------------------------------------------------------


@mcp.tool(
    title="Download Recording to Vault",
    description=(
        "Download a recording's `.m4a` audio, full transcript (JSON, TXT, Markdown, SRT), audio tags, "
        "and SHA-256 chain-of-custody manifest atomically into the local vault (`~/RoshiRecordings/`)."
    ),
    annotations=ToolAnnotations(
        title="Download Recording to Vault",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def download_recording(
    recording_id: str,
    account: str | None = None,
    include_audio: bool = True,
    include_transcript: bool = True,
    include_audio_tags: bool = True,
    include_waveform: bool = False,
    skip_existing: bool = True,
) -> dict[str, Any]:
    """Atomically download a Google Recorder recording and its transcript into the local vault."""
    return download_single_recording(
        client,
        vault,
        policy,
        recording_id,
        account=account,
        include_audio=include_audio,
        include_transcript=include_transcript,
        include_audio_tags=include_audio_tags,
        include_waveform=include_waveform,
        skip_existing=skip_existing,
    )


@mcp.tool(
    title="Sync Google Recorder Vault",
    description=(
        "Crash-safe, resumable incremental sync across one or all connected Google Recorder accounts. "
        "Downloads new `.m4a` files + transcripts + SHA-256 hashes, preserves local copies (flagging "
        "`deleted_remotely_at`) if cloud recordings vanish, and optionally hands off new audio to "
        "local GPU `roshi-transcription-mcp`."
    ),
    annotations=ToolAnnotations(
        title="Sync Google Recorder Vault",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def sync_recordings(
    account: str | None = None,
    all_accounts: bool = False,
    include_audio: bool = True,
    include_transcripts: bool = True,
    include_audio_tags: bool = True,
    skip_existing: bool = True,
    detect_remote_deletions: bool = True,
    limit: int | None = None,
    label_filter: str = "",
    auto_transcribe: bool = False,
    transcribe_profile: str = "dual",
    transcribe_precision: str = "auto",
    transcribe_include_whisper: bool = False,
    transcribe_device: str = "auto",
    transcribe_language: str | None = None,
    transcribe_roster: list[str] | None = None,
    transcribe_label_style: str = "court_standard",
    resource_profile: str = "balanced",
) -> dict[str, Any]:
    """Incrementally sync one or all Google Recorder accounts into `~/RoshiRecordings/`."""
    kwargs = dict(
        include_audio=include_audio,
        include_transcripts=include_transcripts,
        include_audio_tags=include_audio_tags,
        skip_existing=skip_existing,
        detect_remote_deletions=detect_remote_deletions,
        limit=limit,
        label_filter=label_filter,
        auto_transcribe=auto_transcribe,
        transcribe_profile=transcribe_profile,
        transcribe_precision=transcribe_precision,
        transcribe_include_whisper=transcribe_include_whisper,
        transcribe_device=transcribe_device,
        transcribe_language=transcribe_language,
        transcribe_roster=transcribe_roster,
        transcribe_label_style=transcribe_label_style,
        resource_profile=resource_profile,
    )
    if all_accounts:
        return sync_all_accounts(client, vault, policy, **kwargs)
    return sync_account(client, vault, policy, account=account, **kwargs)


@mcp.tool(
    title="Import Local Audio into Vault",
    description=(
        "Import an external audio file (`.m4a`, `.mp3`, `.wav`, `.flac`, `.ogg`, etc.) from any device "
        "(phone, Zoom, FTR courtroom audio, Signal voice note, desktop mic) into the unified local vault "
        "with SHA-256 hashing, `ffprobe` timestamps, and FTS5 search. Note: `recorder.google.com` does not "
        "expose a web upload API — local vault import gives external audio the exact same AI tools."
    ),
    annotations=ToolAnnotations(
        title="Import Local Audio into Vault",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def import_local_recording(
    audio_path: str,
    title: str | None = None,
    account: str = "local",
    tags: list[str] | None = None,
    notes: str = "",
    transcript_text: str | None = None,
    copy_file: bool = True,
) -> dict[str, Any]:
    """Import an external audio file into the local vault (`~/RoshiRecordings/local/`)."""
    saved = vault.import_local_audio(
        audio_path,
        title=title,
        account=account,
        tags=tags,
        notes=notes,
        transcript_text=transcript_text,
        copy_file=copy_file,
    )
    return {
        "status": "imported_to_local_vault",
        "cloud_upload_supported": False,
        "note": (
            "Imported into your unified local vault with SHA-256 integrity hashing and FTS5 indexing. "
            "Google Recorder (`recorder.google.com`) does not support uploading external files to the cloud."
        ),
        "recording": policy.redact_recording_dict(saved),
    }


@mcp.tool(
    title="Transcribe Recording with Roshi GPU Pipeline",
    description=(
        "Hand off any vaulted or Google Recorder recording to local GPU `roshi-transcription-mcp` "
        "(NVIDIA Nemotron-3-Diarization + Whisper large-v3 / Parakeet TDT v3 / Nemotron-3.5) with full "
        "quality control (`profile`: 'fast'|'dual'|'court', `precision`: 'auto'|'f32'|'bf16'|'f16'|'q8_0', "
        "`include_whisper`, `device`, `language`, `roster`, `label_style`). For long recordings (30m to 18+ hours, "
        "or when `stream_chunks=True`), automatically streams bounded WAV chunks (`chunk_seconds=900`), persists each chunk "
        "immediately into SQLite + `safe_vault_stream.jsonl` + FTS5 with a SHA-256 chain of custody, enforces "
        "`resource_profile` (`gentle`|`balanced`|`max`) CPU/RAM caps, and resumes safely across interruptions (`resume=True`)."
    ),
    annotations=ToolAnnotations(
        title="Transcribe Recording with Roshi GPU Pipeline",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def transcribe_recording(
    recording_id: str,
    account: str | None = None,
    profile: str = "dual",
    precision: str = "auto",
    include_whisper: bool = False,
    device: str = "auto",
    language: str | None = None,
    roster: list[str] | None = None,
    roster_file: str | None = None,
    label_style: str = "court_standard",
    update_vault_transcript: bool = True,
    chunk_seconds: float = 900.0,
    overlap_seconds: float = 0.0,
    stream_chunks: bool | None = None,
    resume: bool = True,
    resource_profile: str = "balanced",
) -> dict[str, Any]:
    """Auto-download if needed and transcribe locally with `roshi-transcription-mcp` (long-form checkpointed)."""
    rec, _ = _ensure_local_audio_and_transcript(recording_id, account=account)
    return transcribe_vault_recording(
        vault,
        rec["recording_id"],
        profile=profile,
        precision=precision,
        include_whisper=include_whisper,
        device=device,
        language=language,
        roster=roster,
        roster_file=roster_file,
        label_style=label_style,
        update_vault_transcript=update_vault_transcript,
        chunk_seconds=chunk_seconds,
        overlap_seconds=overlap_seconds,
        stream_chunks=stream_chunks,
        resume=resume,
        resource_profile=resource_profile,
    )


@mcp.tool(
    title="Inspect & Verify Long-Form Transcription Checkpoint",
    description=(
        "Inspect live progress, covered hours, and resumability for a long-form (up to 18+ hour) safe-vault "
        "streaming transcription job, and verify the incremental SHA-256 chain of custody across SQLite chunks "
        "and `safe_vault_stream.jsonl`."
    ),
    annotations=ToolAnnotations(
        title="Inspect & Verify Long-Form Transcription Checkpoint",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def get_transcription_checkpoint(
    recording_id: str,
    verify_chain: bool = True,
) -> dict[str, Any]:
    """Return long-form safe-vault checkpoint progress and SHA-256 chain verification."""
    return get_longform_checkpoint_status(vault, recording_id, verify_chain=verify_chain)


# ----------------------------------------------------------------------
# 4. Playback & Section Listening (3 tools)
# ----------------------------------------------------------------------


@mcp.tool(
    title="Play Recording",
    description=(
        "Open a recording in the system's default audio player (auto-downloading `.m4a` to the local vault "
        "if not already downloaded). Set `open_player=False` to only ensure & return the local playable path."
    ),
    annotations=ToolAnnotations(
        title="Play Recording",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def play_recording(
    recording_id: str,
    account: str | None = None,
    open_player: bool = True,
) -> dict[str, Any]:
    """Ensure audio is locally available and open it in the system player."""
    rec, _ = _ensure_local_audio_and_transcript(recording_id, account=account)
    audio_path = rec.get("audio_path", "")
    if not audio_path:
        raise FileNotFoundError(f"No audio path available for {recording_id!r}.")
    player_res = open_in_player(audio_path) if open_player else {"opened": False, "path": audio_path}
    return {
        "recording_id": rec["recording_id"],
        "title": rec["title"],
        "duration_display": rec["duration_display"],
        "audio_path": audio_path,
        "player": player_res,
    }


@mcp.tool(
    title="Listen to Section",
    description=(
        "Jump to a specific section of a recording by timestamp (`start_time`/`end_time`, e.g. '01:10'–'01:35'), "
        "speaker turn index (`start_turn_index`/`end_turn_index`), or spoken phrase (`query`), cut a clean "
        "playable clip, optionally open it in your audio player, and return the matching transcript excerpt."
    ),
    annotations=ToolAnnotations(
        title="Listen to Section",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def listen_to_section(
    recording_id: str,
    account: str | None = None,
    start_time: str | float | None = None,
    end_time: str | float | None = None,
    start_turn_index: int | None = None,
    end_turn_index: int | None = None,
    query: str | None = None,
    pad_seconds: float = 2.0,
    output_format: str = "mp3",
    normalize: bool = False,
    open_player: bool = True,
) -> dict[str, Any]:
    """Cut and optionally play any timestamp, turn range, or spoken phrase from a recording."""
    rec, transcript = _ensure_local_audio_and_transcript(recording_id, account=account)
    turns = transcript.get("turns", []) if isinstance(transcript, dict) else []
    window = resolve_section_window(
        turns=turns,
        start_time=start_time,
        end_time=end_time,
        start_turn_index=start_turn_index,
        end_turn_index=end_turn_index,
        query=query,
        pad_seconds=pad_seconds,
    )
    fmt = output_format.strip().lower().lstrip(".")
    safe_title = sanitize_filename(rec["title"], max_len=40)
    clip_name = (
        f"{safe_title}_{int(window['start_seconds'])}s_{int(window['end_seconds'])}s.{fmt}"
    )
    clip_path = vault.clips_dir / rec["recording_id"][:12] / clip_name
    clip_info = extract_clip(
        rec["audio_path"],
        clip_path,
        start_seconds=window["start_seconds"],
        end_seconds=window["end_seconds"],
        output_format=fmt,
        normalize=normalize,
    )
    player_res = open_in_player(clip_info["clip_path"]) if open_player else {"opened": False}
    red_turns = [
        {
            "turn_index": t["turn_index"],
            "speaker": policy.redact_text(t["speaker"]),
            "start_display": t["start_display"],
            "end_display": t["end_display"],
            "text": policy.redact_text(t["text"]),
        }
        for t in window["matched_turns"]
    ]
    return {
        "recording_id": rec["recording_id"],
        "title": rec["title"],
        "clip": clip_info,
        "player": player_res,
        "transcript_excerpt": red_turns,
    }


@mcp.tool(
    title="Extract Audio Clip",
    description=(
        "Extract a timestamped `.mp3`, `.wav`, or `.m4a` evidence/review clip from any recording "
        "(without automatically opening the audio player). Supports optional `dynaudnorm` loudness boost."
    ),
    annotations=ToolAnnotations(
        title="Extract Audio Clip",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def extract_audio_clip(
    recording_id: str,
    start_time: str | float,
    end_time: str | float | None = None,
    duration_seconds: float | None = None,
    account: str | None = None,
    output_path: str | None = None,
    output_format: str = "mp3",
    normalize: bool = False,
) -> dict[str, Any]:
    """Extract a precise audio clip from a recording and return its file path & metadata."""
    from .jspb import parse_timecode_to_seconds

    rec, _ = _ensure_local_audio_and_transcript(recording_id, account=account)
    s_sec = parse_timecode_to_seconds(start_time)
    e_sec = parse_timecode_to_seconds(end_time) if end_time is not None else None
    fmt = output_format.strip().lower().lstrip(".")
    if output_path:
        dest = Path(output_path)
    else:
        safe_title = sanitize_filename(rec["title"], max_len=40)
        end_tag = int(e_sec) if e_sec is not None else int(s_sec + (duration_seconds or 15.0))
        dest = vault.clips_dir / rec["recording_id"][:12] / f"{safe_title}_{int(s_sec)}s_{end_tag}s.{fmt}"
    clip = extract_clip(
        rec["audio_path"],
        dest,
        start_seconds=s_sec,
        end_seconds=e_sec,
        duration_seconds=duration_seconds,
        output_format=fmt,
        normalize=normalize,
    )
    return {"recording_id": rec["recording_id"], "title": rec["title"], "clip": clip}


# ----------------------------------------------------------------------
# 5. Cloud Organization, Speaker Renaming, Sharing & Deletion (5 tools)
# ----------------------------------------------------------------------


@mcp.tool(
    title="Rename Recording",
    description="Rename a recording on `recorder.google.com` (`UpdateRecordingTitle`) and update the local vault.",
    annotations=ToolAnnotations(
        title="Rename Recording",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def rename_recording(
    recording_id: str,
    new_title: str,
    account: str | None = None,
    cloud_update: bool = True,
) -> dict[str, Any]:
    """Update a recording's title in Google Recorder cloud and/or local vault."""
    cleaned = new_title.strip()
    if not cleaned:
        raise ValueError("new_title cannot be empty.")
    raw_local = vault.get_recording_raw(recording_id)
    policy.ensure_recording_allowed(
        account=account or (raw_local["account"] if raw_local else None),
        recording_id=recording_id,
        title=raw_local["title"] if raw_local else None,
        is_mutation=True,
    )
    cloud_updated = False
    if cloud_update and (not raw_local or raw_local.get("source") != "local_import"):
        client.update_recording_title(recording_id, cleaned, account=account)
        cloud_updated = True
    local_updated = False
    if raw_local:
        vault.update_local_metadata(recording_id, title=cleaned)
        local_updated = True
    return {
        "recording_id": recording_id,
        "new_title": policy.redact_text(cleaned),
        "cloud_updated": cloud_updated,
        "local_updated": local_updated,
    }


@mcp.tool(
    title="Manage Labels, Favorites & Local Notes",
    description=(
        "List Google Recorder labels (`action='list'`), add/remove cloud labels such as `'favorite'` "
        "(`action='update_cloud'`), or attach local vault tags & investigation notes (`action='update_local'`)."
    ),
    annotations=ToolAnnotations(
        title="Manage Labels, Favorites & Local Notes",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def manage_labels(
    action: str = "list",
    recording_id: str | None = None,
    account: str | None = None,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """List or update cloud labels/favorites and local vault tags/notes."""
    act = action.strip().lower()
    if act == "list":
        return {"labels": client.list_labels(account=account)}
    if not recording_id:
        raise ValueError(f"action={act!r} requires `recording_id`.")
    raw_local = vault.get_recording_raw(recording_id)
    policy.ensure_recording_allowed(
        account=account or (raw_local["account"] if raw_local else None),
        recording_id=recording_id,
        title=raw_local["title"] if raw_local else None,
        is_mutation=True,
    )
    if act == "update_cloud":
        client.update_recording_labels(
            recording_id, add_labels=add_labels, remove_labels=remove_labels, account=account
        )
        return {
            "status": "updated_cloud_labels",
            "recording_id": recording_id,
            "added": add_labels or [],
            "removed": remove_labels or [],
        }
    if act == "update_local":
        updated = vault.update_local_metadata(
            recording_id, add_tags=add_labels, remove_tags=remove_labels, notes=notes
        )
        return {"status": "updated_local_metadata", "recording": policy.redact_recording_dict(updated)}
    raise ValueError("action must be 'list', 'update_cloud', or 'update_local'.")


@mcp.tool(
    title="Rename Speaker in Google Recorder",
    description="Rename a speaker label (by integer speaker_id) on `recorder.google.com` via `EditingService/RenameSpeaker`.",
    annotations=ToolAnnotations(
        title="Rename Speaker in Google Recorder",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def rename_speaker(
    recording_id: str,
    speaker_id: int,
    new_name: str,
    account: str | None = None,
) -> dict[str, Any]:
    """Rename a diarized speaker label inside Google Recorder."""
    policy.ensure_recording_allowed(account=account, recording_id=recording_id, is_mutation=True)
    client.rename_speaker(recording_id, speaker_id, new_name.strip(), account=account)
    return {
        "status": "speaker_renamed",
        "recording_id": recording_id,
        "speaker_id": int(speaker_id),
        "new_name": policy.redact_text(new_name.strip()),
    }


@mcp.tool(
    title="Manage Recording Sharing (Safeguarded)",
    description=(
        "Inspect share state/list (`action='get'`) or change share visibility (`action='set_state'`, "
        "state='private'|'public'). Mutations default to `dry_run=True` — always confirm with the user "
        "before making a recording public (`dry_run=False`)."
    ),
    annotations=ToolAnnotations(
        title="Manage Recording Sharing (Safeguarded)",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def manage_sharing(
    recording_id: str,
    action: str = "get",
    state: str | None = None,
    account: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Inspect or change a Google Recorder recording's sharing state (dry_run=True by default)."""
    info = client.get_recording_info(recording_id, account=account)
    policy.ensure_recording_allowed(
        account=info.get("account"),
        recording_id=info.get("recording_id"),
        title=info.get("title"),
        labels=info.get("labels", []),
        is_mutation=(action != "get"),
    )
    act = action.strip().lower()
    if act == "get":
        raw_share = client.get_share_list(recording_id, account=info.get("account"))
        return {
            "recording_id": info["recording_id"],
            "title": policy.redact_text(info["title"]),
            "share_state": info["share_state"],
            "share_url": info["url"],
            "share_list_raw": raw_share,
        }
    if act == "set_state":
        if not state:
            raise ValueError("action='set_state' requires `state='private'` or `state='public'`.")
        if dry_run:
            return {
                "dry_run": True,
                "would_change": {
                    "recording_id": info["recording_id"],
                    "title": policy.redact_text(info["title"]),
                    "current_state": info["share_state"],
                    "requested_state": state,
                },
                "instruction": "Re-run with `dry_run=False` after confirming with the user.",
            }
        client.change_share_state(recording_id, state, account=info.get("account"))
        return {
            "dry_run": False,
            "status": "share_state_updated",
            "recording_id": info["recording_id"],
            "new_state": state,
            "share_url": info["url"],
        }
    raise ValueError("action must be 'get' or 'set_state'.")


@mcp.tool(
    title="Delete Recording from Cloud (Safeguarded)",
    description=(
        "Delete recording(s) from `recorder.google.com` (`DeleteRecordingList`). Defaults to `dry_run=True` "
        "and `backup_before_delete=True` so local audio + transcript + SHA-256 hash are preserved in the vault "
        "before any cloud deletion executes."
    ),
    annotations=ToolAnnotations(
        title="Delete Recording from Cloud (Safeguarded)",
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def delete_recording(
    recording_ids: list[str],
    account: str | None = None,
    backup_before_delete: bool = True,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Delete recordings from Google Recorder cloud with dry-run & local backup safeguards."""
    if not recording_ids:
        raise ValueError("Provide at least one recording_id.")
    targets = []
    for rid in recording_ids:
        info = client.get_recording_info(rid, account=account)
        policy.ensure_recording_allowed(
            account=info.get("account"),
            recording_id=info.get("recording_id"),
            title=info.get("title"),
            labels=info.get("labels", []),
            is_mutation=True,
        )
        targets.append(
            {
                "recording_id": info["recording_id"],
                "title": policy.redact_text(info["title"]),
                "created_at": info["created_at"],
                "duration_display": info["duration_display"],
            }
        )
    if dry_run:
        return {
            "dry_run": True,
            "backup_before_delete": backup_before_delete,
            "would_delete": targets,
            "instruction": "Confirm these exact recordings with the user, then re-run with `dry_run=False`.",
        }

    backed_up = []
    if backup_before_delete:
        for t in targets:
            res = download_single_recording(
                client, vault, policy, t["recording_id"], account=account, skip_existing=True
            )
            backed_up.append(res["recording"]["audio_path"])

    client.delete_recordings([t["recording_id"] for t in targets], account=account)
    for t in targets:
        vault.mark_deleted_remotely(t["recording_id"])

    return {
        "dry_run": False,
        "deleted_from_cloud": [t["recording_id"] for t in targets],
        "local_backups_preserved": backed_up,
    }


# ----------------------------------------------------------------------
# 6. Privacy Policy & Watch / Trigger Automations (5 tools)
# ----------------------------------------------------------------------


@mcp.tool(
    title="Get Privacy Policy",
    description="Inspect active ignore lists, text/metadata redaction rules, available PII presets, and lock status.",
    annotations=ToolAnnotations(
        title="Get Privacy Policy",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def get_privacy_policy() -> dict[str, Any]:
    """Return the active local privacy policy configuration."""
    return policy.to_dict()


@mcp.tool(
    title="Manage Privacy Ignore List",
    description=(
        "Add or remove entries from the strict ignore list (`accounts`, `recording_ids`, `titles`, "
        "`labels`, `keywords`, `regexes`) enforced across all reads, searches, syncs, clips, and watch rules. "
        "Respects CLI-only `policy lock`."
    ),
    annotations=ToolAnnotations(
        title="Manage Privacy Ignore List",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def manage_ignore_list(
    action: str,
    category: str | None = None,
    value: str | None = None,
    block_mutations: bool | None = None,
) -> dict[str, Any]:
    """Add/remove ignore list entries (`action='add'|'remove'|'set_block_mutations'`)."""
    act = action.strip().lower()
    if act == "add":
        if not category or not value:
            raise ValueError("action='add' requires `category` and `value`.")
        return policy.add_ignore(category, value)
    if act == "remove":
        if not category or not value:
            raise ValueError("action='remove' requires `category` and `value`.")
        return policy.remove_ignore(category, value)
    if act == "set_block_mutations":
        if block_mutations is None:
            raise ValueError("action='set_block_mutations' requires `block_mutations=True|False`.")
        return policy.set_block_mutations(block_mutations)
    raise ValueError("action must be 'add', 'remove', or 'set_block_mutations'.")


@mcp.tool(
    title="Manage Redaction Rules",
    description=(
        "Configure automatic text & metadata redaction: enable/disable PII presets (`ssn`, `credit_card`, "
        "`email`, `phone`, `secrets`, `bank_account`, `ipv4`), add/remove custom literal terms or regexes, "
        "or test redaction on sample text (`action='test'`)."
    ),
    annotations=ToolAnnotations(
        title="Manage Redaction Rules",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def manage_redaction_rules(
    action: str,
    preset: str | None = None,
    term: str | None = None,
    pattern: str | None = None,
    label: str = "REDACTED",
    enabled: bool | None = None,
    sample_text: str | None = None,
) -> dict[str, Any]:
    """Manage text/metadata redaction rules or preview redaction output."""
    act = action.strip().lower()
    if act == "set_enabled":
        if enabled is None:
            raise ValueError("action='set_enabled' requires `enabled=True|False`.")
        return policy.set_redaction_enabled(enabled)
    if act == "enable_preset":
        if not preset:
            raise ValueError("action='enable_preset' requires `preset`.")
        return policy.enable_preset(preset)
    if act == "disable_preset":
        if not preset:
            raise ValueError("action='disable_preset' requires `preset`.")
        return policy.disable_preset(preset)
    if act == "add_term":
        if not term:
            raise ValueError("action='add_term' requires `term`.")
        return policy.add_custom_term(term, label=label)
    if act == "remove_term":
        if not term:
            raise ValueError("action='remove_term' requires `term`.")
        return policy.remove_custom_term(term)
    if act == "add_regex":
        if not pattern:
            raise ValueError("action='add_regex' requires `pattern`.")
        return policy.add_custom_regex(pattern, label=label)
    if act == "remove_regex":
        if not pattern:
            raise ValueError("action='remove_regex' requires `pattern`.")
        return policy.remove_custom_regex(pattern)
    if act == "test":
        sample = sample_text or ""
        return {"original": sample, "redacted": policy.redact_text(sample)}
    raise ValueError(
        "action must be one of: set_enabled, enable_preset, disable_preset, "
        "add_term, remove_term, add_regex, remove_regex, test."
    )


@mcp.tool(
    title="Manage Watch & Trigger Rules",
    description=(
        "Create, list, toggle, delete, or run a cheap metadata delta probe (`action='delta_probe'`) for "
        "declarative automation rules that watch Google Recorder for `recording_added`, `recording_updated`, "
        "`recording_removed`, or `transcript_matched` events and trigger `sync`, `transcribe` (local GPU Nemotron), "
        "`antigravity_task`, or `command` actions. Supports optional Emissary `cadence` registration and "
        "`auto_star` / refcounted auto-unstar of an Antigravity `conversation_id`."
    ),
    annotations=ToolAnnotations(
        title="Manage Watch & Trigger Rules",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def manage_watch_rules(
    action: str = "list",
    rule_id: str | None = None,
    name: str | None = None,
    rule_action: str | None = None,
    event_types: list[str] | None = None,
    account: str | None = None,
    title_contains: str | None = None,
    transcript_contains: str | None = None,
    regex: str | None = None,
    label: str | None = None,
    min_duration_seconds: float | None = None,
    max_duration_seconds: float | None = None,
    cooldown_seconds: float = 10.0,
    command: str | None = None,
    task_prompt: str | None = None,
    task_title: str | None = None,
    task_model: str = "flash",
    transcribe_profile: str = "dual",
    transcribe_precision: str = "auto",
    transcribe_include_whisper: bool = False,
    transcribe_device: str = "auto",
    transcribe_language: str | None = None,
    transcribe_label_style: str = "court_standard",
    enabled: bool = True,
    cadence: bool | dict[str, Any] = False,
    auto_star: bool = False,
    conversation_id: str | None = None,
    seed_if_empty: bool = False,
    update_snapshots: bool = True,
) -> dict[str, Any]:
    """List, add, toggle, delete watch rules, or run a cheap `delta_probe`."""
    act = action.strip().lower()
    if act == "list":
        rules = watcher.list_rules()
        return {"count": len(rules), "rules": rules}
    if act == "delta_probe":
        return watcher.delta_probe(
            account=account,
            seed_if_empty=seed_if_empty,
            update_snapshots=update_snapshots,
        )
    if act == "add":
        if not rule_action:
            raise ValueError("action='add' requires `rule_action` ('sync'|'transcribe'|'antigravity_task'|'command').")
        rule = watcher.add_rule(
            name=name or f"watch-{rule_action}",
            action=rule_action,
            event_types=event_types,
            account=account,
            title_contains=title_contains,
            transcript_contains=transcript_contains,
            regex=regex,
            label=label,
            min_duration_seconds=min_duration_seconds,
            max_duration_seconds=max_duration_seconds,
            cooldown_seconds=cooldown_seconds,
            command=command,
            task_prompt=task_prompt,
            task_title=task_title,
            task_model=task_model,
            transcribe_profile=transcribe_profile,
            transcribe_precision=transcribe_precision,
            transcribe_include_whisper=transcribe_include_whisper,
            transcribe_device=transcribe_device,
            transcribe_language=transcribe_language,
            transcribe_label_style=transcribe_label_style,
            enabled=enabled,
            cadence=cadence,
            auto_star=auto_star,
            conversation_id=conversation_id,
        )
        return {"status": "added", "rule": rule}
    if act == "toggle":
        if not rule_id:
            raise ValueError("action='toggle' requires `rule_id`.")
        return {"status": "toggled", "rule": watcher.toggle_rule(rule_id, enabled)}
    if act == "delete":
        if not rule_id:
            raise ValueError("action='delete' requires `rule_id`.")
        return watcher.delete_rule(rule_id)
    raise ValueError("action must be 'list', 'add', 'toggle', 'delete', or 'delta_probe'.")


@mcp.tool(
    title="Manage Recorder Watcher & Poll Changes",
    description=(
        "Run a cheap metadata-signature delta probe (`action='delta_probe'`, Emissary-compatible JSON), "
        "check for newly added, updated, or removed recordings (`action='check_changes'`), run one full "
        "watch-rule pass (`action='run_once'`, ideal for `/schedule` or cron, supports `dry_run=True`), "
        "or control the live background watcher daemon (`start`, `stop`, `status`, `reset_state`)."
    ),
    annotations=ToolAnnotations(
        title="Manage Recorder Watcher & Poll Changes",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def manage_recorder_watcher(
    action: str = "status",
    account: str | None = None,
    poll_interval_seconds: float = 30.0,
    dry_run: bool = False,
    seed_if_empty: bool = False,
) -> dict[str, Any]:
    """Run one-shot delta probe / change detection / rule evaluation or control the background watcher."""
    act = action.strip().lower()
    if act == "status":
        return watcher.status()
    if act == "delta_probe":
        return watcher.delta_probe(
            account=account,
            seed_if_empty=seed_if_empty,
            update_snapshots=not dry_run,
        )
    if act == "check_changes":
        return watcher.check_changes(account=account, seed_if_empty=seed_if_empty, update_state=not dry_run)
    if act == "run_once":
        return watcher.run_once(account=account, dry_run=dry_run, seed_if_empty=seed_if_empty)
    if act == "start":
        return watcher.start(poll_interval_seconds=poll_interval_seconds, account=account)
    if act == "stop":
        return watcher.stop()
    if act == "reset_state":
        return watcher.reset_state()
    raise ValueError(
        "action must be 'status', 'delta_probe', 'check_changes', 'run_once', 'start', 'stop', or 'reset_state'."
    )



@mcp.tool(
    title="Manage Local-Only / Intranet Hosting & Sanctuary Dashboard",
    description=(
        "Inspect or control Roshi's Recorder MCP hosting exposure (`local_only` default vs opt-in "
        "`intranet` LAN access), start/stop the built-in Sanctuary Status & Hosting Dashboard "
        "(`https://roshi.recorder.local/`), or rotate the Intranet Bearer token. Never returns raw tokens."
    ),
    annotations=ToolAnnotations(
        title="Manage Local-Only / Intranet Hosting & Sanctuary Dashboard",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def manage_hosting(
    action: str = "status",
    require_auth: bool = True,
) -> dict[str, Any]:
    """Manage Local-Only / Intranet hosting & Sanctuary Status Dashboard.

    Args:
        action: One of 'status', 'enable_intranet', 'disable_intranet', 'start', 'stop', 'rotate_token'.
        require_auth: Require Bearer token authentication on non-loopback requests when enabling Intranet (default True).
    """
    return manage_hosting_action(action=action, require_auth=require_auth)


@mcp.tool(
    title="Open Roshi's Recorder Local Desktop App Dashboard",
    description=(
        "Start the built-in Sanctuary Status & Hosting Dashboard (`https://roshi.recorder.local/`) "
        "if needed and open it on the user's desktop as a standalone chromeless native app window. "
        "Prefers launching the installed local PWA or Roshi Desktop App shortcut if already installed."
    ),
    annotations=ToolAnnotations(
        title="Open Roshi's Recorder Local Desktop App Dashboard",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def open_dashboard(port: int | None = None) -> dict[str, Any]:
    """Open Roshi's Recorder Sanctuary Dashboard as a native chromeless desktop app window.

    Args:
        port: Optional internal port override (defaults to configured port 8786).
    """
    from .desktop_app import open_dashboard_window

    return open_dashboard_window(port=port)


# Roshi / TWiN ecosystem auto-registration (non-blocking; no-op if roshi-server-manager-mcp not installed)
def _register_roshi_ecosystem() -> None:
    try:
        from .roshi_ecosystem import register_async

        hcfg = load_hosting_config()
        mode = hcfg.get("mode", "local_only")
        port = int(hcfg.get("port", HOSTING_DEFAULT_PORT))
        register_async(
            server_id='roshi-recorder-mcp',
            name="Roshi's Recorder MCP",
            blurb='Google Recorder & local SHA-256 audio vault with transcript search, clips, and watch automations.',
            local_hostname='roshi.recorder.local',
            port=port,
            bind_host=bind_host_for_mode(mode),
            expected_exposure=mode,
            category='media',
            avatar_preset='media-wave',
            health_url='https://roshi.recorder.local/api/v1/health',
        )
    except Exception:
        pass

def main() -> None:
    try:
        from .process_identity import apply_current_process_identity
        apply_current_process_identity("roshi-recorder-mcp", "Roshi's Recorder MCP")
    except Exception:
        pass
    _register_roshi_ecosystem()
    mcp.run()


if __name__ == "__main__":
    main()
