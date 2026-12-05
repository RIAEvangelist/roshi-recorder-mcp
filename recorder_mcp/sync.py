"""Crash-safe incremental sync engine and Roshi's Transcription MCP bridge."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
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
    info = metadata_hint or client.get_recording_info(recording_id, account=profile.alias)
    if "audio_url" not in info:
        info = client.get_recording_info(recording_id, account=profile.alias)

    rid = str(info.get("recording_id") or recording_id)
    title = str(info.get("title") or "Untitled")
    labels = list(info.get("labels") or [])

    policy.ensure_recording_allowed(
        account=profile.alias,
        recording_id=rid,
        title=title,
        labels=labels,
    )

    transcript: dict[str, Any] | None = None
    if include_transcript:
        try:
            transcript = client.get_transcription(
                rid, account=profile.alias, speakers=info.get("speakers")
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
            audio_tags = client.get_audio_tags(rid, account=profile.alias)
        except Exception:
            audio_tags = None

    waveform: list[float] | None = None
    if include_waveform:
        try:
            waveform = client.get_waveform(rid, account=profile.alias)
        except Exception:
            waveform = None

    existing = vault.get_recording_raw(rid)
    if existing and existing.get("transcript_dir") and Path(existing["transcript_dir"]).exists():
        folder = Path(existing["transcript_dir"])
    else:
        folder = vault.recording_folder(profile.alias, rid, title, str(info.get("created_at", "")))

    # Clean up any leftover .part files from an interrupted run
    for stale in folder.glob("*.part"):
        stale.unlink(missing_ok=True)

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
                rid,
                dest,
                account=profile.alias,
                audio_url=info.get("audio_url"),
                preserve_mtime_epoch=float(info.get("created_epoch") or 0.0),
            )
            audio_path = dest
            downloaded_audio = True

    saved = vault.upsert_recording(
        info,
        account=profile.alias,
        source="google_recorder",
        audio_path=audio_path,
        transcript=transcript,
        audio_tags=audio_tags,
        waveform=waveform,
    )
    return {
        "status": "downloaded" if downloaded_audio else "synced_metadata",
        "downloaded_audio": downloaded_audio,
        "recording": policy.redact_recording_dict(saved),
    }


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
) -> dict[str, Any]:
    """Incrementally sync a Google Recorder account into the local vault.

    Never deletes local audio if a recording disappears from Google Recorder —
    instead marks `deleted_remotely_at` and reports it in `removed_remotely`.
    """
    profile = client.store.get_account(account)
    if policy.is_account_ignored(profile.alias) or policy.is_account_ignored(profile.email):
        raise PermissionError(f"Account {profile.alias!r} is blocked by local privacy ignore policy.")

    cloud = client.list_recordings(
        account=profile.alias,
        limit=limit or 500,
        label_filter=label_filter,
        fetch_all=(limit is None),
    )
    cloud_recs = cloud["recordings"]
    cloud_ids = {r["recording_id"] for r in cloud_recs if r.get("recording_id")}

    downloaded_count = 0
    updated_count = 0
    skipped_ignored = 0
    errors: list[dict[str, Any]] = []
    synced_ids: list[str] = []
    transcribed_ids: list[str] = []

    for rec in cloud_recs:
        rid = rec.get("recording_id", "")
        if not rid:
            continue
        if policy.is_recording_ignored(
            account=profile.alias,
            recording_id=rid,
            title=rec.get("title", ""),
            labels=rec.get("labels", []),
        ):
            skipped_ignored += 1
            continue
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
                if auto_transcribe and res["recording"].get("audio_path"):
                    try:
                        tres = transcribe_vault_recording(
                            vault, rid, profile=transcribe_profile
                        )
                        if tres.get("status") == "transcription_mcp_not_installed":
                            errors.append({"recording_id": rid, "stage": "transcribe", **tres})
                        else:
                            transcribed_ids.append(rid)
                    except Exception as exc:
                        errors.append({"recording_id": rid, "stage": "transcribe", "error": str(exc)})
            else:
                updated_count += 1
        except PermissionError:
            skipped_ignored += 1
        except Exception as exc:
            errors.append({"recording_id": rid, "title": rec.get("title", ""), "error": str(exc)})

    removed_remotely: list[dict[str, Any]] = []
    if detect_remote_deletions and not label_filter and limit is None:
        existing_local = vault.list_recordings(
            account=profile.alias,
            source="google_recorder",
            include_deleted_remotely=False,
            limit=10_000,
        )
        for item in existing_local:
            if item["recording_id"] not in cloud_ids:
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
    results = []
    for acct in accounts:
        if policy.is_account_ignored(acct.alias) or policy.is_account_ignored(acct.email):
            continue
        results.append(sync_account(client, vault, policy, account=acct.alias, **kwargs))
    return {"accounts_synced": len(results), "results": results}


def transcribe_vault_recording(
    vault: RecordingsVault,
    recording_id: str,
    *,
    profile: str = "dual",
    roster: list[str] | None = None,
    label_style: str = "court_standard",
) -> dict[str, Any]:
    """Hand off a vaulted audio file to local GPU `roshi-transcription-mcp`."""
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
        "--label-style",
        label_style,
    ]
    for member in roster or []:
        cmd.extend(["--roster", member])

    env = dict(os.environ)
    if bridge.get("pythonpath"):
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = bridge["pythonpath"] + (os.pathsep + existing_pp if existing_pp else "")

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=1800, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"roshi-transcription-mcp failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}"
        )

    parsed_out: dict[str, Any] = {}
    try:
        parsed_out = json.loads(proc.stdout.strip())
    except Exception:
        parsed_out = {"raw_output": proc.stdout.strip()[-1000:]}

    job_dir = str(parsed_out.get("job_dir") or parsed_out.get("output_dir") or "")
    if job_dir:
        vault.upsert_recording(
            {"recording_id": raw["recording_id"]},
            account=raw["account"],
            source=raw["source"],
            transcription_job_dir=job_dir,
        )

    return {
        "status": "transcribed",
        "recording_id": raw["recording_id"],
        "profile": profile,
        "job_dir": job_dir,
        "result": parsed_out,
    }
