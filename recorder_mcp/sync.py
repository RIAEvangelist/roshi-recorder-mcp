"""Crash-safe incremental sync engine and Roshi's Transcription MCP bridge."""

from __future__ import annotations

import datetime as dt
import gc
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .auth import AccountStore
from .client import RecorderClient
from .policy import PrivacyPolicy
from .vault import RecordingsVault, sanitize_filename


TRANSCRIPTION_MCP_REPO_URL = "https://github.com/RIAEvangelist/roshi-transcription-mcp.git"
TRANSCRIPTION_MCP_HOMEPAGE = "https://github.com/RIAEvangelist/roshi-transcription-mcp"


def transcription_mcp_install_guidance() -> dict[str, Any]:
    """Structured guidance telling an AI agent how to install & set up Roshi's Transcription MCP."""
    return {
        "required_mcp": "roshi-transcription-mcp",
        "repository_url": TRANSCRIPTION_MCP_REPO_URL,
        "homepage": TRANSCRIPTION_MCP_HOMEPAGE,
        "agent_instruction": (
            "Roshi's Transcription MCP (`roshi-transcription-mcp`) is not installed on this machine. "
            f"Install and set it up from the git repository `{TRANSCRIPTION_MCP_REPO_URL}` "
            "(clone the repo and run `.\\setup.ps1 -InstallPlugin` on Windows or "
            "`./setup.sh --install-plugin` on macOS/Linux, or run "
            "`agy plugin install RIAEvangelist/roshi-transcription-mcp`), "
            "then retry `transcribe_recording`."
        ),
        "install_commands": {
            "windows_git_setup": (
                f"git clone {TRANSCRIPTION_MCP_REPO_URL} && "
                "cd roshi-transcription-mcp && .\\setup.ps1 -InstallPlugin"
            ),
            "posix_git_setup": (
                f"git clone {TRANSCRIPTION_MCP_REPO_URL} && "
                "cd roshi-transcription-mcp && ./setup.sh --install-plugin"
            ),
            "antigravity_plugin": "agy plugin install RIAEvangelist/roshi-transcription-mcp",
            "pip_git": f"pip install git+{TRANSCRIPTION_MCP_REPO_URL}",
        },
    }


def detect_transcription_mcp() -> dict[str, Any]:
    """Detect whether Roshi's Transcription MCP is installed locally for GPU handoff."""
    cli = shutil.which("roshi-transcription-cli")
    plugin_dir = Path.home() / ".gemini" / "config" / "plugins" / "roshi-transcription-mcp"
    venv_dir = Path.home() / ".cache" / "roshi-transcription-mcp" / "venv"
    venv_py = venv_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    if cli:
        return {"installed": True, "mode": "cli", "command": [cli], "plugin_dir": str(plugin_dir)}
    if plugin_dir.exists() and venv_py.exists():
        return {
            "installed": True,
            "mode": "plugin_venv",
            "command": [str(venv_py), "-m", "diarization_mcp.cli"],
            "pythonpath": str(plugin_dir),
            "plugin_dir": str(plugin_dir),
        }
    return {
        "installed": False,
        "mode": "none",
        "plugin_dir": str(plugin_dir),
        **transcription_mcp_install_guidance(),
    }


def download_single_recording(
    client: RecorderClient,
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    account: str | None = None,
    include_audio: bool = True,
    include_transcript: bool = True,
    include_audio_tags: bool = True,
    include_waveform: bool = False,
    skip_existing: bool = True,
    metadata_hint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Download one recording's audio, transcript, and metadata atomically into the vault."""
    profile = client.store.get_account(account)
    playback_id = str((metadata_hint or {}).get("share_id") or recording_id)
    info = dict(metadata_hint) if metadata_hint else None
    if info is None or not info.get("audio_url"):
        try:
            fetched = client.get_recording_info(playback_id, account=profile.alias)
        except Exception:
            if playback_id != recording_id:
                fetched = client.get_recording_info(recording_id, account=profile.alias)
            else:
                raise
        if info:
            # Merge richer GetRecordingInfo payload while preserving list metadata
            merged = dict(info)
            for k, v in fetched.items():
                if v not in (None, "", [], {}):
                    merged[k] = v
            info = merged
        else:
            info = fetched

    rid = str(info.get("recording_id") or recording_id)
    share_id = str(info.get("share_id") or playback_id or rid)
    rpc_id = share_id or rid
    title = str(info.get("title") or "Untitled")
    labels = list(info.get("labels") or [])

    policy.ensure_recording_allowed(
        account=profile.alias,
        recording_id=rid,
        title=title,
        labels=labels,
    )

    existing = vault.get_recording_raw(rid)
    if existing is None and share_id and share_id != rid:
        existing = vault.get_recording_raw(share_id)

    transcript: dict[str, Any] | None = None
    if include_transcript:
        try:
            transcript = client.get_transcription(
                rpc_id, account=profile.alias, speakers=info.get("speakers")
            )
            policy.ensure_recording_allowed(
                account=profile.alias,
                recording_id=rid,
                title=title,
                labels=labels,
                transcript_text=transcript.get("plain_text", ""),
            )
        except PermissionError:
            raise
        except Exception:
            transcript = None

    audio_tags: list[dict[str, Any]] | None = None
    if include_audio_tags:
        try:
            audio_tags = client.get_audio_tags(rpc_id, account=profile.alias)
        except Exception:
            audio_tags = None

    waveform: list[float] | None = None
    if include_waveform:
        try:
            waveform = client.get_waveform(rpc_id, account=profile.alias)
        except Exception:
            waveform = None

    if existing and existing.get("transcript_dir") and Path(existing["transcript_dir"]).exists():
        folder = Path(existing["transcript_dir"])
    else:
        folder = vault.recording_folder(profile.alias, rid, title, str(info.get("created_at", "")))

    # Clean up any leftover .part files from an interrupted run
    for stale in folder.glob("*.part"):
        stale.unlink(missing_ok=True)

    # Preserve existing high-accuracy roshi-transcription-mcp transcript if already present
    transcript_to_save = transcript
    if existing and existing.get("transcription_job_dir") and transcript is not None:
        try:
            (folder / "google_transcript.json").write_text(
                json.dumps(transcript, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
        transcript_to_save = None

    audio_path: Path | None = None
    downloaded_audio = False
    if include_audio:
        existing_audio = Path(existing["audio_path"]) if (existing and existing.get("audio_path")) else None
        if skip_existing and existing_audio and existing_audio.exists() and existing_audio.stat().st_size > 0:
            audio_path = existing_audio
        else:
            safe_stem = sanitize_filename(
                policy.redact_text(title) if policy._data["redaction"].get("redact_filenames") else title,
                max_len=70,
            )
            dest = folder / f"{safe_stem}.m4a"
            client.download_audio_file(
                rpc_id,
                dest,
                account=profile.alias,
                audio_url=info.get("audio_url"),
                preserve_mtime_epoch=float(info.get("created_epoch") or 0.0),
            )
            audio_path = dest
            downloaded_audio = True

    # Keep existing primary key if already stored under share_id so we update in-place without duplicating rows
    upsert_info = dict(info)
    if existing and existing.get("recording_id"):
        upsert_info["recording_id"] = existing["recording_id"]
    upsert_account = str(existing["account"]) if (existing and existing.get("account")) else profile.alias

    saved = vault.upsert_recording(
        upsert_info,
        account=upsert_account,
        source="google_recorder",
        audio_path=audio_path,
        transcript=transcript_to_save,
        audio_tags=audio_tags,
        waveform=waveform,
    )
    # On first sync, infer contextual speaker names/titles AND auto-generate gist/tags/relevant title once
    if saved.get("transcript_dir") and (downloaded_audio or not (Path(saved["transcript_dir"]) / "analysis.json").is_file()):
        try:
            from .transcript_editor import reanalyze_speakers_in_transcript

            reanalyze_speakers_in_transcript(
                vault,
                policy,
                saved["recording_id"],
                re_render_job=False,
                use_local_llm=False,
            )
        except Exception:
            pass
        try:
            from .intelligence import analyze_recording

            an = analyze_recording(
                vault,
                policy,
                saved["recording_id"],
                apply_smart_title_if_generic=True,
                prefer_local_llm=False,
            )
            if an.get("title_just_applied"):
                refreshed = vault.get_recording(saved["recording_id"])
                if refreshed:
                    saved = refreshed
        except Exception:
            pass
    return {
        "status": "downloaded" if downloaded_audio else "synced_metadata",
        "downloaded_audio": downloaded_audio,
        "recording": policy.redact_recording_dict(saved),
    }


VALID_RESOURCE_PROFILES = ("gentle", "balanced", "max")


def _check_ram_headroom_and_pace(resource_profile: str) -> dict[str, Any]:
    """Enforce RAM headroom guardrails & gentle pacing per Roshi bulk-work policy."""
    prof = (resource_profile or "balanced").strip().lower()
    if prof not in VALID_RESOURCE_PROFILES:
        prof = "balanced"
    gc.collect()
    avail_gb: float | None = None
    pct_used: float | None = None
    try:
        if sys.platform == "win32":
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                avail_gb = round(stat.ullAvailPhys / (1024**3), 2)
                pct_used = float(stat.dwMemoryLoad)
    except Exception:
        pass

    # Backpressure briefly if available RAM drops below 4 GB or usage > 80%
    paused = False
    if (avail_gb is not None and avail_gb < 4.0) or (pct_used is not None and pct_used >= 80.0):
        paused = True
        gc.collect()
        time.sleep(1.5 if prof == "gentle" else 0.5)
    elif prof == "gentle":
        time.sleep(0.15)
    return {"resource_profile": prof, "avail_ram_gb": avail_gb, "ram_pct_used": pct_used, "backpressure_paused": paused}


def sync_account(
    client: RecorderClient,
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    *,
    account: str | None = None,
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
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Incrementally sync a Google Recorder account into the local vault.

    Never deletes local audio if a recording disappears from Google Recorder —
    instead marks `deleted_remotely_at` and reports it in `removed_remotely`.
    """
    profile = client.store.get_account(account)
    if policy.is_account_ignored(profile.alias) or policy.is_account_ignored(profile.email):
        raise PermissionError(f"Account {profile.alias!r} is blocked by local privacy ignore policy.")
    from .auth import expected_email_for_profile, is_account_email_mismatch

    if is_account_email_mismatch(profile, profile.email):
        expected_em = expected_email_for_profile(profile)
        raise PermissionError(
            f"Account email mismatch for {profile.alias!r}: stored session is {profile.email!r}, "
            f"expected {expected_em!r}. Reconnect this account in its own browser session before syncing."
        )

    def _emit(payload: dict[str, Any]) -> None:
        if progress_callback is not None:
            try:
                progress_callback(payload)
            except Exception:
                pass

    _emit(
        {
            "stage": "listing",
            "account": profile.alias,
            "account_email": profile.email,
            "current": 0,
            "total": 0,
            "current_title": "",
            "current_action": "listing",
            "downloaded_count": 0,
            "updated_count": 0,
            "skipped_count": 0,
            "error_count": 0,
            "log_line": f"Listing cloud recordings for {profile.email or profile.alias}…",
        }
    )

    cloud = client.list_recordings(
        account=profile.alias,
        limit=limit or 500,
        label_filter=label_filter,
        fetch_all=(limit is None),
    )
    cloud_recs = cloud["recordings"]
    cloud_ids = {r["recording_id"] for r in cloud_recs if r.get("recording_id")}
    cloud_share_ids = {r["share_id"] for r in cloud_recs if r.get("share_id")}
    all_cloud_keys = cloud_ids | cloud_share_ids
    total_recs = len(cloud_recs)

    downloaded_count = 0
    updated_count = 0
    skipped_ignored = 0
    errors: list[dict[str, Any]] = []
    synced_ids: list[str] = []
    transcribed_ids: list[str] = []

    _emit(
        {
            "stage": "syncing",
            "account": profile.alias,
            "account_email": profile.email,
            "current": 0,
            "total": total_recs,
            "current_title": "",
            "current_action": "starting",
            "downloaded_count": 0,
            "updated_count": 0,
            "skipped_count": 0,
            "error_count": 0,
            "log_line": f"Found {total_recs} cloud recording(s) on {profile.email or profile.alias}.",
        }
    )

    for idx, rec in enumerate(cloud_recs, start=1):
        rid = rec.get("recording_id", "")
        rec_title = str(rec.get("title") or rid or "Untitled")
        if not rid:
            continue
        _check_ram_headroom_and_pace(resource_profile)
        if policy.is_recording_ignored(
            account=profile.alias,
            recording_id=rid,
            title=rec_title,
            labels=rec.get("labels", []),
        ):
            skipped_ignored += 1
            _emit(
                {
                    "stage": "syncing",
                    "account": profile.alias,
                    "account_email": profile.email,
                    "current": idx,
                    "total": total_recs,
                    "current_title": rec_title,
                    "current_action": "ignored",
                    "downloaded_count": downloaded_count,
                    "updated_count": updated_count,
                    "skipped_count": skipped_ignored,
                    "error_count": len(errors),
                }
            )
            continue
        _emit(
            {
                "stage": "syncing",
                "account": profile.alias,
                "account_email": profile.email,
                "current": idx,
                "total": total_recs,
                "current_title": rec_title,
                "current_action": "downloading",
                "downloaded_count": downloaded_count,
                "updated_count": updated_count,
                "skipped_count": skipped_ignored,
                "error_count": len(errors),
            }
        )
        try:
            res = download_single_recording(
                client,
                vault,
                policy,
                rid,
                account=profile.alias,
                include_audio=include_audio,
                include_transcript=include_transcripts,
                include_audio_tags=include_audio_tags,
                skip_existing=skip_existing,
                metadata_hint=rec,
            )
            synced_ids.append(rid)
            if res["downloaded_audio"]:
                downloaded_count += 1
                _emit(
                    {
                        "stage": "syncing",
                        "account": profile.alias,
                        "account_email": profile.email,
                        "current": idx,
                        "total": total_recs,
                        "current_title": rec_title,
                        "current_action": "downloaded",
                        "downloaded_count": downloaded_count,
                        "updated_count": updated_count,
                        "skipped_count": skipped_ignored,
                        "error_count": len(errors),
                        "log_line": f"↓ Downloaded: {rec_title}",
                    }
                )
                if auto_transcribe and res["recording"].get("audio_path"):
                    try:
                        tres = transcribe_vault_recording(
                            vault,
                            rid,
                            profile=transcribe_profile,
                            precision=transcribe_precision,
                            include_whisper=transcribe_include_whisper,
                            device=transcribe_device,
                            language=transcribe_language,
                            roster=transcribe_roster,
                            label_style=transcribe_label_style,
                        )
                        if tres.get("status") == "transcription_mcp_not_installed":
                            errors.append({"recording_id": rid, "stage": "transcribe", **tres})
                        else:
                            transcribed_ids.append(rid)
                    except Exception as exc:
                        errors.append({"recording_id": rid, "stage": "transcribe", "error": str(exc)})
            else:
                updated_count += 1
                _emit(
                    {
                        "stage": "syncing",
                        "account": profile.alias,
                        "account_email": profile.email,
                        "current": idx,
                        "total": total_recs,
                        "current_title": rec_title,
                        "current_action": "in_vault",
                        "downloaded_count": downloaded_count,
                        "updated_count": updated_count,
                        "skipped_count": skipped_ignored,
                        "error_count": len(errors),
                        "log_line": f"✓ Verified in vault: {rec_title}",
                    }
                )
        except PermissionError:
            skipped_ignored += 1
        except Exception as exc:
            err_msg = str(exc)
            errors.append({"recording_id": rid, "title": rec_title, "error": err_msg})
            _emit(
                {
                    "stage": "syncing",
                    "account": profile.alias,
                    "account_email": profile.email,
                    "current": idx,
                    "total": total_recs,
                    "current_title": rec_title,
                    "current_action": "error",
                    "downloaded_count": downloaded_count,
                    "updated_count": updated_count,
                    "skipped_count": skipped_ignored,
                    "error_count": len(errors),
                    "last_error": err_msg,
                    "log_line": f"⚠ Error on {rec_title}: {err_msg[:120]}",
                }
            )

    removed_remotely: list[dict[str, Any]] = []
    if detect_remote_deletions and not label_filter and limit is None:
        existing_local = vault.list_recordings(
            account=profile.alias,
            source="google_recorder",
            include_deleted_remotely=False,
            limit=10_000,
        )
        for item in existing_local:
            if item["recording_id"] not in all_cloud_keys and item.get("share_id") not in all_cloud_keys:
                flagged = vault.mark_deleted_remotely(item["recording_id"])
                if flagged:
                    removed_remotely.append(
                        {
                            "recording_id": flagged["recording_id"],
                            "title": policy.redact_text(flagged["title"]),
                            "deleted_remotely_at": flagged["deleted_remotely_at"],
                            "local_audio_preserved": bool(flagged.get("audio_path") and Path(flagged["audio_path"]).exists()),
                        }
                    )

    profile.last_sync_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    client.store.upsert_account(profile)

    return {
        "account": profile.alias,
        "account_email": profile.email,
        "cloud_total": len(cloud_recs),
        "downloaded_audio_count": downloaded_count,
        "updated_metadata_count": updated_count,
        "skipped_ignored": skipped_ignored,
        "removed_remotely_count": len(removed_remotely),
        "removed_remotely": removed_remotely,
        "auto_transcribed_count": len(transcribed_ids),
        "error_count": len(errors),
        "errors": errors,
        "synced_at": profile.last_sync_at,
        "resource_profile": (resource_profile or "balanced").strip().lower(),
        "vault_dir": str(vault.vault_dir),
    }


def sync_all_accounts(
    client: RecorderClient,
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    **kwargs: Any,
) -> dict[str, Any]:
    accounts = client.store.list_accounts()
    if not accounts:
        raise LookupError("No Google Recorder accounts connected. Run `connect_account(...)` first.")
    eligible = [
        acct
        for acct in accounts
        if not (policy.is_account_ignored(acct.alias) or policy.is_account_ignored(acct.email))
    ]
    base_cb = kwargs.pop("progress_callback", None)
    from .auth import expected_email_for_profile, is_account_email_mismatch

    results = []
    total_accts = len(eligible)
    for acct_idx, acct in enumerate(eligible, start=1):
        if is_account_email_mismatch(acct, acct.email):
            expected_em = expected_email_for_profile(acct)
            results.append(
                {
                    "account": acct.alias,
                    "account_email": expected_em or acct.email,
                    "status": "account_mismatch",
                    "error_count": 1,
                    "errors": [
                        {
                            "stage": "auth_guard",
                            "error": (
                                f"Account email mismatch: stored cookies belong to {acct.email!r}, "
                                f"expected {expected_em!r}. Reconnect this account before syncing."
                            ),
                        }
                    ],
                }
            )
            continue
        def _wrapped_cb(ev: dict[str, Any], _i: int = acct_idx) -> None:
            if base_cb is not None:
                enriched = dict(ev)
                enriched["account_index"] = _i
                enriched["accounts_total"] = total_accts
                base_cb(enriched)

        results.append(
            sync_account(
                client,
                vault,
                policy,
                account=acct.alias,
                progress_callback=_wrapped_cb if base_cb is not None else None,
                **kwargs,
            )
        )
    return {"accounts_synced": len(results), "results": results}


def _load_roshi_transcription_job_as_vault_transcript(
    job_dir: Path,
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Convert a completed `roshi-transcription-mcp` job (`turns.json` + `speaker_map.json`)
    into the Recorder vault's normalized transcript dict so FTS5 search & clipping use it."""
    from .jspb import format_timestamp_ms

    turns_path = job_dir / "turns.json"
    if not turns_path.exists():
        return None, {}

    raw_turns = json.loads(turns_path.read_text(encoding="utf-8"))
    if not isinstance(raw_turns, list) or not raw_turns:
        return None, {}

    speaker_map_raw: dict[str, Any] = {}
    smap_path = job_dir / "speaker_map.json"
    if smap_path.exists():
        try:
            loaded = json.loads(smap_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                speaker_map_raw = loaded
        except Exception:
            pass

    cluster_to_label: dict[str, str] = {}
    cluster_to_id: dict[str, int] = {}
    speakers_out: dict[str, str] = {}
    for cid, info in speaker_map_raw.items():
        if not isinstance(info, dict):
            continue
        label = str(info.get("name") or info.get("court_label") or cid)
        cluster_to_label[cid] = label

    turns_out: list[dict[str, Any]] = []
    word_total = 0
    for idx, t in enumerate(raw_turns):
        if not isinstance(t, dict):
            continue
        text = str(t.get("text") or "").strip()
        if not text:
            continue
        cid = str(t.get("cluster_id") or "D1")
        if cid not in cluster_to_id:
            cluster_to_id[cid] = len(cluster_to_id) + 1
        sid = cluster_to_id[cid]
        spk = str(t.get("speaker_override") or cluster_to_label.get(cid) or cid)
        speakers_out[str(sid)] = spk
        start_ms = int(round(float(t.get("start", 0.0)) * 1000))
        end_ms = int(round(float(t.get("end", 0.0)) * 1000))
        wc = int(t.get("word_count") or len(text.split()))
        word_total += wc
        turns_out.append(
            {
                "turn_index": idx,
                "turn_id": str(t.get("turn_id") or f"T{idx + 1:04d}"),
                "speaker_id": sid,
                "cluster_id": cid,
                "speaker": spk,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "start_display": format_timestamp_ms(start_ms),
                "end_display": format_timestamp_ms(end_ms),
                "text": text,
                "uncertain": bool(t.get("uncertain", False)),
            }
        )

    if not turns_out:
        return None, speakers_out

    full_text = "\n\n".join(f"[{t['speaker']}] {t['text']}" for t in turns_out)
    plain_text = " ".join(t["text"] for t in turns_out)
    return (
        {
            "source_engine": "roshi-transcription-mcp",
            "job_dir": str(job_dir),
            "languages": ["en-US"],
            "word_count": word_total,
            "turn_count": len(turns_out),
            "turns": turns_out,
            "words": [],
            "text": full_text,
            "plain_text": plain_text,
        },
        speakers_out,
    )


def transcribe_vault_recording(
    vault: RecordingsVault,
    recording_id: str,
    *,
    profile: str = "dual",
    precision: str = "auto",
    include_whisper: bool = False,
    device: str = "auto",
    language: str | None = None,
    roster: list[str] | None = None,
    roster_file: str | None = None,
    label_style: str = "court_standard",
    update_vault_transcript: bool = True,
) -> dict[str, Any]:
    """Hand off a vaulted audio file to local GPU `roshi-transcription-mcp` with full quality control."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    audio_path = raw.get("audio_path", "")
    if not audio_path or not Path(audio_path).exists():
        raise FileNotFoundError(
            f"Local audio file not downloaded yet for {recording_id!r}. Call `download_recording` first."
        )

    bridge = detect_transcription_mcp()
    if not bridge["installed"]:
        guidance = transcription_mcp_install_guidance()
        return {
            "status": "transcription_mcp_not_installed",
            "message": guidance["agent_instruction"],
            **guidance,
            "recording_id": raw["recording_id"],
            "audio_path": audio_path,
        }

    cmd = list(bridge["command"]) + [
        "transcribe",
        audio_path,
        "--profile",
        profile,
        "--precision",
        precision,
        "--device",
        device,
        "--label-style",
        label_style,
    ]
    if include_whisper:
        cmd.append("--whisper")
    if language:
        cmd.extend(["--language", language])
    if roster_file:
        cmd.extend(["--roster-file", roster_file])
    for member in roster or []:
        cmd.extend(["--roster", member])

    env = dict(os.environ)
    if bridge.get("pythonpath"):
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = bridge["pythonpath"] + (os.pathsep + existing_pp if existing_pp else "")

    from .content_tags import clear_transcribing_marker, write_transcribing_marker

    t_dir_marker = raw.get("transcript_dir") or ""
    write_transcribing_marker(
        t_dir_marker,
        recording_id=str(raw["recording_id"]),
        title=str(raw.get("title") or ""),
        profile=profile,
        stage=f"GPU diarization & ASR ({profile})",
    )
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=3600, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"roshi-transcription-mcp failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}"
            )

        parsed_out: dict[str, Any] = {}
        try:
            parsed_out = json.loads(proc.stdout.strip())
        except Exception:
            parsed_out = {"raw_output": proc.stdout.strip()[-1000:]}

        job_dir_str = str(parsed_out.get("job_dir") or parsed_out.get("output_dir") or "")
        vault_transcript_updated = False
        if job_dir_str:
            job_path = Path(job_dir_str)
            backfill_transcript = None
            backfill_speakers: dict[str, str] = {}
            if update_vault_transcript and job_path.exists():
                t_dir = Path(raw["transcript_dir"]) if raw.get("transcript_dir") else None
                if t_dir and (t_dir / "transcript.json").exists() and not (t_dir / "google_transcript.json").exists():
                    shutil.copy2(t_dir / "transcript.json", t_dir / "google_transcript.json")
                backfill_transcript, backfill_speakers = _load_roshi_transcription_job_as_vault_transcript(job_path)
                vault_transcript_updated = backfill_transcript is not None

            meta_patch: dict[str, Any] = {"recording_id": raw["recording_id"]}
            if backfill_speakers:
                meta_patch["speakers"] = backfill_speakers
            vault.upsert_recording(
                meta_patch,
                account=raw["account"],
                source=raw["source"],
                transcript=backfill_transcript,
                transcription_job_dir=job_dir_str,
            )
    finally:
        clear_transcribing_marker(t_dir_marker)

    return {
        "status": "transcribed",
        "recording_id": raw["recording_id"],
        "quality": {
            "profile": profile,
            "precision": precision,
            "include_whisper": include_whisper,
            "device": device,
            "language": language,
            "label_style": label_style,
        },
        "job_dir": job_dir_str,
        "vault_fts_updated": vault_transcript_updated,
        "result": parsed_out,
    }
