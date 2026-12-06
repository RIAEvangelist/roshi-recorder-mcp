"""Closure JSPB protocol encoders, decoders, and transcript formatters for Google Recorder.

Matches the live `pixelrecorder-pa.clients6.google.com/$rpc/...` schemas for:
- `java.com.google.wireless.android.pixel.recorder.protos.PlaybackService`
- `java.com.google.wireless.android.pixel.recorder.sharedclient.audioediting.protos.EditingService`

In Closure JSPB (`application/json+protobuf`), 1-based protobuf field `N` maps to
0-based JSON array index `N - 1`. Trailing unset fields may be omitted or `null`.
"""

from __future__ import annotations

import datetime as dt
import time
from typing import Any

PLAYBACK_SERVICE = "java.com.google.wireless.android.pixel.recorder.protos.PlaybackService"
EDITING_SERVICE = "java.com.google.wireless.android.pixel.recorder.sharedclient.audioediting.protos.EditingService"

AUDIO_TAG_ENUM: dict[int, str] = {
    0: "UNKNOWN",
    1: "SPEECH",
    2: "MUSIC",
    3: "WHISTLING",
    4: "APPLAUSE",
    5: "KNOCK",
    6: "BIRD",
    7: "CAT",
    8: "DOG",
    9: "ROOSTER",
    10: "LAUGHTER",
    11: "TELEPHONE",
    12: "DIDGERIDOO",
}
AUDIO_TAG_NAME_TO_ID: dict[str, int] = {v: k for k, v in AUDIO_TAG_ENUM.items()}

SHARE_STATE_LABELS: dict[int, str] = {
    0: "private",
    1: "private",
    2: "public_link",
    3: "shared_with_people",
}


def _field(arr: Any, field_num: int, default: Any = None) -> Any:
    """Read 1-based protobuf field `field_num` from a JSPB array."""
    if not isinstance(arr, list):
        return default
    idx = field_num - 1
    if idx < 0 or idx >= len(arr):
        return default
    val = arr[idx]
    return default if val is None else val


def parse_timestamp(raw: Any) -> dict[str, Any]:
    """Decode JSPB Timestamp `[seconds, nanos]` to epoch seconds + ISO-8601 UTC."""
    if not isinstance(raw, list) or not raw:
        return {"epoch_seconds": 0.0, "iso_utc": ""}
    try:
        sec = int(raw[0]) if raw[0] is not None else 0
    except (ValueError, TypeError):
        sec = 0
    try:
        nanos = int(raw[1]) if len(raw) > 1 and raw[1] is not None else 0
    except (ValueError, TypeError):
        nanos = 0
    epoch = sec + (nanos / 1_000_000_000.0)
    iso = (
        dt.datetime.fromtimestamp(epoch, tz=dt.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
        if sec > 0
        else ""
    )
    return {"epoch_seconds": epoch, "iso_utc": iso}


def parse_duration_seconds(raw: Any) -> float:
    """Decode JSPB Duration `[seconds, nanos]` to float seconds."""
    if not isinstance(raw, list) or not raw:
        return 0.0
    try:
        sec = int(raw[0]) if raw[0] is not None else 0
    except (ValueError, TypeError):
        sec = 0
    try:
        nanos = int(raw[1]) if len(raw) > 1 and raw[1] is not None else 0
    except (ValueError, TypeError):
        nanos = 0
    return round(sec + (nanos / 1_000_000_000.0), 3)


def format_duration(seconds: float) -> str:
    """Format seconds as `MM:SS` or `HH:MM:SS`."""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_timestamp_ms(ms: int | float, *, srt: bool = False) -> str:
    """Format milliseconds as `HH:MM:SS,mmm` (SRT) or `HH:MM:SS.mmm` (VTT/display)."""
    total_ms = max(0, int(round(ms)))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, frac = divmod(rem, 1000)
    sep = "," if srt else "."
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{frac:03d}"


def parse_timecode_to_seconds(value: str | int | float) -> float:
    """Parse seconds, `MM:SS`, `HH:MM:SS`, or `MM:SS.mmm` into float seconds."""
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        raise ValueError("Empty timecode.")
    if ":" not in text:
        return max(0.0, float(text))
    parts = text.split(":")
    if len(parts) == 2:
        m, s = parts
        return max(0.0, int(m) * 60 + float(s))
    if len(parts) == 3:
        h, m, s = parts
        return max(0.0, int(h) * 3600 + int(m) * 60 + float(s))
    raise ValueError(f"Unsupported timecode format: {value!r}")


def encode_timestamp(epoch_seconds: float | None = None) -> list[Any]:
    ts = time.time() if epoch_seconds is None else float(epoch_seconds)
    sec = int(ts)
    nanos = int((ts - sec) * 1_000_000_000)
    return [str(sec), nanos]


def encode_duration(seconds: float) -> list[Any]:
    sec = int(seconds)
    nanos = int(round((seconds - sec) * 1_000_000_000))
    return [str(sec), nanos]


# ----------------------------------------------------------------------
# Request Builders
# ----------------------------------------------------------------------


def encode_get_recording_list_req(
    cursor_epoch_seconds: float | None = None,
    page_size: int = 50,
    label_filter: str = "",
) -> list[Any]:
    return [encode_timestamp(cursor_epoch_seconds), int(page_size), str(label_filter or "")]


def encode_recording_id_req(recording_id: str) -> list[Any]:
    return [str(recording_id)]


def encode_search_req(
    query: str,
    *,
    audio_tags: list[str] | None = None,
    page_token: str | None = None,
    page_size: int = 20,
    extra_filters: list[str] | None = None,
) -> list[Any]:
    tag_ids: list[list[int]] = []
    if audio_tags:
        for tag in audio_tags:
            tid = AUDIO_TAG_NAME_TO_ID.get(tag.strip().upper())
            if tid is not None:
                tag_ids.append([tid])
    if not tag_ids:
        tag_ids = [[0]]
    req: list[Any] = [
        str(query or ""),
        tag_ids,
        page_token or None,
        None,
        int(page_size),
    ]
    if extra_filters:
        req.extend([None, [str(f) for f in extra_filters]])
    return req


def encode_single_recording_search_req(
    recording_id: str,
    query: str,
    *,
    audio_tags: list[str] | None = None,
) -> list[Any]:
    tag_ids: list[list[int]] | None = None
    if audio_tags:
        resolved = [
            [AUDIO_TAG_NAME_TO_ID[t.strip().upper()]]
            for t in audio_tags
            if t.strip().upper() in AUDIO_TAG_NAME_TO_ID
        ]
        if resolved:
            tag_ids = resolved
    return [str(recording_id), str(query), None, tag_ids]


def encode_update_title_req(recording_id: str, new_title: str) -> list[Any]:
    return [str(recording_id), str(new_title)]


def encode_update_labels_req(
    recording_id: str,
    *,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
) -> list[Any]:
    # Protobuf map<string, LabelAction> in JSPB is encoded as [[key, action], ...]
    # where 1 = ADD and 2 = DELETE.
    entries: list[list[Any]] = []
    for lbl in add_labels or []:
        if lbl.strip():
            entries.append([lbl.strip(), 1])
    for lbl in remove_labels or []:
        if lbl.strip():
            entries.append([lbl.strip(), 2])
    return [str(recording_id), entries]


def encode_change_share_state_req(recording_id: str, state: str) -> list[Any]:
    normalized = state.strip().lower()
    if normalized in ("private", "1", "0"):
        state_int = 1
    elif normalized in ("public", "public_link", "2"):
        state_int = 2
    else:
        raise ValueError(f"Unsupported share state {state!r}. Use 'private' or 'public'.")
    return [str(recording_id), state_int]


def encode_delete_recordings_req(recording_ids: list[str]) -> list[Any]:
    return [[str(rid) for rid in recording_ids]]


def encode_rename_speaker_req(recording_id: str, speaker_id: int, new_name: str) -> list[Any]:
    return [str(recording_id), [[int(speaker_id)], [str(new_name)]]]


# ----------------------------------------------------------------------
# Response Decoders
# ----------------------------------------------------------------------


def parse_speaker_list(raw: Any) -> dict[int, str]:
    """Decode `SpeakerList` (`fl`) into `{speaker_id: display_name}`."""
    speakers: dict[int, str] = {}
    entries = _field(raw, 1, [])
    if not isinstance(entries, list):
        return speakers
    for item in entries:
        if not isinstance(item, list):
            continue
        sid = _field(item, 1)
        name = _field(item, 2, "")
        if sid is not None:
            try:
                speakers[int(sid)] = str(name)
            except (ValueError, TypeError):
                continue
    return speakers


def parse_recording_metadata(raw: Any) -> dict[str, Any]:
    """Decode `RecordingMetadata` (`nl`) JSPB array into a clean dict."""
    rec_id = str(_field(raw, 1, "") or "")
    title = str(_field(raw, 2, "") or "")
    created = parse_timestamp(_field(raw, 3))
    duration_sec = parse_duration_seconds(_field(raw, 4))
    location = str(_field(raw, 7, "") or "")
    share_id = str(_field(raw, 14, "") or rec_id)
    raw_share_state = _field(raw, 16, 0)
    try:
        share_state_int = int(raw_share_state)
    except (ValueError, TypeError):
        share_state_int = 0
    if share_state_int in (0, 1):
        share_state = "private"
    elif share_state_int == 2:
        share_state = "public_link"
    else:
        share_state = "shared_with_people"

    speakers = parse_speaker_list(_field(raw, 21))
    raw_labels = _field(raw, 22, [])
    labels = [str(lbl) for lbl in raw_labels] if isinstance(raw_labels, list) else []

    # Embedded audio tag summary (field 11 -> field 1: [[encoded_time, tag_enum], ...])
    tag_summary: list[dict[str, Any]] = []
    raw_tag_summary = _field(_field(raw, 11), 1, [])
    if isinstance(raw_tag_summary, list):
        for entry in raw_tag_summary:
            if not isinstance(entry, list) or len(entry) < 2:
                continue
            try:
                enc_t = float(entry[0])
                tag_idx = int(entry[1])
                t_sec = round((enc_t / 32767.0) * duration_sec, 2) if duration_sec > 0 else 0.0
                tag_summary.append(
                    {
                        "time_seconds": t_sec,
                        "tag": AUDIO_TAG_ENUM.get(tag_idx, f"TAG_{tag_idx}"),
                        "tag_id": tag_idx,
                    }
                )
            except (ValueError, TypeError):
                continue

    return {
        "recording_id": rec_id,
        "share_id": share_id,
        "url": f"https://recorder.google.com/{share_id}" if share_id else "",
        "title": title,
        "created_at": created["iso_utc"],
        "created_epoch": created["epoch_seconds"],
        "duration_seconds": duration_sec,
        "duration_display": format_duration(duration_sec),
        "location": location,
        "share_state": share_state,
        "share_state_code": share_state_int,
        "speakers": {str(k): v for k, v in speakers.items()},
        "labels": labels,
        "is_favorite": "favorite" in {lbl.lower() for lbl in labels},
        "audio_tag_summary": tag_summary,
    }


def parse_recording_list_response(raw: Any) -> dict[str, Any]:
    items_raw = _field(raw, 1, [])
    has_more = bool(_field(raw, 2, False))
    recordings: list[dict[str, Any]] = []
    if isinstance(items_raw, list):
        for item in items_raw:
            if isinstance(item, list):
                recordings.append(parse_recording_metadata(item))
    next_cursor = recordings[-1]["created_epoch"] if recordings else None
    return {
        "recordings": recordings,
        "has_more": has_more,
        "next_cursor_epoch": next_cursor,
    }


def parse_recording_info_response(raw: Any) -> dict[str, Any]:
    meta = parse_recording_metadata(_field(raw, 1, []))
    editable = bool(_field(raw, 2, False))
    audio_url = str(_field(raw, 4, "") or "")
    return {
        **meta,
        "editable": editable,
        "audio_url": audio_url,
    }


def parse_transcription_response(
    raw: Any,
    *,
    speakers: dict[int | str, str] | None = None,
) -> dict[str, Any]:
    """Decode `GetTranscription` JSPB into words, speaker turns, and full text."""
    speaker_map: dict[int, str] = {}
    if speakers:
        for k, v in speakers.items():
            try:
                speaker_map[int(k)] = str(v)
            except (ValueError, TypeError):
                continue

    paragraphs_raw = _field(raw, 1, [])
    words: list[dict[str, Any]] = []
    turns: list[dict[str, Any]] = []
    languages: list[str] = []

    current_turn: dict[str, Any] | None = None

    def _flush_turn() -> None:
        nonlocal current_turn
        if current_turn and current_turn["text"].strip():
            current_turn["text"] = " ".join(current_turn["text"].split())
            turns.append(current_turn)
        current_turn = None

    if isinstance(paragraphs_raw, list):
        for para in paragraphs_raw:
            if not isinstance(para, list):
                continue
            lang = str(_field(para, 3, "en-US") or "en-US")
            if lang not in languages:
                languages.append(lang)
            tokens_raw = _field(para, 1, [])
            if not isinstance(tokens_raw, list):
                continue
            for idx_in_para, tok in enumerate(tokens_raw):
                if not isinstance(tok, list):
                    continue
                raw_word = str(_field(tok, 1, "") or "")
                display_word = str(_field(tok, 2, raw_word) or raw_word)
                try:
                    start_ms = int(_field(tok, 3, 0))
                except (ValueError, TypeError):
                    start_ms = 0
                try:
                    end_ms = int(_field(tok, 4, start_ms))
                except (ValueError, TypeError):
                    end_ms = start_ms

                legacy_change = bool(_field(tok, 5, False))
                legacy_sid = _field(tok, 6)
                spk_meta = _field(tok, 7)
                if isinstance(spk_meta, list) and spk_meta:
                    is_change = bool(_field(spk_meta, 1, legacy_change))
                    sid_raw = _field(spk_meta, 2, legacy_sid)
                else:
                    is_change = legacy_change
                    sid_raw = legacy_sid

                try:
                    speaker_id = int(sid_raw) if sid_raw is not None else 0
                except (ValueError, TypeError):
                    speaker_id = 0

                speaker_name = (
                    str(speaker_map.get(speaker_id) or "").strip()
                    or (f"Speaker {speaker_id}" if speaker_id > 0 else "Speaker 1")
                )

                starts_paragraph = display_word.startswith("\n") or (idx_in_para == 0 and current_turn is not None)
                clean_display = display_word.lstrip("\n").strip()

                word_entry = {
                    "index": len(words),
                    "word": clean_display,
                    "raw": raw_word,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "speaker_id": speaker_id,
                    "speaker": speaker_name,
                    "speaker_change": is_change,
                }
                words.append(word_entry)

                if not clean_display:
                    continue

                need_new_turn = (
                    current_turn is None
                    or is_change
                    or starts_paragraph
                    or current_turn["speaker_id"] != speaker_id
                )
                if need_new_turn:
                    _flush_turn()
                    current_turn = {
                        "turn_index": len(turns),
                        "speaker_id": speaker_id,
                        "speaker": speaker_name,
                        "start_ms": start_ms,
                        "end_ms": end_ms,
                        "start_display": format_timestamp_ms(start_ms),
                        "end_display": format_timestamp_ms(end_ms),
                        "text": clean_display,
                        "word_start_index": word_entry["index"],
                        "word_end_index": word_entry["index"],
                    }
                else:
                    current_turn["text"] += " " + clean_display
                    current_turn["end_ms"] = max(current_turn["end_ms"], end_ms)
                    current_turn["end_display"] = format_timestamp_ms(current_turn["end_ms"])
                    current_turn["word_end_index"] = word_entry["index"]

    _flush_turn()
    full_text = "\n\n".join(f"[{t['speaker']}] {t['text']}" for t in turns)
    plain_text = " ".join(t["text"] for t in turns)

    return {
        "languages": languages or ["en-US"],
        "word_count": len(words),
        "turn_count": len(turns),
        "turns": turns,
        "words": words,
        "text": full_text,
        "plain_text": plain_text,
    }


def format_transcript(parsed: dict[str, Any], fmt: str = "markdown", *, title: str = "") -> str:
    """Render a parsed transcript dict into `text`, `markdown`, `srt`, or `vtt`."""
    turns: list[dict[str, Any]] = parsed.get("turns", [])
    fmt_low = fmt.strip().lower()
    if fmt_low == "text":
        lines = []
        for t in turns:
            lines.append(f"[{t['speaker']}] ({t['start_display']} - {t['end_display']})")
            lines.append(t["text"])
            lines.append("")
        return "\n".join(lines).strip() + ("\n" if lines else "")
    if fmt_low == "markdown":
        lines = [f"# {title or 'Recording Transcript'}", ""]
        for t in turns:
            lines.append(f"**{t['speaker']}** `[{t['start_display']} - {t['end_display']}]`")
            lines.append(t["text"])
            lines.append("")
        return "\n".join(lines).strip() + "\n"
    if fmt_low == "srt":
        blocks = []
        for idx, t in enumerate(turns, 1):
            start = format_timestamp_ms(t["start_ms"], srt=True)
            end = format_timestamp_ms(max(t["end_ms"], t["start_ms"] + 500), srt=True)
            blocks.append(f"{idx}\n{start} --> {end}\n{t['speaker']}: {t['text']}\n")
        return "\n".join(blocks)
    if fmt_low == "vtt":
        blocks = ["WEBVTT", ""]
        for t in turns:
            start = format_timestamp_ms(t["start_ms"], srt=False)
            end = format_timestamp_ms(max(t["end_ms"], t["start_ms"] + 500), srt=False)
            blocks.append(f"{start} --> {end}\n<v {t['speaker']}>{t['text']}\n")
        return "\n".join(blocks)
    raise ValueError(f"Unsupported transcript format {fmt!r}. Use text, markdown, srt, vtt, or structured.")


def parse_audio_tags_response(raw: Any) -> list[dict[str, Any]]:
    tags_raw = _field(raw, 1, [])
    events: list[dict[str, Any]] = []
    if not isinstance(tags_raw, list):
        return events
    for item in tags_raw:
        if not isinstance(item, list):
            continue
        try:
            tag_id = int(_field(item, 1, 0))
            start_ms = int(_field(item, 2, 0))
            val3 = _field(item, 3, 0)
            events.append(
                {
                    "tag_id": tag_id,
                    "tag": AUDIO_TAG_ENUM.get(tag_id, f"TAG_{tag_id}"),
                    "start_ms": start_ms,
                    "start_display": format_timestamp_ms(start_ms),
                    "duration_or_score": val3,
                }
            )
        except (ValueError, TypeError):
            continue
    return events


def parse_waveform_response(raw: Any) -> list[float]:
    peaks = _field(raw, 1, [])
    if not isinstance(peaks, list):
        return []
    out: list[float] = []
    for p in peaks:
        try:
            out.append(float(p))
        except (ValueError, TypeError):
            continue
    return out


def parse_labels_response(raw: Any) -> list[dict[str, Any]]:
    labels_raw = _field(raw, 1, [])
    out: list[dict[str, Any]] = []
    if not isinstance(labels_raw, list):
        return out
    for item in labels_raw:
        if not isinstance(item, list):
            continue
        out.append(
            {
                "id": str(_field(item, 1, "") or ""),
                "name": str(_field(item, 2, "") or ""),
                "count": int(_field(item, 3, 0) or 0),
            }
        )
    return out


def parse_search_hits(raw_hits: Any) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    if not isinstance(raw_hits, list):
        return hits
    for item in raw_hits:
        if not isinstance(item, list):
            continue
        try:
            start_ms = int(_field(item, 3, 0))
            end_ms = int(_field(item, 4, start_ms))
            hits.append(
                {
                    "recording_id": str(_field(item, 1, "") or ""),
                    "match_type": int(_field(item, 2, 0)),
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "start_display": format_timestamp_ms(start_ms),
                    "end_display": format_timestamp_ms(end_ms),
                    "start_char": _field(item, 5),
                    "end_char": _field(item, 6),
                }
            )
        except (ValueError, TypeError):
            continue
    return hits


def parse_search_response(raw: Any) -> dict[str, Any]:
    hits = parse_search_hits(_field(raw, 2, []))
    recs_raw = _field(raw, 3, [])
    recordings = [parse_recording_metadata(r) for r in recs_raw if isinstance(r, list)] if isinstance(recs_raw, list) else []
    next_token = _field(raw, 5)
    return {
        "hits": hits,
        "recordings": recordings,
        "next_page_token": str(next_token) if next_token else None,
    }


def parse_single_search_response(raw: Any) -> list[dict[str, Any]]:
    return parse_search_hits(_field(raw, 2, []))
