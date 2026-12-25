"""Local content, safety/DV, sentiment/emotion tagging & lifecycle status for Roshi's Recorder MCP.

Derives deterministic, zero-latency tags across:
- Safety / Abuse / Evidence (`dv_abuse`, `abuse_harassment`, `violence_threats`, `evidence_noteworthy`)
- Topic (`legal`, `civic`, `medical`, `consumer`, `phone_call`, `personal`, `work`, `multi_speaker`, `voice_memo`, `long_recording`)
- Sentiment & Emotion (`emotion:hostile`, `emotion:distressed`, `emotion:frustrated`, `emotion:sad`, `emotion:urgent`, `emotion:calm`, `emotion:positive`)
- Format & Lifecycle (`downloading`, `transcribing`, `analyzing`, `court_diarized`, `google_draft`, `edited`)
- Audio Events (`music`, `laughter`, `applause`) & Custom User Tags (`labels`, `local_tags`)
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
ANALYSIS_FILENAME = "analysis.json"

# Safety, Domestic Violence, Abuse & Evidence Detection Rules
_SAFETY_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "dv_abuse",
        "Domestic Violence / DV",
        "safety",
        re.compile(
            r"\b(domestic\s+violence|domestic\s+abuse|protective\s+order|restraining\s+order|"
            r"order\s+of\s+protection|battered|dv\s+shelter|strangle[ds]?|chok(?:e|ed|ing)|"
            r"abuser|abusive\s+(?:ex|husband|wife|partner|relationship)|coercive\s+control|"
            r"cps|child\s+protective|bruise[ds]?|black\s+eye|hit\s+me|pushed\s+me|grabbed\s+me|"
            r"put\s+hands\s+on|threw\s+(?:me|something\s+at))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "abuse_harassment",
        "Abuse / Harassment",
        "safety",
        re.compile(
            r"\b(harass(?:ing|ment|ed)?|stalk(?:ing|ed|er)?|intimidat(?:e|ing|ion|ed)|"
            r"gaslight(?:ing|ed)?|verbal\s+abuse|emotional\s+abuse|manipulat(?:e|ing|ion)|"
            r"screaming\s+at\s+me|yelling\s+at\s+me|bullying|blackmail|extort(?:ion)?|"
            r"shut\s+the\s+fuck\s+up|piece\s+of\s+shit|you'?re\s+crazy|nobody\s+will\s+believe\s+you)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "violence_threats",
        "Violence / Threats",
        "safety",
        re.compile(
            r"\b(threaten(?:ed|ing|s)?|kill\s+(?:you|me|him|her|myself)|hurt\s+(?:you|me|the\s+kids)|"
            r"assault(?:ed|ing)?|battery|weapon|gun|knife|punch(?:ed|ing)?|slap(?:ped|ping)?|"
            r"kick(?:ed|ing)\s+(?:me|the\s+door)|break\s+in|smash(?:ed|ing)|violent|violence|"
            r"scared\s+for\s+my\s+(?:life|safety)|afraid\s+of\s+(?:him|her))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "evidence_noteworthy",
        "Evidence / Admissions",
        "safety",
        re.compile(
            r"\b(recorded\s+line|on\s+the\s+record|for\s+the\s+record|false\s+statement|"
            r"perjury|admit(?:ted|ting|s)?|confess(?:ed|ion)?|refus(?:ed|ing|es)\s+to|"
            r"deni(?:ed|al|es)|evidence|exhibit|witness|documentation|proof|confirmed\s+(?:she|he|they)|"
            r"violat(?:ed|ing|ion)\s+(?:the\s+)?(?:order|court|custody|visitation)|"
            r"case\s+number|incident\s+number|report\s+number)\b",
            re.IGNORECASE,
        ),
    ),
]

# Topic Rules
_TOPIC_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "legal",
        "Legal / Law",
        "topic",
        re.compile(
            r"\b(attorney|lawyer|family\s+law|law\s+firm|counsel|court|judge|hearing|"
            r"subpoena|deposition|motion|filing|case\s+number|custody|visitation|settlement|"
            r"lawsuit|sue|plaintiff|defendant|affidavit|testimony|legal|probate|paralegal|mediation)\b",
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
            r"city\s+hall|911|badge\s+number|internal\s+affairs|body\s*cam|patrol|trooper)\b",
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
            r"nurse|symptom|appointment|lab\s+results|mri|surgery|medication|pediatric|psychiatrist)\b",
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

# Sentiment & Emotion Rules (scored by hit count so brief incidental mentions don't over-tag)
_EMOTION_RULES: list[tuple[str, str, int, re.Pattern[str]]] = [
    (
        "emotion:hostile",
        "Hostile / Heated",
        2,
        re.compile(
            r"\b(fuck(?:ing|ed|s)?|bullshit|shut\s+up|idiot|stupid|liar|lying|"
            r"screaming|yelling|furious|pissed|hell\s+no|don'?t\s+touch\s+me|get\s+out|"
            r"leave\s+me\s+alone|stop\s+lying|angry|rage|hostile)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "emotion:distressed",
        "Distressed / Fearful",
        2,
        re.compile(
            r"\b(scared|afraid|terrified|panic(?:king)?|anxious|anxiety|shaking|"
            r"crying|help\s+me|please\s+stop|unsafe|overwhelmed|terrifying|nightmare|"
            r"worried\s+sick|can'?t\s+breathe|stressed)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "emotion:frustrated",
        "Frustrated / Tense",
        2,
        re.compile(
            r"\b(frustrat(?:ed|ing|ion)|ridiculous|unacceptable|refus(?:ed|ing|es)|"
            r"nobody\s+(?:will|is)|tired\s+of|sick\s+of|still\s+haven'?t|how\s+many\s+times|"
            r"waste\s+of\s+time|runaround|denied|stonewalling|impossible)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "emotion:sad",
        "Sad / Heavy",
        2,
        re.compile(
            r"\b(heartbroken|devastated|grief|miss\s+(?:him|her|them|you)|passed\s+away|"
            r"funeral|depressed|lonely|hopeless|hurt(?:ing)?\s+so\s+much|sad|tears|sorry\s+for\s+your\s+loss)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "emotion:urgent",
        "Urgent",
        2,
        re.compile(
            r"\b(urgent|emergency|asap|right\s+now|immediately|deadline|today\s+before|"
            r"time\s+sensitive|critical|911|need\s+this\s+now)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "emotion:positive",
        "Warm / Positive",
        3,
        re.compile(
            r"\b(thank\s+you|appreciate|grateful|wonderful|awesome|great\s+news|"
            r"love\s+you|happy|excited|glad|relieved|perfect|congratulations|proud)\b",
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
    completed_chunks: int | None = None,
    total_chunks: int | None = None,
    covered_display: str = "",
) -> Path | None:
    """Write a cross-process `.transcribing.json` marker so any UI/tool sees live progress."""
    if not transcript_dir:
        return None
    tdir = Path(transcript_dir)
    if not tdir.is_dir():
        return None
    marker = tdir / TRANSCRIBING_MARKER_FILENAME
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    now_epoch = time.time()
    started_at = now_iso
    started_epoch = now_epoch
    if marker.is_file():
        try:
            prev = json.loads(marker.read_text(encoding="utf-8"))
            if isinstance(prev, dict) and prev.get("recording_id") == recording_id:
                started_at = str(prev.get("started_at") or started_at)
                started_epoch = float(prev.get("started_epoch") or started_epoch)
        except Exception:
            pass
    payload: dict[str, Any] = {
        "recording_id": recording_id,
        "title": title,
        "status": "transcribing",
        "stage": stage,
        "profile": profile,
        "pid": os.getpid(),
        "started_at": started_at,
        "started_epoch": started_epoch,
        "updated_at": now_iso,
        "updated_epoch": now_epoch,
    }
    if completed_chunks is not None:
        payload["completed_chunks"] = int(completed_chunks)
    if total_chunks is not None:
        payload["total_chunks"] = int(total_chunks)
    if covered_display:
        payload["covered_display"] = covered_display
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
        now = time.time()
        last_heartbeat = float(data.get("updated_epoch") or data.get("started_epoch") or marker.stat().st_mtime)
        if now - last_heartbeat > 7200:
            marker.unlink(missing_ok=True)
            return None
        pid = int(data.get("pid") or 0)
        if pid and pid != os.getpid() and not _pid_is_alive(pid):
            marker.unlink(missing_ok=True)
            return None
        started = float(data.get("started_epoch") or last_heartbeat)
        data["elapsed_seconds"] = max(0, int(now - started))
        return data
    except Exception:
        return None


def load_cached_analysis(transcript_dir: Path | str | None) -> dict[str, Any] | None:
    """Fast local read of `<transcript_dir>/analysis.json` if previously generated."""
    if not transcript_dir:
        return None
    ap = Path(transcript_dir) / ANALYSIS_FILENAME
    if not ap.is_file():
        return None
    try:
        data = json.loads(ap.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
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


def compute_lifecycle_status(
    *,
    has_audio: bool,
    has_transcript: bool,
    has_court_job: bool,
    has_analysis: bool = False,
    is_downloading: bool = False,
    active_transcription: dict[str, Any] | None = None,
    is_analyzing: bool = False,
    last_error: str = "",
) -> dict[str, str]:
    """Compute a crisp, unmistakable per-recording lifecycle status badge."""
    if is_downloading:
        return {
            "id": "downloading",
            "label": "Downloading…",
            "detail": "Downloading audio and transcript into your local SHA-256 vault",
            "css": "lc-downloading",
        }
    if active_transcription:
        prof = str(active_transcription.get("profile") or "dual")
        return {
            "id": "transcribing",
            "label": "Transcribing…",
            "detail": f"Running local GPU diarization & ASR ({prof})",
            "css": "lc-transcribing",
        }
    if is_analyzing:
        return {
            "id": "analyzing",
            "label": "Analyzing…",
            "detail": "Generating gist, smart title, sentiment & safety flags",
            "css": "lc-analyzing",
        }
    if last_error:
        return {
            "id": "error",
            "label": "Error",
            "detail": last_error[:160],
            "css": "lc-error",
        }
    if not has_audio:
        return {
            "id": "pending_audio",
            "label": "Pending Audio",
            "detail": "Metadata indexed; local audio file not downloaded yet",
            "css": "lc-pending",
        }
    if has_court_job and has_analysis:
        return {
            "id": "complete",
            "label": "Complete",
            "detail": "Audio archived + Court Diarized + Gist & Tags complete",
            "css": "lc-complete",
        }
    if has_court_job:
        return {
            "id": "court_ready",
            "label": "Court Complete",
            "detail": "Audio archived + Court PDF/DOCX diarized",
            "css": "lc-complete",
        }
    if has_transcript:
        return {
            "id": "archived_draft",
            "label": "Downloaded · Draft",
            "detail": "Audio archived with Google draft transcript (ready for GPU Court transcription)",
            "css": "lc-draft",
        }
    return {
        "id": "audio_only",
        "label": "Downloaded",
        "detail": "Audio archived locally (no transcript yet)",
        "css": "lc-draft",
    }


def classify_recording_tags(
    row: dict[str, Any],
    *,
    transcript_text: str = "",
    active_transcription: dict[str, Any] | None = None,
    cached_analysis: dict[str, Any] | None = None,
    edited: bool = False,
) -> list[dict[str, str]]:
    """Return structured safety/DV, topic, emotion, format, audio-event & custom tags."""
    tags: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    seen_labels: set[str] = set()

    def _add(tid: str, label: str, category: str) -> None:
        key = tid.strip().lower()
        lbl_key = " ".join(label.strip().lower().split())
        if not key or key in seen_ids or (lbl_key and lbl_key in seen_labels):
            return
        seen_ids.add(key)
        if lbl_key:
            seen_labels.add(lbl_key)
        tags.append({"id": key, "label": label, "category": category})

    t_dir = row.get("transcript_dir") or ""
    live_tx = active_transcription or read_transcribing_marker(t_dir)
    if live_tx:
        _add("transcribing", "Transcribing…", "transcribing")

    analysis = cached_analysis if cached_analysis is not None else load_cached_analysis(t_dir)

    # Combine title + first 6500 chars of transcript + existing local tags text
    title = str(row.get("title") or "")
    local_tags_raw = row.get("local_tags") or []
    if isinstance(local_tags_raw, str):
        try:
            local_tags_raw = json.loads(local_tags_raw)
        except Exception:
            local_tags_raw = []
    local_tags_str = " ".join(str(x) for x in local_tags_raw)
    sample = f"{title}\n{local_tags_str}\n{str(transcript_text or '')[:6500]}"

    # 1. Safety / Abuse / DV / Evidence tags (highest priority!)
    if "dv_related" in local_tags_str.lower() or "domestic abuse" in local_tags_str.lower():
        _add("dv_abuse", "Domestic Violence / DV", "safety")
    for tid, lbl, cat, pattern in _SAFETY_RULES:
        if pattern.search(sample):
            _add(tid, lbl, cat)

    # Merge any safety flags from cached AI analysis
    if isinstance(analysis, dict):
        for flag in analysis.get("noteworthy_flags") or []:
            if isinstance(flag, dict) and flag.get("tag_id") and flag.get("label"):
                _add(str(flag["tag_id"]), str(flag["label"]), "safety")

    # 2. Format / provenance tags
    job_dir = str(row.get("transcription_job_dir") or "")
    has_court_job = bool(job_dir and Path(job_dir).is_dir())
    if has_court_job:
        _add("court_diarized", "Court Diarized", "format")
    elif row.get("has_transcript") or transcript_text:
        _add("google_draft", "Google Draft", "format")

    if edited:
        _add("edited", "Edited", "status")

    # 3. Audio event tags (Google Recorder audio_tags.json)
    audio_events = _read_audio_event_tags(t_dir)
    for raw_ev in audio_events:
        tid, lbl = _AUDIO_EVENT_MAP[raw_ev]
        cat = "topic" if tid == "phone_call" else "audio_event"
        _add(tid, lbl, cat)

    if "phone_call" not in seen_ids and _PHONE_TEXT_RE.search(sample):
        _add("phone_call", "Phone Call", "topic")

    # 4. Content / Topic tags
    for tid, lbl, cat, pattern in _TOPIC_RULES:
        if pattern.search(sample):
            _add(tid, lbl, cat)

    # 5. Sentiment & Emotion tags
    emotion_added = False
    if isinstance(analysis, dict) and isinstance(analysis.get("emotions"), list):
        for em in analysis["emotions"][:3]:
            em_s = str(em or "").strip()
            if em_s:
                slug = re.sub(r"[^a-z0-9]+", "_", em_s.lower()).strip("_")
                if slug:
                    _add(f"emotion:{slug}", em_s, "emotion")
                    emotion_added = True

    for tid, lbl, min_hits, pattern in _EMOTION_RULES:
        hits = pattern.findall(sample)
        if len(hits) >= min_hits:
            _add(tid, lbl, "emotion")
            emotion_added = True

    if not emotion_added and len(str(transcript_text or "").split()) >= 25:
        _add("emotion:calm", "Calm / Neutral", "emotion")

    # 6. Structural tags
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

    # 7. Custom user labels & local_tags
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
