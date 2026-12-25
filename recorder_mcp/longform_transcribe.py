"""Long-form real-time safe-vault streaming transcription & SHA-256 chain-of-custody.

Designed for 18+ hour Google Recorder and imported local recordings:
- Splits audio into bounded fixed-duration WAV chunks via FFmpeg without loading the full recording into RAM
- Enforces `resource_profile` CPU thread caps (`OMP_NUM_THREADS`, FFmpeg `-threads`) and RAM backpressure pauses
- Persists each completed chunk immediately to SQLite WAL (`longform_transcription_jobs` /
  `longform_transcription_chunks`), append-only fsynced JSONL (`safe_vault_stream.jsonl`), live `transcript.*`
  exports, and FTS5 search
- Links every chunk via a tamper-evident SHA-256 hash chain seeded from `(recording_id, source_audio_sha256)`
- Resumes cleanly from the last verified checkpoint after interruption or fails closed if corruption is detected
"""

from __future__ import annotations

from collections.abc import Callable
import datetime as dt
import gc
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .audio import compute_sha256, extract_wav_chunk, probe_audio
from .content_tags import write_transcribing_marker
from .jspb import format_duration, format_timestamp_ms
from .vault import RecordingsVault

UNOFFICIAL_TRANSCRIPT_DISCLOSURE = "UNOFFICIAL AUTOMATED TRANSCRIPT — NOT A CERTIFIED COURT REPORTER RECORD"
STREAM_JSONL_FILENAME = "safe_vault_stream.jsonl"
VALID_RESOURCE_PROFILES = ("gentle", "balanced", "max")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_resource_profile(resource_profile: str | None) -> str:
    prof = (resource_profile or "balanced").strip().lower()
    return prof if prof in VALID_RESOURCE_PROFILES else "balanced"


def worker_threads_for_profile(resource_profile: str) -> int:
    prof = normalize_resource_profile(resource_profile)
    return {"gentle": 1, "balanced": 2, "max": 4}[prof]


def build_bounded_worker_env(
    resource_profile: str = "balanced",
    *,
    pythonpath: str = "",
) -> tuple[dict[str, str], int]:
    """Build subprocess environment with deterministic thread-pool caps and passive wait policy."""
    threads = worker_threads_for_profile(resource_profile)
    env = dict(os.environ)
    t_str = str(threads)
    for var in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "TORCH_NUM_THREADS",
        "RAYON_NUM_THREADS",
    ):
        env[var] = t_str
    env["OMP_WAIT_POLICY"] = "PASSIVE"
    if pythonpath:
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = pythonpath + (os.pathsep + existing_pp if existing_pp else "")
    return env, threads


def check_ram_headroom_and_pace(resource_profile: str) -> dict[str, Any]:
    """Enforce RAM headroom guardrails & gentle pacing per Roshi bulk-work policy."""
    prof = normalize_resource_profile(resource_profile)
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

    paused = False
    if (avail_gb is not None and avail_gb < 4.0) or (pct_used is not None and pct_used >= 80.0):
        paused = True
        gc.collect()
        time.sleep(1.5 if prof == "gentle" else 0.5)
    elif prof == "gentle":
        time.sleep(0.15)
    return {
        "resource_profile": prof,
        "avail_ram_gb": avail_gb,
        "ram_pct_used": pct_used,
        "backpressure_paused": paused,
    }


def compute_genesis_sha256(recording_id: str, source_audio_sha256: str) -> str:
    payload = f"roshi-safe-vault-v1|{recording_id}|{source_audio_sha256}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_chunk_turns_sha256(turns: list[dict[str, Any]]) -> str:
    canonical_rows = [
        {
            "start_ms": int(t.get("start_ms") or 0),
            "end_ms": int(t.get("end_ms") or 0),
            "cluster_id": str(t.get("cluster_id") or ""),
            "speaker": str(t.get("speaker") or ""),
            "text": str(t.get("text") or ""),
        }
        for t in turns
    ]
    raw = json.dumps(canonical_rows, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_chain_link_sha256(
    prev_chain_sha256: str,
    chunk_index: int,
    start_ms: int,
    end_ms: int,
    audio_chunk_sha256: str,
    turns_sha256: str,
) -> str:
    payload = "|".join(
        [
            prev_chain_sha256,
            str(int(chunk_index)),
            str(int(start_ms)),
            str(int(end_ms)),
            audio_chunk_sha256,
            turns_sha256,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_params_hash(
    *,
    profile: str,
    precision: str,
    include_whisper: bool,
    language: str | None,
    label_style: str,
    chunk_seconds: float,
    overlap_seconds: float,
) -> str:
    raw = json.dumps(
        {
            "profile": profile,
            "precision": precision,
            "include_whisper": bool(include_whisper),
            "language": language or "",
            "label_style": label_style,
            "chunk_seconds": round(float(chunk_seconds), 3),
            "overlap_seconds": round(float(overlap_seconds), 3),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def plan_audio_chunks(
    duration_seconds: float,
    *,
    chunk_seconds: float = 900.0,
    overlap_seconds: float = 0.0,
) -> list[dict[str, Any]]:
    """Partition an arbitrarily long recording (18+ hours or more) into deterministic bounded windows."""
    total_dur = max(0.0, float(duration_seconds))
    chunk_len = max(1.0, float(chunk_seconds))
    overlap = max(0.0, min(float(overlap_seconds), chunk_len * 0.45))

    if total_dur <= 0.0:
        return [
            {
                "chunk_index": 0,
                "nominal_start_ms": 0,
                "nominal_end_ms": int(round(chunk_len * 1000)),
                "extract_start_seconds": 0.0,
                "extract_duration_seconds": chunk_len,
                "extract_end_ms": int(round(chunk_len * 1000)),
            }
        ]

    total_chunks = max(1, int(math.ceil(total_dur / chunk_len)))
    plan: list[dict[str, Any]] = []
    for idx in range(total_chunks):
        nom_start = idx * chunk_len
        nom_end = min(total_dur, (idx + 1) * chunk_len)
        if nom_end <= nom_start and idx > 0:
            break
        ext_start = max(0.0, nom_start - overlap) if idx > 0 else 0.0
        ext_dur = max(0.25, nom_end - ext_start)
        plan.append(
            {
                "chunk_index": idx,
                "nominal_start_ms": int(round(nom_start * 1000)),
                "nominal_end_ms": int(round(nom_end * 1000)),
                "extract_start_seconds": round(ext_start, 3),
                "extract_duration_seconds": round(ext_dur, 3),
                "extract_end_ms": int(round((ext_start + ext_dur) * 1000)),
            }
        )
    return plan


def load_roshi_job_turns(
    job_dir: Path,
    *,
    offset_seconds: float = 0.0,
    min_midpoint_ms: int | None = None,
    speaker_registry: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str], int]:
    """Load `turns.json` + `speaker_map.json` from a `roshi-transcription-mcp` job with optional time shift."""
    turns_path = job_dir / "turns.json"
    if not turns_path.exists():
        return [], {}, 0

    raw_turns = json.loads(turns_path.read_text(encoding="utf-8"))
    if not isinstance(raw_turns, list) or not raw_turns:
        return [], {}, 0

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
    for cid, info in speaker_map_raw.items():
        if isinstance(info, dict):
            cluster_to_label[cid] = str(info.get("name") or info.get("court_label") or cid)

    label_to_id: dict[str, int] = {}
    if speaker_registry:
        for sid_str, spk_name in speaker_registry.items():
            try:
                label_to_id[str(spk_name)] = int(sid_str)
            except (TypeError, ValueError):
                continue

    offset_ms = int(round(max(0.0, float(offset_seconds)) * 1000))
    turns_out: list[dict[str, Any]] = []
    speakers_out: dict[str, str] = {str(k): str(v) for k, v in (speaker_registry or {}).items()}
    word_total = 0

    for t in raw_turns:
        if not isinstance(t, dict):
            continue
        text = str(t.get("text") or "").strip()
        if not text:
            continue
        start_ms = offset_ms + int(round(float(t.get("start", 0.0)) * 1000))
        end_ms = offset_ms + int(round(float(t.get("end", 0.0)) * 1000))
        if end_ms < start_ms:
            end_ms = start_ms
        if min_midpoint_ms is not None and ((start_ms + end_ms) / 2.0) < float(min_midpoint_ms):
            continue

        cid = str(t.get("cluster_id") or "D1")
        spk = str(t.get("speaker_override") or cluster_to_label.get(cid) or cid)
        if spk not in label_to_id:
            next_id = (max(label_to_id.values()) + 1) if label_to_id else 1
            label_to_id[spk] = next_id
        sid = label_to_id[spk]
        speakers_out[str(sid)] = spk

        wc = int(t.get("word_count") or len(text.split()))
        word_total += wc
        turns_out.append(
            {
                "turn_index": len(turns_out),
                "turn_id": str(t.get("turn_id") or f"T{len(turns_out) + 1:04d}"),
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

    return turns_out, speakers_out, word_total


def assemble_vault_transcript_from_chunks(
    chunks: list[dict[str, Any]],
    *,
    chain_head_sha256: str = "",
    genesis_sha256: str = "",
    total_chunks: int | None = None,
    streaming_status: str = "completed",
) -> tuple[dict[str, Any], dict[str, str]]:
    """Merge persisted chunk rows in chronological order into the vault transcript structure."""
    merged_turns: list[dict[str, Any]] = []
    speakers_out: dict[str, str] = {}
    label_to_id: dict[str, int] = {}
    total_words = 0

    for ch in sorted(chunks, key=lambda item: int(item["chunk_index"])):
        try:
            raw_turns = json.loads(ch.get("turns_json") or "[]")
        except Exception:
            raw_turns = []
        if not isinstance(raw_turns, list):
            continue
        for t in raw_turns:
            if not isinstance(t, dict):
                continue
            text = str(t.get("text") or "").strip()
            if not text:
                continue
            spk = str(t.get("speaker") or "Speaker 1")
            if spk not in label_to_id:
                label_to_id[spk] = len(label_to_id) + 1
            sid = label_to_id[spk]
            speakers_out[str(sid)] = spk
            start_ms = int(t.get("start_ms") or 0)
            end_ms = int(t.get("end_ms") or start_ms)
            idx = len(merged_turns)
            merged_turns.append(
                {
                    "turn_index": idx,
                    "turn_id": f"T{idx + 1:04d}",
                    "speaker_id": sid,
                    "cluster_id": str(t.get("cluster_id") or f"D{sid}"),
                    "speaker": spk,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "start_display": str(t.get("start_display") or format_timestamp_ms(start_ms)),
                    "end_display": str(t.get("end_display") or format_timestamp_ms(end_ms)),
                    "text": text,
                    "uncertain": bool(t.get("uncertain", False)),
                }
            )
            total_words += len(text.split())

    full_text = "\n\n".join(f"[{t['speaker']}] {t['text']}" for t in merged_turns)
    plain_text = " ".join(t["text"] for t in merged_turns)
    transcript = {
        "source_engine": "roshi-transcription-mcp",
        "streaming_longform": True,
        "disclosure": UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
        "streaming_status": streaming_status,
        "completed_chunks": len(chunks),
        "total_chunks": int(total_chunks if total_chunks is not None else len(chunks)),
        "genesis_sha256": genesis_sha256,
        "chain_head_sha256": chain_head_sha256,
        "languages": ["en-US"],
        "word_count": total_words,
        "turn_count": len(merged_turns),
        "turns": merged_turns,
        "words": [],
        "text": full_text,
        "plain_text": plain_text,
    }
    return transcript, speakers_out


def verify_longform_chain(vault: RecordingsVault, recording_id: str) -> dict[str, Any]:
    """Verify SQLite chunk continuity, SHA-256 chain links, and append-only JSONL stream integrity."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    rid = str(raw["recording_id"])
    job = vault.get_longform_job(rid)
    if not job:
        return {
            "recording_id": rid,
            "has_checkpoint": False,
            "valid": True,
            "verified_chunks": 0,
            "total_chunks": 0,
            "errors": [],
        }

    chunks = vault.get_longform_chunks(rid)
    errors: list[str] = []

    expected_genesis = compute_genesis_sha256(rid, str(job.get("audio_sha256") or ""))
    if job.get("genesis_sha256") != expected_genesis:
        errors.append("Genesis SHA-256 mismatch for recording/audio pair.")

    audio_path = str(raw.get("audio_path") or "")
    if audio_path and Path(audio_path).is_file() and raw.get("audio_sha256"):
        if str(raw["audio_sha256"]) != str(job.get("audio_sha256") or ""):
            errors.append("Source recording audio_sha256 changed since checkpoint was created.")

    prev_hash = expected_genesis
    verified_chunks = 0
    for expected_idx, ch in enumerate(chunks):
        c_idx = int(ch["chunk_index"])
        if c_idx != expected_idx:
            errors.append(f"Chunk index gap: expected {expected_idx}, found {c_idx}.")
            break
        try:
            turns = json.loads(ch.get("turns_json") or "[]")
        except Exception as exc:
            errors.append(f"Chunk {c_idx}: invalid JSON in turns_json ({exc}).")
            break
        recomputed_turns_sha = compute_chunk_turns_sha256(turns)
        if ch.get("turns_sha256") != recomputed_turns_sha:
            errors.append(f"Chunk {c_idx}: turns_sha256 tamper/mismatch.")
            break
        if ch.get("prev_chain_sha256") != prev_hash:
            errors.append(f"Chunk {c_idx}: prev_chain_sha256 break.")
            break
        recomputed_link = compute_chain_link_sha256(
            prev_hash,
            c_idx,
            int(ch["start_ms"]),
            int(ch["end_ms"]),
            str(ch["audio_chunk_sha256"]),
            recomputed_turns_sha,
        )
        if ch.get("chain_sha256") != recomputed_link:
            errors.append(f"Chunk {c_idx}: chain_sha256 tamper/mismatch.")
            break
        prev_hash = recomputed_link
        verified_chunks += 1

    if chunks and job.get("chain_head_sha256") != prev_hash:
        errors.append("Job chain_head_sha256 does not match final verified chunk link.")
    if not chunks and job.get("chain_head_sha256") != expected_genesis:
        errors.append("Empty job chain_head_sha256 does not match genesis hash.")

    jsonl_path_str = str(job.get("jsonl_path") or "")
    jsonl_verified = 0
    if jsonl_path_str and Path(jsonl_path_str).is_file():
        jsonl_lines = [ln for ln in Path(jsonl_path_str).read_text(encoding="utf-8").splitlines() if ln.strip()]
        chunk_rows_jsonl = []
        for ln in jsonl_lines:
            try:
                rec = json.loads(ln)
            except Exception as exc:
                errors.append(f"JSONL stream line corrupt: {exc}")
                break
            if rec.get("event") == "chunk":
                chunk_rows_jsonl.append(rec)
        if len(chunk_rows_jsonl) < len(chunks):
            errors.append(
                f"JSONL stream has fewer chunk records ({len(chunk_rows_jsonl)}) than SQLite checkpoints ({len(chunks)})."
            )
        else:
            by_idx = {int(r["chunk_index"]): r for r in chunk_rows_jsonl if "chunk_index" in r}
            for ch in chunks:
                c_idx = int(ch["chunk_index"])
                jrec = by_idx.get(c_idx)
                if not jrec:
                    errors.append(f"JSONL stream missing chunk {c_idx}.")
                    break
                if (
                    jrec.get("chain_sha256") != ch.get("chain_sha256")
                    or jrec.get("turns_sha256") != ch.get("turns_sha256")
                    or jrec.get("audio_chunk_sha256") != ch.get("audio_chunk_sha256")
                ):
                    errors.append(f"JSONL stream mismatch at chunk {c_idx}.")
                    break
                jsonl_verified += 1
    elif chunks:
        errors.append("JSONL stream file missing despite completed chunks.")

    return {
        "recording_id": rid,
        "has_checkpoint": True,
        "valid": len(errors) == 0,
        "verified_chunks": verified_chunks,
        "jsonl_verified_chunks": jsonl_verified,
        "total_chunks": int(job.get("total_chunks") or 0),
        "completed_chunks": int(job.get("completed_chunks") or 0),
        "genesis_sha256": expected_genesis,
        "chain_head_sha256": str(job.get("chain_head_sha256") or expected_genesis),
        "errors": errors,
    }


def get_longform_checkpoint_status(
    vault: RecordingsVault,
    recording_id: str,
    *,
    verify_chain: bool = True,
) -> dict[str, Any]:
    """Return safe, policy-checked checkpoint status & SHA-256 verification for a recording."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault._row_to_public(raw)
    vault.policy.ensure_recording_allowed(
        account=pub.get("account"),
        recording_id=pub.get("recording_id"),
        title=pub.get("title"),
        labels=pub.get("labels", []) + pub.get("local_tags", []),
        transcript_text=raw.get("transcript_text", ""),
    )

    rid = str(raw["recording_id"])
    job = vault.get_longform_job(rid)
    if not job:
        return {
            "recording_id": rid,
            "title": vault.policy.redact_text(str(raw.get("title") or "")),
            "has_checkpoint": False,
            "status": "none",
            "disclosure": UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
        }

    total_chunks = max(1, int(job.get("total_chunks") or 1))
    completed_chunks = int(job.get("completed_chunks") or 0)
    covered_sec = round(float(job.get("last_completed_end_ms") or 0) / 1000.0, 2)
    pct = round(min(100.0, (completed_chunks / total_chunks) * 100.0), 2)
    res: dict[str, Any] = {
        "recording_id": rid,
        "title": vault.policy.redact_text(str(raw.get("title") or "")),
        "has_checkpoint": True,
        "status": str(job.get("status") or ""),
        "completed_chunks": completed_chunks,
        "total_chunks": int(job.get("total_chunks") or 0),
        "percent_complete": pct,
        "covered_seconds": covered_sec,
        "covered_display": format_duration(covered_sec),
        "chunk_seconds": float(job.get("chunk_seconds") or 900.0),
        "overlap_seconds": float(job.get("overlap_seconds") or 0.0),
        "genesis_sha256": str(job.get("genesis_sha256") or ""),
        "chain_head_sha256": str(job.get("chain_head_sha256") or ""),
        "jsonl_path": str(job.get("jsonl_path") or ""),
        "started_at": str(job.get("started_at") or ""),
        "updated_at": str(job.get("updated_at") or ""),
        "completed_at": str(job.get("completed_at") or ""),
        "resumable": str(job.get("status") or "") in ("in_progress", "failed", "paused")
        and completed_chunks < int(job.get("total_chunks") or 0),
        "disclosure": UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
    }
    if verify_chain:
        res["chain_verification"] = verify_longform_chain(vault, rid)
    return res


def _append_jsonl_event(jsonl_path: Path, event: dict[str, Any]) -> None:
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass


def _build_chunk_roster(base_roster: list[str] | None, known_speakers: dict[str, str]) -> list[str]:
    seen: set[str] = set()
    merged: list[str] = []
    generic = {"speaker", "speaker 1", "speaker 2"}
    for item in list(base_roster or []) + list(known_speakers.values()):
        val = str(item or "").strip()
        low = val.lower()
        if not val or low in generic or (low.startswith("d") and low[1:].isdigit()):
            continue
        if low not in seen:
            seen.add(low)
            merged.append(val)
    return merged


def run_longform_streaming_transcription(
    vault: RecordingsVault,
    recording_id: str,
    *,
    bridge: dict[str, Any],
    duration_seconds: float,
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
    resume: bool = True,
    resource_profile: str = "balanced",
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Stream-transcribe a long-form recording in bounded chunks with real-time vault & SHA-256 checkpoints."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    pub = vault._row_to_public(raw)
    vault.policy.ensure_recording_allowed(
        account=pub.get("account"),
        recording_id=pub.get("recording_id"),
        title=pub.get("title"),
        labels=pub.get("labels", []) + pub.get("local_tags", []),
        transcript_text=raw.get("transcript_text", ""),
    )

    audio_path_str = str(raw.get("audio_path") or "")
    audio_path = Path(audio_path_str)
    if not audio_path_str or not audio_path.is_file():
        raise FileNotFoundError(
            f"Local audio file not downloaded yet for {recording_id!r}. Call `download_recording` first."
        )

    rid = str(raw["recording_id"])
    title = str(raw.get("title") or rid)
    prof_res = normalize_resource_profile(resource_profile)

    eff_duration = float(duration_seconds or raw.get("duration_seconds") or 0.0)
    if eff_duration <= 0.0:
        eff_duration = float(probe_audio(audio_path).get("duration_seconds") or 0.0)

    source_sha = str(raw.get("audio_sha256") or "") or compute_sha256(audio_path)
    plan = plan_audio_chunks(eff_duration, chunk_seconds=chunk_seconds, overlap_seconds=overlap_seconds)
    total_chunks = len(plan)
    genesis_sha = compute_genesis_sha256(rid, source_sha)
    params_hash = compute_params_hash(
        profile=profile,
        precision=precision,
        include_whisper=include_whisper,
        language=language,
        label_style=label_style,
        chunk_seconds=chunk_seconds,
        overlap_seconds=overlap_seconds,
    )

    folder = (
        Path(str(raw["transcript_dir"]))
        if raw.get("transcript_dir") and Path(str(raw["transcript_dir"])).exists()
        else vault.recording_folder(str(raw["account"]), rid, title, str(raw.get("created_at") or ""))
    )
    jsonl_path = folder / STREAM_JSONL_FILENAME

    # Preserve Google's original transcript once before real-time snapshots overwrite transcript.json
    if update_vault_transcript and (folder / "transcript.json").is_file() and not (folder / "google_transcript.json").exists():
        shutil.copy2(folder / "transcript.json", folder / "google_transcript.json")

    resumed_from_chunk = 0
    existing_job = vault.get_longform_job(rid)
    if existing_job and resume:
        same_audio = str(existing_job.get("audio_sha256") or "") == source_sha
        same_params = str(existing_job.get("params_hash") or "") == params_hash
        if not same_audio or not same_params:
            raise RuntimeError(
                "Existing long-form checkpoint does not match current audio SHA-256 or transcription parameters. "
                "Pass `resume=False` to intentionally reset the checkpoint stream and restart from chunk 0."
            )
        chain_check = verify_longform_chain(vault, rid)
        if not chain_check["valid"]:
            raise RuntimeError(
                "Safe-vault checkpoint integrity check failed ("
                + "; ".join(chain_check["errors"])
                + "). Pass `resume=False` only if you want to discard the corrupted stream and restart."
            )
        resumed_from_chunk = int(existing_job.get("completed_chunks") or 0)
        if existing_job.get("status") == "completed" and resumed_from_chunk >= total_chunks:
            return {
                "status": "transcribed",
                "resumed_already_completed": True,
                "streaming_longform": True,
                "disclosure": UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
                "recording_id": rid,
                "completed_chunks": resumed_from_chunk,
                "total_chunks": total_chunks,
                "resumed_from_chunk": resumed_from_chunk,
                "newly_transcribed_chunks": 0,
                "genesis_sha256": genesis_sha,
                "chain_head_sha256": str(existing_job.get("chain_head_sha256") or genesis_sha),
                "jsonl_path": str(jsonl_path),
                "vault_fts_updated": True,
                "resource_profile": prof_res,
                "checkpoint": get_longform_checkpoint_status(vault, rid, verify_chain=True),
            }
    else:
        vault.reset_longform_job(rid)
        if jsonl_path.exists():
            jsonl_path.unlink()
        now_init = _now_iso()
        vault.upsert_longform_job(
            {
                "recording_id": rid,
                "audio_sha256": source_sha,
                "chunk_seconds": float(chunk_seconds),
                "overlap_seconds": float(overlap_seconds),
                "total_chunks": total_chunks,
                "completed_chunks": 0,
                "status": "in_progress",
                "profile": profile,
                "precision": precision,
                "label_style": label_style,
                "params_hash": params_hash,
                "genesis_sha256": genesis_sha,
                "chain_head_sha256": genesis_sha,
                "last_completed_end_ms": 0,
                "jsonl_path": str(jsonl_path),
                "started_at": now_init,
                "updated_at": now_init,
                "completed_at": "",
                "error": "",
            }
        )
        _append_jsonl_event(
            jsonl_path,
            {
                "event": "genesis",
                "recording_id": rid,
                "audio_sha256": source_sha,
                "genesis_sha256": genesis_sha,
                "total_chunks": total_chunks,
                "chunk_seconds": float(chunk_seconds),
                "disclosure": UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
                "created_at": now_init,
            },
        )

    prior_chunks = vault.get_longform_chunks(rid)
    prev_chain = (
        str(prior_chunks[-1]["chain_sha256"])
        if prior_chunks
        else str((vault.get_longform_job(rid) or {}).get("genesis_sha256") or genesis_sha)
    )
    known_speakers: dict[str, str] = {}
    for pc in prior_chunks:
        try:
            sp_map = json.loads(pc.get("speakers_json") or "{}")
            if isinstance(sp_map, dict):
                known_speakers.update({str(k): str(v) for k, v in sp_map.items()})
        except Exception:
            pass

    env, threads = build_bounded_worker_env(prof_res, pythonpath=str(bridge.get("pythonpath") or ""))
    work_dir = Path(tempfile.mkdtemp(prefix=f"roshi-longform-{rid[:8]}-", dir=str(folder)))
    newly_transcribed = 0
    last_job_dir = ""

    def _emit_progress(evt: dict[str, Any]) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback(evt)
        except Exception:
            pass

    write_transcribing_marker(
        folder,
        recording_id=rid,
        title=title,
        profile=profile,
        stage=f"Long-form streaming chunk {resumed_from_chunk + 1}/{total_chunks}",
        completed_chunks=resumed_from_chunk,
        total_chunks=total_chunks,
        covered_display=format_duration(resumed_from_chunk * chunk_seconds),
    )

    try:
        for spec in plan[resumed_from_chunk:]:
            c_idx = int(spec["chunk_index"])
            ext_start = float(spec["extract_start_seconds"])
            ext_dur = float(spec["extract_duration_seconds"])
            nom_start_ms = int(spec["nominal_start_ms"])
            chunk_wav = work_dir / f"chunk_{c_idx:04d}.wav"
            try:
                headroom = check_ram_headroom_and_pace(prof_res)
                write_transcribing_marker(
                    folder,
                    recording_id=rid,
                    title=title,
                    profile=profile,
                    stage=f"Streaming chunk {c_idx + 1}/{total_chunks} ({format_timestamp_ms(nom_start_ms)})",
                    completed_chunks=c_idx,
                    total_chunks=total_chunks,
                    covered_display=format_duration(nom_start_ms / 1000.0),
                )

                chunk_info = extract_wav_chunk(
                    audio_path,
                    chunk_wav,
                    start_seconds=ext_start,
                    duration_seconds=ext_dur,
                    threads=threads,
                )
                chunk_audio_sha = str(chunk_info["sha256"])

                eff_roster = _build_chunk_roster(roster, known_speakers)
                cmd = list(bridge["command"]) + [
                    "transcribe",
                    str(chunk_wav),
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
                for member in eff_roster:
                    cmd.extend(["--roster", member])

                per_chunk_timeout = max(1800, int(ext_dur * 4))
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=per_chunk_timeout,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"roshi-transcription-mcp failed on chunk {c_idx + 1}/{total_chunks} "
                        f"(exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}"
                    )

                try:
                    parsed_out = json.loads(proc.stdout.strip())
                except Exception:
                    parsed_out = {"raw_output": proc.stdout.strip()[-1000:]}
                job_dir_str = str(parsed_out.get("job_dir") or parsed_out.get("output_dir") or "")
                last_job_dir = job_dir_str or last_job_dir

                min_mid = nom_start_ms if c_idx > 0 and overlap_seconds > 0 else None
                chunk_turns: list[dict[str, Any]] = []
                chunk_speakers: dict[str, str] = {}
                chunk_words = 0
                if job_dir_str and Path(job_dir_str).exists():
                    chunk_turns, chunk_speakers, chunk_words = load_roshi_job_turns(
                        Path(job_dir_str),
                        offset_seconds=ext_start,
                        min_midpoint_ms=min_mid,
                        speaker_registry=known_speakers,
                    )
                    known_speakers.update(chunk_speakers)

                chunk_plain_text = " ".join(str(t.get("text") or "") for t in chunk_turns)
                if chunk_plain_text and vault.policy.is_recording_ignored(
                    account=pub.get("account"),
                    recording_id=rid,
                    title=title,
                    labels=pub.get("labels", []) + pub.get("local_tags", []),
                    transcript_text=chunk_plain_text,
                ):
                    raise PermissionError("Recording blocked by local privacy ignore policy during transcription.")

                c_start_ms = nom_start_ms if c_idx > 0 else 0
                c_end_ms = int(spec["nominal_end_ms"])
                turns_sha = compute_chunk_turns_sha256(chunk_turns)
                link_sha = compute_chain_link_sha256(
                    prev_chain,
                    c_idx,
                    c_start_ms,
                    c_end_ms,
                    chunk_audio_sha,
                    turns_sha,
                )
                now_c = _now_iso()
                chunk_row = {
                    "recording_id": rid,
                    "chunk_index": c_idx,
                    "start_ms": c_start_ms,
                    "end_ms": c_end_ms,
                    "audio_chunk_sha256": chunk_audio_sha,
                    "turns_sha256": turns_sha,
                    "prev_chain_sha256": prev_chain,
                    "chain_sha256": link_sha,
                    "turn_count": len(chunk_turns),
                    "word_count": chunk_words,
                    "turns_json": json.dumps(chunk_turns, ensure_ascii=False),
                    "speakers_json": json.dumps(known_speakers, ensure_ascii=False),
                    "created_at": now_c,
                }
                vault.save_longform_chunk_and_advance_job(
                    chunk_row,
                    completed_chunks=c_idx + 1,
                    chain_head_sha256=link_sha,
                    last_completed_end_ms=c_end_ms,
                    updated_at=now_c,
                )
                _append_jsonl_event(
                    jsonl_path,
                    {
                        "event": "chunk",
                        "recording_id": rid,
                        "chunk_index": c_idx,
                        "start_ms": c_start_ms,
                        "end_ms": c_end_ms,
                        "audio_chunk_sha256": chunk_audio_sha,
                        "turns_sha256": turns_sha,
                        "prev_chain_sha256": prev_chain,
                        "chain_sha256": link_sha,
                        "turn_count": len(chunk_turns),
                        "word_count": chunk_words,
                        "turns": chunk_turns,
                        "created_at": now_c,
                    },
                )
                prev_chain = link_sha
                newly_transcribed += 1

                all_chunks = vault.get_longform_chunks(rid)
                live_transcript, live_speakers = assemble_vault_transcript_from_chunks(
                    all_chunks,
                    chain_head_sha256=link_sha,
                    genesis_sha256=genesis_sha,
                    total_chunks=total_chunks,
                    streaming_status="in_progress" if (c_idx + 1) < total_chunks else "completed",
                )
                if update_vault_transcript:
                    vault.flush_live_transcript_snapshot(
                        rid,
                        live_transcript,
                        speakers=live_speakers,
                        longform_meta={
                            "completed_chunks": c_idx + 1,
                            "total_chunks": total_chunks,
                            "genesis_sha256": genesis_sha,
                            "chain_head_sha256": link_sha,
                            "jsonl_path": str(jsonl_path),
                            "last_completed_end_ms": c_end_ms,
                            "status": "in_progress" if (c_idx + 1) < total_chunks else "completed",
                        },
                    )
                _emit_progress(
                    {
                        "recording_id": rid,
                        "stage": "streaming_chunk_committed",
                        "completed_chunks": c_idx + 1,
                        "total_chunks": total_chunks,
                        "percent_complete": round(((c_idx + 1) / max(1, total_chunks)) * 100.0, 2),
                        "covered_display": format_duration(c_end_ms / 1000.0),
                        "chain_head_sha256": link_sha,
                        "headroom": headroom,
                        "snippet": vault.policy.redact_text(chunk_plain_text[:180]),
                    }
                )
            finally:
                chunk_wav.unlink(missing_ok=True)
                gc.collect()

        # Finalize checkpoint job & contextual speaker pass
        all_chunks = vault.get_longform_chunks(rid)
        final_transcript, final_speakers = assemble_vault_transcript_from_chunks(
            all_chunks,
            chain_head_sha256=prev_chain,
            genesis_sha256=genesis_sha,
            total_chunks=total_chunks,
            streaming_status="completed",
        )
        now_done = _now_iso()
        cur_job = vault.get_longform_job(rid) or {}
        vault.upsert_longform_job(
            {
                "recording_id": rid,
                "audio_sha256": source_sha,
                "chunk_seconds": float(chunk_seconds),
                "overlap_seconds": float(overlap_seconds),
                "total_chunks": total_chunks,
                "completed_chunks": len(all_chunks),
                "status": "completed",
                "profile": profile,
                "precision": precision,
                "label_style": label_style,
                "params_hash": params_hash,
                "genesis_sha256": genesis_sha,
                "chain_head_sha256": prev_chain,
                "last_completed_end_ms": int(cur_job.get("last_completed_end_ms") or 0),
                "jsonl_path": str(jsonl_path),
                "started_at": str(cur_job.get("started_at") or now_done),
                "updated_at": now_done,
                "completed_at": now_done,
                "error": "",
            }
        )
        _append_jsonl_event(
            jsonl_path,
            {
                "event": "completed",
                "recording_id": rid,
                "completed_chunks": len(all_chunks),
                "total_chunks": total_chunks,
                "chain_head_sha256": prev_chain,
                "completed_at": now_done,
            },
        )
        if update_vault_transcript:
            vault.flush_live_transcript_snapshot(
                rid,
                final_transcript,
                speakers=final_speakers,
                longform_meta={
                    "completed_chunks": len(all_chunks),
                    "total_chunks": total_chunks,
                    "genesis_sha256": genesis_sha,
                    "chain_head_sha256": prev_chain,
                    "jsonl_path": str(jsonl_path),
                    "status": "completed",
                    "completed_at": now_done,
                },
            )
            try:
                from .transcript_editor import reanalyze_speakers_in_transcript

                reanalyze_speakers_in_transcript(
                    vault,
                    vault.policy,
                    rid,
                    re_render_job=False,
                    use_local_llm=False,
                )
            except Exception:
                pass

        return {
            "status": "transcribed",
            "streaming_longform": True,
            "disclosure": UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
            "recording_id": rid,
            "quality": {
                "profile": profile,
                "precision": precision,
                "include_whisper": include_whisper,
                "device": device,
                "language": language,
                "label_style": label_style,
            },
            "completed_chunks": len(all_chunks),
            "total_chunks": total_chunks,
            "resumed_from_chunk": resumed_from_chunk,
            "newly_transcribed_chunks": newly_transcribed,
            "genesis_sha256": genesis_sha,
            "chain_head_sha256": prev_chain,
            "jsonl_path": str(jsonl_path),
            "job_dir": last_job_dir,
            "vault_fts_updated": bool(update_vault_transcript),
            "resource_profile": prof_res,
            "checkpoint": get_longform_checkpoint_status(vault, rid, verify_chain=True),
        }
    except Exception as exc:
        cur_job = vault.get_longform_job(rid)
        if cur_job:
            cur_job["status"] = "failed"
            cur_job["updated_at"] = _now_iso()
            cur_job["error"] = str(exc)[:500]
            vault.upsert_longform_job(cur_job)
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
