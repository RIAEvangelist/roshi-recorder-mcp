"""Local content-based tagging & live transcription status detection for Roshi's Recorder MCP.

Derives deterministic, zero-latency content/topic tags from a recording's title, transcript
preview, speaker count, duration, Google Recorder audio event tags (`audio_tags.json`),
and custom user labels/tags — plus detects active in-flight transcriptions across processes
via `<transcript_dir>/.transcribing.json`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path
from typing import Any

TRANSCRIBING_MARKER_FILENAME = ".transcribing.json"

# (tag_id, display_label, category, regex_pattern)
_TOPIC_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "legal",
        "Legal / Law",
        "topic",
        re.compile(
            r"\b(attorney|lawyer|family\s+law|law\s+firm|counsel|court|judge|hearing|"
            r"subpoena|deposition|motion|filing|case\s+number|custody|settlement|"
            r"lawsuit|sue|plaintiff|defendant|affidavit|testimony|legal|probate|paralegal)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "civic",
        "Police / Civic",
        "topic",
        re.compile(
            r"\b(police|officer|sergeant|sgt\.?|lieutenant|lt\.?|watch\s+commander|"
            r"precinct|dispatch|mpd|hpd|sheriff|deputy|detective|mayor'?s?\s+office|"
            r"city\s+hall|911|badge\s+number|internal\s+affairs|body\s*cam|patrol)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "medical",
        "Medical / Health",
        "topic",
        re.compile(
            r"\b(neurology|doctor|dr\.|clinic|hospital|medical|prescription|pharmacy|"
            r"therapy|therapist|patient|diagnosis|blue\s+button|health\s+care|"
            r"nurse|symptom|appointment|lab\s+results|mri|surgery|medication|pediatric)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "consumer",
        "Auto / Consumer",
        "topic",
        re.compile(
            r"\b(nissan|volkswagen|vw|dealership|warranty|mechanic|auto\s+repair|"
            r"sunrun|solar|refund|billing|invoice|customer\s+service|claim\s+number|"
            r"insurance|adjuster|denial|loan|mortgage|bank|credit\s+card|dispute)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "personal",
        "Personal / Family",
        "topic",
        re.compile(
            r"\b(grandma|grandpa|mom|mother|dad|father|family|birthday|kids|children|"
            r"daughter|son|wife|husband|sister|brother|dinner|vacation|home)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "work",
        "Work / Project",
        "topic",
        re.compile(
            r"\b(meeting|standup|sprint|roadmap|client|deliverable|deadline|budget|"
            r"proposal|interview|onboarding|presentation|architecture|deployment)\b",
            re.IGNORECASE,
        ),
    ),
]

_PHONE_TEXT_RE = re.compile(
    r"(\+1\d{10}|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b|"
    r"\b(recorded\s+line|voicemail|leave\s+a\s+message|calling\s+from|call\s+back|"
    r"thank\s+you\s+for\s+calling|please\s+hold|press\s+\d|extension\s+\d+|dispatch)\b)",
    re.IGNORECASE,
)

_AUDIO_EVENT_MAP: dict[str, tuple[str, str]] = {
    "TELEPHONE": ("phone_call", "Phone Call"),
    "MUSIC": ("music", "Music"),
    "LAUGHTER": ("laughter", "Laughter"),
    "APPLAUSE": ("applause", "Applause"),
}


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes

            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except OSError:
        return False
    except Exception:
        return True


def write_transcribing_marker(
    transcript_dir: Path | str,
    *,
    recording_id: str,
    title: str = "",
    profile: str = "dual",
    stage: str = "transcribing",
) -> Path | None:
    """Write a cross-process `.transcribing.json` marker so any UI/tool sees live progress."""
    if not transcript_dir:
        return None
    tdir = Path(transcript_dir)
    if not tdir.is_dir():
        return None
    marker = tdir / TRANSCRIBING_MARKER_FILENAME
    payload = {
        "recording_id": recording_id,
        "title": title,
        "status": "transcribing",
        "stage": stage,
        "profile": profile,
        "pid": os.getpid(),
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "started_epoch": time.time(),
    }
    try:
        tmp = marker.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, marker)
        return marker
    except OSError:
        return None


def clear_transcribing_marker(transcript_dir: Path | str | None) -> None:
    if not transcript_dir:
        return
    try:
        (Path(transcript_dir) / TRANSCRIBING_MARKER_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass


def read_transcribing_marker(transcript_dir: Path | str | None) -> dict[str, Any] | None:
    """Read an active `.transcribing.json` marker, automatically ignoring dead/stale processes."""
    if not transcript_dir:
        return None
    marker = Path(transcript_dir) / TRANSCRIBING_MARKER_FILENAME
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        age = time.time() - float(data.get("started_epoch") or marker.stat().st_mtime)
        if age > 7200:
            marker.unlink(missing_ok=True)
            return None
        pid = int(data.get("pid") or 0)
        if pid and pid != os.getpid() and not _pid_is_alive(pid):
            marker.unlink(missing_ok=True)
            return None
        data["elapsed_seconds"] = max(0, int(age))
        return data
    except Exception:
        return None


def _read_audio_event_tags(transcript_dir: Path | str | None) -> list[str]:
    if not transcript_dir:
        return []
    at_path = Path(transcript_dir) / "audio_tags.json"
    if not at_path.is_file():
        return []
    try:
        raw = json.loads(at_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        seen: list[str] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            tag = str(item.get("tag") or "").upper()
            if tag in _AUDIO_EVENT_MAP and tag not in seen:
                seen.append(tag)
        return seen
    except Exception:
        return []


def classify_recording_tags(
    row: dict[str, Any],
    *,
    transcript_text: str = "",
    active_transcription: dict[str, Any] | None = None,
    edited: bool = False,
) -> list[dict[str, str]]:
    """Return structured content, audio-event, format, and custom tags for a recording.

    Each tag item has `{id, label, category}` where `category` is one of:
    `transcribing`, `topic`, `format`, `audio_event`, `custom`, `status`.
    """
    tags: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    def _add(tid: str, label: str, category: str) -> None:
        key = tid.strip().lower()
        if not key or key in seen_ids:
            return
        seen_ids.add(key)
        tags.append({"id": key, "label": label, "category": category})

    t_dir = row.get("transcript_dir") or ""
    live_tx = active_transcription or read_transcribing_marker(t_dir)
    if live_tx:
        _add("transcribing", "Transcribing…", "transcribing")

    # Format / provenance tags
    job_dir = str(row.get("transcription_job_dir") or "")
    has_court_job = bool(job_dir and Path(job_dir).is_dir())
    if has_court_job:
        _add("court_diarized", "Court Diarized", "format")
    elif row.get("has_transcript") or transcript_text:
        _add("google_draft", "Google Draft", "format")

    if edited:
        _add("edited", "Edited", "status")

    # Audio event tags (Google Recorder audio_tags.json)
    audio_events = _read_audio_event_tags(t_dir)
    for raw_ev in audio_events:
        tid, lbl = _AUDIO_EVENT_MAP[raw_ev]
        cat = "topic" if tid == "phone_call" else "audio_event"
        _add(tid, lbl, cat)

    # Combine title + first 4500 chars of transcript for fast local topic classification
    title = str(row.get("title") or "")
    sample = f"{title}\n{str(transcript_text or '')[:4500]}"

    if "phone_call" not in seen_ids and _PHONE_TEXT_RE.search(sample):
        _add("phone_call", "Phone Call", "topic")

    for tid, lbl, cat, pattern in _TOPIC_RULES:
        if pattern.search(sample):
            _add(tid, lbl, cat)

    # Structural tags (multi-speaker meeting, long recording, short voice memo)
    speakers = row.get("speakers")
    if isinstance(speakers, str):
        try:
            speakers = json.loads(speakers)
        except Exception:
            speakers = {}
    speaker_count = len(speakers) if isinstance(speakers, dict) else 0
    dur = float(row.get("duration_seconds") or 0.0)

    if speaker_count >= 3:
        _add("multi_speaker", f"{speaker_count} Speakers", "topic")
    elif dur > 0 and dur <= 180 and "phone_call" not in seen_ids and speaker_count <= 1:
        _add("voice_memo", "Voice Memo", "topic")

    if dur >= 1200:
        _add("long_recording", "20m+", "topic")

    # Custom user labels & local_tags
    for field_name in ("labels", "local_tags"):
        vals = row.get(field_name)
        if isinstance(vals, str):
            try:
                vals = json.loads(vals)
            except Exception:
                vals = []
        if isinstance(vals, list):
            for lbl in vals:
                clean = str(lbl or "").strip()
                if clean:
                    _add(f"custom:{clean.lower()}", clean, "custom")

    return tags
