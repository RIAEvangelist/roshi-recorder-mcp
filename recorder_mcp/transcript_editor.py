"""Multi-version transcript loading, court-style rendering, and synchronized editing.

When a user edits a turn, runs Find & Replace, or renames a speaker from the
Sanctuary Dashboard (or MCP/CLI), every version of that recording's transcript is
updated in lockstep:
1. Vault `transcript.json` (preserving `raw_text` & appending `correction_history`)
2. Vault exports: `transcript.txt`, `transcript.md`, `transcript.srt`, `transcript.vtt`,
   `transcript_COURT.txt`, `transcript_COURT.md`
3. Vault SQLite `recordings` + `recordings_fts` FTS5 search index
4. Linked `roshi-transcription-mcp` job folder (when `transcription_job_dir` exists):
   updates `turns.json` & `speaker_map.json` and runs `roshi-transcription-mcp render`
   so `_COURT.pdf`, `_COURT.docx`, `_COURT.md`, `_COURT.txt`, `_TIMESTAMPED.md`, and `.srt`
   all stay 100% synchronized.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import textwrap
from pathlib import Path
from typing import Any

from .jspb import format_duration, format_timestamp_ms, format_transcript
from .policy import PrivacyPolicy
from .sync import detect_transcription_mcp
from .vault import RecordingsVault


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _format_court_speaker_heading(speaker: str) -> str:
    clean = " ".join(str(speaker or "SPEAKER").strip().split()).upper()
    if not clean.endswith(":"):
        clean += ":"
    return clean


def render_court_transcript_pages(
    turns: list[dict[str, Any]],
    *,
    title: str = "AUDIO RECORDING TRANSCRIPT",
    created_at: str = "",
    duration_display: str = "",
    account: str = "",
    lines_per_page: int = 25,
    max_width: int = 58,
) -> dict[str, Any]:
    """Render authentic numbered-line court-reporter pages directly from structured turns."""
    lpp = max(20, min(32, int(lines_per_page or 25)))
    body_entries: list[dict[str, Any]] = []

    for idx, turn in enumerate(turns):
        spk = _format_court_speaker_heading(str(turn.get("speaker") or "SPEAKER"))
        txt = " ".join(str(turn.get("text") or "").split())
        if not txt:
            continue
        first_prefix = f"          {spk}  "
        wrapped = textwrap.wrap(
            txt,
            width=max_width,
            initial_indent=first_prefix,
            subsequent_indent="",
            break_long_words=False,
            break_on_hyphens=False,
        )
        if not wrapped:
            wrapped = [first_prefix + txt]
        s_ms = int(turn.get("start_ms") or 0)
        e_ms = int(turn.get("end_ms") or s_ms)
        t_idx = int(turn.get("turn_index") if turn.get("turn_index") is not None else idx)
        for line_pos, line_text in enumerate(wrapped):
            body_entries.append(
                {
                    "text": line_text,
                    "turn_index": t_idx,
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                    "is_first_line_of_turn": line_pos == 0,
                }
            )
        body_entries.append(
            {
                "text": "",
                "turn_index": None,
                "start_ms": None,
                "end_ms": None,
                "is_first_line_of_turn": False,
            }
        )

    while body_entries and body_entries[-1]["text"] == "":
        body_entries.pop()

    pages: list[dict[str, Any]] = []
    if not body_entries:
        body_entries = [
            {
                "text": "          (No spoken transcript turns recorded.)",
                "turn_index": None,
                "start_ms": None,
                "end_ms": None,
                "is_first_line_of_turn": False,
            }
        ]

    for page_idx in range(0, len(body_entries), lpp):
        chunk = body_entries[page_idx : page_idx + lpp]
        numbered_text = [f"{i + 1:2d}  {entry['text']}" for i, entry in enumerate(chunk)]
        structured_lines = [
            {
                "line_number": i + 1,
                "text": entry["text"],
                "turn_index": entry["turn_index"],
                "start_ms": entry["start_ms"],
                "end_ms": entry["end_ms"],
                "is_first_line_of_turn": entry["is_first_line_of_turn"],
            }
            for i, entry in enumerate(chunk)
        ]
        pages.append(
            {
                "page_number": (page_idx // lpp) + 1,
                "lines": structured_lines,
                "text": "\n".join(numbered_text),
            }
        )

    header_block = [
        "=" * 66,
        f"  TRANSCRIPT — {title.upper()[:52]}",
        f"  DATE: {created_at or 'Unknown'}   DURATION: {duration_display or '00:00'}   SOURCE: {account or 'local'}",
        "=" * 66,
        "",
    ]
    full_txt_parts = ["\n".join(header_block)]
    for p in pages:
        full_txt_parts.append(f"--- PAGE {p['page_number']} ---\n{p['text']}\n")
    full_txt = "\n".join(full_txt_parts).strip() + "\n"

    md_parts = [
        f"# {title} — Court-Style Transcript",
        "",
        f"> **Transcript** · Date: `{created_at or 'Unknown'}` · Duration: `{duration_display or '00:00'}`",
        "",
    ]
    for p in pages:
        md_parts.append(f"## Page {p['page_number']}")
        md_parts.append("```text")
        md_parts.append(p["text"])
        md_parts.append("```")
        md_parts.append("")
    full_md = "\n".join(md_parts)

    return {
        "lines_per_page": lpp,
        "page_count": len(pages),
        "pages": pages,
        "text": full_txt,
        "markdown": full_md,
    }


def discover_export_files(raw_row: dict[str, Any]) -> dict[str, str]:
    """Return map of export kind -> existing local file path across vault & linked transcription job."""
    found: dict[str, str] = {}
    t_dir = Path(raw_row["transcript_dir"]) if raw_row.get("transcript_dir") else None
    if t_dir and t_dir.is_dir():
        mapping = {
            "txt": t_dir / "transcript.txt",
            "md": t_dir / "transcript.md",
            "srt": t_dir / "transcript.srt",
            "vtt": t_dir / "transcript.vtt",
            "court_txt": t_dir / "transcript_COURT.txt",
            "court_md": t_dir / "transcript_COURT.md",
            "json": t_dir / "transcript.json",
        }
        for k, p in mapping.items():
            if p.is_file():
                found[k] = str(p)

    job_dir = Path(raw_row["transcription_job_dir"]) if raw_row.get("transcription_job_dir") else None
    if job_dir and job_dir.is_dir():
        out_dir = job_dir / "output"
        search_dirs = [out_dir, job_dir] if out_dir.is_dir() else [job_dir]
        for sdir in search_dirs:
            for item in sorted(sdir.iterdir()):
                if not item.is_file():
                    continue
                name_up = item.name.upper()
                if name_up.endswith("_COURT.PDF") and "pdf" not in found:
                    found["pdf"] = str(item)
                elif name_up.endswith("_COURT.DOCX") and "docx" not in found:
                    found["docx"] = str(item)
                elif name_up.endswith("_COURT.TXT"):
                    found["court_txt"] = str(item)
                elif name_up.endswith("_COURT.MD"):
                    found["court_md"] = str(item)
                elif name_up.endswith("_TIMESTAMPED.MD") and "timestamped_md" not in found:
                    found["timestamped_md"] = str(item)
                elif name_up.endswith(".SRT") and "srt" not in found:
                    found["srt"] = str(item)
    return found


def _load_normalized_transcript(vault: RecordingsVault, raw_row: dict[str, Any]) -> dict[str, Any]:
    """Load structured transcript from vault `transcript.json` (or linked job `turns.json`)."""
    rid = raw_row["recording_id"]
    loaded = vault.load_transcript(rid)
    if isinstance(loaded, dict) and isinstance(loaded.get("turns"), list):
        speakers_map: dict[str, str] = {}
        raw_sp = raw_row.get("speakers_json")
        if isinstance(raw_sp, str) and raw_sp.strip():
            try:
                parsed_sp = json.loads(raw_sp)
                if isinstance(parsed_sp, dict):
                    speakers_map = {str(k): str(v).strip() for k, v in parsed_sp.items() if str(v or "").strip()}
            except Exception:
                pass
        elif isinstance(raw_row.get("speakers"), dict):
            speakers_map = {str(k): str(v).strip() for k, v in raw_row["speakers"].items() if str(v or "").strip()}

        turns = []
        for idx, t in enumerate(loaded["turns"]):
            if not isinstance(t, dict):
                continue
            nt = dict(t)
            nt.setdefault("turn_index", idx)
            nt.setdefault("turn_id", f"T{idx + 1:04d}")
            sid = int(nt.get("speaker_id") or 1)
            nt["speaker_id"] = sid
            sp_raw = str(nt.get("speaker") or "").strip()
            if not sp_raw or sp_raw.lower() == "speaker":
                nt["speaker"] = speakers_map.get(str(sid)) or f"Speaker {sid}"
            nt.setdefault("raw_text", nt.get("text", ""))
            nt.setdefault("correction_history", [])
            nt.setdefault("start_ms", 0)
            nt.setdefault("end_ms", nt["start_ms"])
            nt["start_display"] = nt.get("start_display") or format_timestamp_ms(nt["start_ms"])
            nt["end_display"] = nt.get("end_display") or format_timestamp_ms(nt["end_ms"])
            turns.append(nt)
        out = dict(loaded)
        out["turns"] = turns
        out["turn_count"] = len(turns)
        return out

    # Fallback: try linked transcription_job_dir/turns.json
    job_dir = Path(raw_row["transcription_job_dir"]) if raw_row.get("transcription_job_dir") else None
    if job_dir and (job_dir / "turns.json").is_file():
        from .sync import _load_roshi_transcription_job_as_vault_transcript

        parsed, _ = _load_roshi_transcription_job_as_vault_transcript(job_dir)
        if parsed:
            return parsed

    # Minimal fallback from plain transcript_text in SQLite
    txt = str(raw_row.get("transcript_text") or "").strip()
    if txt:
        dur_ms = int(round(float(raw_row.get("duration_seconds") or 0.0) * 1000))
        return {
            "languages": ["en-US"],
            "word_count": len(txt.split()),
            "turn_count": 1,
            "turns": [
                {
                    "turn_index": 0,
                    "turn_id": "T0001",
                    "speaker_id": 1,
                    "speaker": "Speaker 1",
                    "start_ms": 0,
                    "end_ms": dur_ms,
                    "start_display": "00:00:00.000",
                    "end_display": format_timestamp_ms(dur_ms),
                    "text": txt,
                    "raw_text": txt,
                    "correction_history": [],
                }
            ],
            "words": [],
            "text": txt,
            "plain_text": txt,
        }

    return {
        "languages": ["en-US"],
        "word_count": 0,
        "turn_count": 0,
        "turns": [],
        "words": [],
        "text": "",
        "plain_text": "",
    }


def load_recording_studio_payload(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
) -> dict[str, Any]:
    """Build complete Studio workbench payload (metadata, turns, court transcript, exports)."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    transcript = _load_normalized_transcript(vault, raw)
    red_turns: list[dict[str, Any]] = []
    speakers_seen: list[str] = []
    for t in transcript.get("turns", []):
        ct = dict(t)
        fallback_sp = f"Speaker {int(ct.get('speaker_id') or 1)}"
        raw_sp_val = str(ct.get("speaker") or "").strip()
        ct["speaker"] = policy.redact_text(raw_sp_val if (raw_sp_val and raw_sp_val.lower() != "speaker") else fallback_sp)
        ct["text"] = policy.redact_text(str(ct.get("text") or ""))
        if ct["speaker"] and ct["speaker"] not in speakers_seen:
            speakers_seen.append(ct["speaker"])
        red_turns.append(ct)

    # Also pass redacted word-level timestamps if present for exact highlight-to-listen
    red_words: list[dict[str, Any]] = []
    for w in transcript.get("words", []) or []:
        if not isinstance(w, dict):
            continue
        cw = dict(w)
        cw["word"] = policy.redact_text(str(cw.get("word") or ""))
        red_words.append(cw)

    exports = discover_export_files(raw)
    court_generated = render_court_transcript_pages(
        red_turns,
        title=pub["title"],
        created_at=pub["created_at"],
        duration_display=pub["duration_display"],
        account=pub["account"],
    )

    # Prefer linked job's authentic court text file when present & redaction isn't altering it
    court_file_text = ""
    if exports.get("court_txt") and Path(exports["court_txt"]).is_file():
        try:
            court_file_text = policy.redact_text(Path(exports["court_txt"]).read_text(encoding="utf-8", errors="replace"))
        except Exception:
            court_file_text = ""

    has_audio = bool(raw.get("audio_path") and Path(raw["audio_path"]).is_file())
    audio_url = f"/api/v1/vault/audio/{pub['recording_id']}" if has_audio else ""

    export_labels = [
        ("pdf", "Court PDF", "application/pdf"),
        ("docx", "Court DOCX", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("court_txt", "Court TXT", "text/plain; charset=utf-8"),
        ("court_md", "Court MD", "text/markdown; charset=utf-8"),
        ("timestamped_md", "Timestamped MD", "text/markdown; charset=utf-8"),
        ("md", "Markdown", "text/markdown; charset=utf-8"),
        ("txt", "Plain Text", "text/plain; charset=utf-8"),
        ("srt", "SRT Subtitles", "text/plain; charset=utf-8"),
        ("vtt", "WebVTT", "text/vtt; charset=utf-8"),
        ("json", "JSON", "application/json; charset=utf-8"),
    ]
    export_items: list[dict[str, Any]] = []
    for kind, label, mime in export_labels:
        epath_str = exports.get(kind)
        if not epath_str:
            continue
        epath = Path(epath_str)
        if not epath.is_file():
            continue
        try:
            sz = epath.stat().st_size
        except OSError:
            sz = 0
        export_items.append(
            {
                "kind": kind,
                "label": label,
                "filename": epath.name,
                "size_bytes": sz,
                "mime": mime,
                "url": f"/api/v1/vault/export/{pub['recording_id']}/{kind}",
            }
        )

    correction_count = 0
    for ct in red_turns:
        hist = ct.get("correction_history") or []
        ct["edited"] = bool(hist)
        correction_count += len(hist)

    dismissed_q = set(transcript.get("dismissed_questions") or [])
    v_questions = build_verification_questions(red_turns, speakers_seen, dismissed_ids=dismissed_q)

    return {
        "status": "ok",
        "recording": pub,
        "has_audio": has_audio,
        "audio_url": audio_url,
        "audio_stream_url": audio_url,
        "speakers": speakers_seen,
        "speakers_list": speakers_seen,
        "turns": red_turns,
        "verification_questions": v_questions,
        "turn_count": len(red_turns),
        "word_count": len(red_words) or int(transcript.get("word_count", 0)),
        "edited_at": str(transcript.get("edited_at") or ""),
        "correction_count": correction_count,
        "transcript": {
            "source_engine": transcript.get("source_engine", raw.get("source", "google_recorder")),
            "languages": transcript.get("languages", ["en-US"]),
            "word_count": transcript.get("word_count", 0),
            "turn_count": len(red_turns),
            "edited_at": str(transcript.get("edited_at") or ""),
        },
        "court": {
            "has_job_court_files": bool(exports.get("pdf") or exports.get("docx")),
            "lines_per_page": court_generated["lines_per_page"],
            "page_count": court_generated["page_count"],
            "pages": court_generated["pages"],
        },
        "exports": export_items,
        "exports_map": {item["kind"]: item["url"] for item in export_items},
    }


def _sync_linked_transcription_job(
    job_dir: Path,
    turns: list[dict[str, Any]],
    *,
    speaker_renames: dict[str, str] | None = None,
    re_render: bool = True,
) -> dict[str, Any]:
    """Propagate edits into a linked `roshi-transcription-mcp` job and re-render PDF/DOCX/MD/TXT/SRT."""
    result: dict[str, Any] = {
        "job_dir": str(job_dir),
        "turns_json_updated": False,
        "speaker_map_updated": False,
        "rendered_formats": [],
        "render_error": "",
    }
    if not job_dir.is_dir():
        return result

    turns_path = job_dir / "turns.json"
    if turns_path.is_file():
        job_turns = json.loads(turns_path.read_text(encoding="utf-8"))
        if isinstance(job_turns, list):
            by_id = {str(t.get("turn_id") or ""): t for t in turns if t.get("turn_id")}
            for idx, jt in enumerate(job_turns):
                if not isinstance(jt, dict):
                    continue
                tid = str(jt.get("turn_id") or "")
                matched = by_id.get(tid) or (turns[idx] if idx < len(turns) else None)
                if not matched:
                    continue
                new_text = str(matched.get("text") or "").strip()
                new_spk = str(matched.get("speaker") or "").strip()
                if "raw_text" not in jt:
                    jt["raw_text"] = jt.get("text", "")
                if new_text and jt.get("text") != new_text:
                    jt["text"] = new_text
                    jt["word_count"] = len(new_text.split())
                if new_spk:
                    jt["speaker_override"] = new_spk
                if matched.get("correction_history"):
                    jt["correction_history"] = matched["correction_history"]
            tmp = turns_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(job_turns, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, turns_path)
            result["turns_json_updated"] = True

    smap_path = job_dir / "speaker_map.json"
    if speaker_renames and smap_path.is_file():
        try:
            smap = json.loads(smap_path.read_text(encoding="utf-8"))
            if isinstance(smap, dict):
                changed = False
                for _cid, info in smap.items():
                    if not isinstance(info, dict):
                        continue
                    cur_names = {
                        str(info.get("name") or "").strip().lower(),
                        str(info.get("court_label") or "").strip().lower(),
                    }
                    for old_s, new_s in speaker_renames.items():
                        if old_s.strip().lower() in cur_names:
                            info["name"] = new_s
                            info["court_label"] = new_s.upper()
                            info["confidence"] = "confirmed"
                            info["source"] = "manual_user"
                            changed = True
                if changed:
                    tmp = smap_path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(smap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    os.replace(tmp, smap_path)
                    result["speaker_map_updated"] = True
        except Exception:
            pass

    if re_render and result["turns_json_updated"]:
        bridge = detect_transcription_mcp()
        if bridge.get("installed"):
            cmd = list(bridge["command"]) + [
                "render",
                str(job_dir),
                "--formats",
                "pdf",
                "docx",
                "md",
                "txt",
                "timestamped_md",
                "srt",
            ]
            env = dict(os.environ)
            if bridge.get("pythonpath"):
                existing_pp = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = bridge["pythonpath"] + (os.pathsep + existing_pp if existing_pp else "")
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=180, check=False)
                if proc.returncode == 0:
                    result["rendered_formats"] = ["pdf", "docx", "md", "txt", "timestamped_md", "srt"]
                else:
                    result["render_error"] = (proc.stderr or proc.stdout or f"exit {proc.returncode}")[:300]
            except Exception as exc:
                result["render_error"] = str(exc)[:300]

    return result


def edit_and_sync_transcript(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    turn_edits: list[dict[str, Any]] | None = None,
    find_text: str | None = None,
    replace_text: str | None = None,
    case_sensitive: bool = False,
    whole_word: bool = False,
    rename_speaker_from: str | None = None,
    rename_speaker_to: str | None = None,
    reason: str = "Dashboard transcript edit",
    re_render_job: bool = True,
) -> dict[str, Any]:
    """Apply transcript edits non-destructively and sync ALL transcript versions + FTS5 + linked court job."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    policy.ensure_recording_allowed(
        account=pub["account"],
        recording_id=pub["recording_id"],
        title=pub["title"],
        labels=pub["labels"] + pub["local_tags"],
        is_mutation=True,
    )

    transcript = _load_normalized_transcript(vault, raw)
    turns: list[dict[str, Any]] = transcript.get("turns", [])
    if not turns:
        raise ValueError("This recording has no editable transcript turns yet.")

    now = _utc_now_iso()
    edits_applied = 0
    speaker_renames: dict[str, str] = {}

    # 1. Targeted turn edits
    for edit in turn_edits or []:
        if not isinstance(edit, dict):
            continue
        target_idx = edit.get("turn_index")
        target_id = str(edit.get("turn_id") or "").strip()
        matched: dict[str, Any] | None = None
        for t in turns:
            if target_id and str(t.get("turn_id") or "") == target_id:
                matched = t
                break
            if target_idx is not None and int(t.get("turn_index", -1)) == int(target_idx):
                matched = t
                break
        if not matched:
            continue
        changed = False
        prev_text = str(matched.get("text") or "")
        prev_spk = str(matched.get("speaker") or "")
        new_text = edit.get("text")
        new_spk = edit.get("speaker")
        if new_text is not None and str(new_text).strip() != prev_text:
            matched.setdefault("raw_text", prev_text)
            matched["text"] = str(new_text).strip()
            changed = True
        if new_spk is not None and str(new_spk).strip() and str(new_spk).strip() != prev_spk:
            matched["speaker"] = str(new_spk).strip()
            changed = True
        if changed:
            hist = matched.setdefault("correction_history", [])
            hist.append(
                {
                    "at": now,
                    "previous_text": prev_text,
                    "new_text": matched["text"],
                    "previous_speaker": prev_spk,
                    "new_speaker": matched["speaker"],
                    "reason": reason,
                }
            )
            edits_applied += 1

    # 2. Global Find & Replace
    if find_text:
        pattern = re.escape(find_text)
        if whole_word:
            pattern = rf"\b{pattern}\b"
        flags = 0 if case_sensitive else re.IGNORECASE
        rx = re.compile(pattern, flags)
        repl = "" if replace_text is None else str(replace_text)
        for t in turns:
            prev_text = str(t.get("text") or "")
            updated_text = rx.sub(lambda _m: repl, prev_text)
            if updated_text != prev_text:
                t.setdefault("raw_text", prev_text)
                t["text"] = updated_text
                t.setdefault("correction_history", []).append(
                    {
                        "at": now,
                        "previous_text": prev_text,
                        "new_text": updated_text,
                        "reason": f"Find/Replace '{find_text}' -> '{repl}'",
                    }
                )
                edits_applied += 1

    # 3. Rename Speaker across all matching turns
    if rename_speaker_from and rename_speaker_to:
        src_low = rename_speaker_from.strip().lower()
        dst_clean = rename_speaker_to.strip()
        if src_low and dst_clean:
            speaker_renames[rename_speaker_from.strip()] = dst_clean
            for t in turns:
                cur_spk = str(t.get("speaker") or "").strip()
                if cur_spk.lower() == src_low:
                    t["speaker"] = dst_clean
                    t.setdefault("correction_history", []).append(
                        {
                            "at": now,
                            "previous_speaker": cur_spk,
                            "new_speaker": dst_clean,
                            "reason": f"Rename speaker '{cur_spk}' -> '{dst_clean}'",
                        }
                    )
                    edits_applied += 1

    if edits_applied == 0:
        return {
            "status": "no_changes",
            "recording_id": pub["recording_id"],
            "edits_applied": 0,
            "synced_files": [],
        }

    # Recompute text, plain_text, word_count, and speakers map
    speakers_map: dict[str, str] = {}
    for t in turns:
        sid = str(t.get("speaker_id") or (len(speakers_map) + 1))
        t["speaker_id"] = int(sid) if sid.isdigit() else 1
        speakers_map[str(t["speaker_id"])] = str(t.get("speaker") or f"Speaker {sid}")

    transcript["turns"] = turns
    transcript["turn_count"] = len(turns)
    transcript["text"] = "\n\n".join(f"[{t['speaker']}] {t['text']}" for t in turns)
    transcript["plain_text"] = " ".join(t["text"] for t in turns)
    transcript["word_count"] = len(transcript["plain_text"].split())
    transcript["edited_at"] = now

    # Persist to Vault (updates transcript.json, .txt, .md, .srt, SQLite + FTS5!)
    updated_pub = vault.upsert_recording(
        {"recording_id": raw["recording_id"], "speakers": speakers_map},
        account=raw["account"],
        source=raw["source"],
        transcript=transcript,
    )

    # Also write .vtt and vault Court-Style renders (.txt & .md)
    folder = Path(updated_pub["transcript_dir"])
    vtt_path = folder / "transcript.vtt"
    vtt_path.write_text(format_transcript(transcript, "vtt", title=updated_pub["title"]), encoding="utf-8")

    court_obj = render_court_transcript_pages(
        turns,
        title=updated_pub["title"],
        created_at=updated_pub["created_at"],
        duration_display=updated_pub["duration_display"],
        account=updated_pub["account"],
    )
    court_txt_path = folder / "transcript_COURT.txt"
    court_md_path = folder / "transcript_COURT.md"
    court_txt_path.write_text(court_obj["text"], encoding="utf-8")
    court_md_path.write_text(court_obj["markdown"], encoding="utf-8")

    synced_files = [
        "vault.db (SQLite FTS5)",
        "transcript.json",
        "transcript.txt",
        "transcript.md",
        "transcript.srt",
        "transcript.vtt",
        "transcript_COURT.txt",
        "transcript_COURT.md",
    ]

    # Sync linked roshi-transcription-mcp job (turns.json, speaker_map.json, PDF, DOCX, MD, TXT, SRT!)
    job_sync: dict[str, Any] | None = None
    if raw.get("transcription_job_dir"):
        job_sync = _sync_linked_transcription_job(
            Path(raw["transcription_job_dir"]),
            turns,
            speaker_renames=speaker_renames or None,
            re_render=re_render_job,
        )
        if job_sync.get("turns_json_updated"):
            synced_files.append("job/turns.json")
        if job_sync.get("speaker_map_updated"):
            synced_files.append("job/speaker_map.json")
        for fmt in job_sync.get("rendered_formats", []):
            synced_files.append(f"job/output/* ({fmt.upper()})")

    return {
        "status": "synced",
        "recording_id": pub["recording_id"],
        "edits_applied": edits_applied,
        "synced_files": synced_files,
        "job_sync": job_sync,
        "studio": load_recording_studio_payload(vault, policy, pub["recording_id"]),
    }


SPEAKER_INFERENCE_SYSTEM_PROMPT = (
    "You are an objective forensic & conversational speaker-identification analyst inside Roshi's Recorder MCP. "
    "Always do your best to infer the name, title/role, or both for every speaker cluster based on full context: "
    "spoken self-introductions (including single-word intros like 'Hi, I'm Brandon' or 'Thank you for calling X, this is Sarah'), "
    "greetings and direct-address reply pairing across nearby turns, "
    "legal/courtroom/police/medical/counseling/family/customer-service role cues, recording title/account metadata, and confirmed speakers. "
    "CRITICAL DIRECTIONALITY RULE: When cluster X greets or addresses someone by name (e.g. X says 'Hey Isaac, how are you?'), "
    "that name ('Isaac') belongs to the OTHER cluster replying to X — NEVER to cluster X itself! "
    "CRITICAL PARTY-ROLE RULE: NEVER guess whether a named person in a legal recording is 'Petitioner' or 'Respondent' unless explicitly stated for that person; leave as their name so the user can confirm via Verification Questions. "
    "Never leave a speaker as generic 'Speaker' / 'Speaker 1' when context supports an honest inferred name, title/role, or both. "
    "Never fabricate a proper name not grounded in speech, direct address, or metadata/roster; when only a role/title is supported, use that title/role."
)

_GENERIC_SPEAKER_RE = re.compile(
    r"^(speaker(\s*\d+)?|d\d+|unknown(\s*speaker)?|unidentified(\s*speaker)?|caller(\s*\d+)?|participant(\s*\d+)?)$",
    re.IGNORECASE,
)


def _is_generic_speaker(label: str | None) -> bool:
    s = str(label or "").strip()
    if not s:
        return True
    if _GENERIC_SPEAKER_RE.match(s):
        return True
    # Also treat stray single-word English contractions (e.g. "I'll") as invalid generic labels
    if re.fullmatch(r"[A-Za-z]+'(?:ll|re|ve|m|d|s|t)", s, re.IGNORECASE):
        return True
    return False


_SELF_INTRO_RE = re.compile(
    r"\b(?:this\s+is|my\s+name\s+is|i'?m|i\s+am)\s+"
    r"((?:Officer|Detective|Sergeant|Sgt\.?|Lieutenant|Lt\.?|Doctor|Dr\.?|Judge|Commissioner|Attorney|Counselor|Mr\.?|Mrs\.?|Ms\.?)\s+[A-Z][a-z]{2,18}(?:\s+[A-Z][a-z'-]{2,18})?|[A-Z][a-z]{2,18}(?:\s+[A-Z][a-z'-]{2,18})?)\b"
)
_DIRECT_ADDR_RE = re.compile(
    r"(?:\b(?:(?:hello|hi|hey)(?:,?\s+(?:hey|hi|there))?|thank\s+you|thanks|listen|sorry|please),?\s+"
    r"((?:Officer|Detective|Sergeant|Sgt\.?|Doctor|Dr\.?|Judge|Mr\.?|Mrs\.?|Ms\.?)\s+[A-Z][a-z'-]{2,18}|[A-Z][a-z'-]{2,18})"
    r"(?=[,!?.\s]|$)"
    r"|,\s+([A-Z][a-z'-]{2,18})[?!](?:\s|$))"
)
_ROLE_CONTEXT_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(court (?:is in|of) recess|this court (?:finds|orders|denies|grants)|on today's calendar|temporary judge)\b", re.I), "Judge / The Court"),
    (re.compile(r"\b(police department|this is dispatch|send an officer|badge number|watch commander|precinct \d+|incident report number)\b", re.I), "Officer / Dispatch"),
    (re.compile(r"\b(my client|opposing counsel|on behalf of my client|retainer agreement|attorney[- ]client)\b", re.I), "Attorney / Counsel"),
    (re.compile(r"\b(thank you for calling|how can i help you|how may i (?:help|assist|direct)|this call (?:is|may be) recorded|pull up your account)\b", re.I), "Representative"),
    (re.compile(r"\b(what is it that you feel like i can do|how are you (?:coping|holding up|feeling)|safety plan|as your (?:counselor|therapist|advocate))\b", re.I), "Advisor / Counselor"),
    (re.compile(r"\b(your prescription|dosage|diagnosis|lab results|your symptoms|medical chart)\b", re.I), "Doctor / Clinician"),
    (re.compile(r"\b(supervised visitation|visitation supervisor|monitoring the visit)\b", re.I), "Visitation Supervisor"),
]
_NON_NAME_WORDS = {
    "the", "and", "that", "this", "what", "when", "where", "there", "here", "sorry", "sure", "okay",
    "fine", "good", "great", "right", "just", "going", "calling", "trying", "looking", "asking",
    "talking", "saying", "working", "waiting", "getting", "having", "making", "doing", "ready",
    "back", "still", "also", "very", "much", "really", "actually", "basically", "obviously",
    "court", "police", "office", "today", "tomorrow", "yesterday", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "january", "february", "march", "april", "june",
    "july", "august", "september", "october", "november", "december", "well", "hey", "hello", "hi",
    "thanks", "thank", "please", "listen", "everyone", "anybody", "someone", "nothing", "everything",
    "better", "worse", "happy", "glad", "afraid", "scared", "tired", "busy", "free", "open",
    "yeah", "yep", "yup", "nope", "nah", "yes", "no", "uh", "um", "uhh", "hmm", "mhm", "huh",
    "wow", "oh", "ah", "man", "dude", "bro", "guy", "guys", "folks", "sir", "maam", "honestly",
    "seriously", "probably", "maybe", "definitely", "absolutely", "exactly", "anyway", "anyways",
    "look", "see", "wait", "hold", "stop", "come", "mean", "like", "because", "since", "before",
    "after", "while", "until", "though", "although", "however", "first", "second", "third", "next",
    "last", "then", "now", "even", "only", "more", "most", "some", "many", "other", "another",
    "every", "each", "both", "either", "neither", "such", "which", "who", "whom", "whose", "why",
    "how", "they", "them", "their", "these", "those", "with", "from", "into", "about", "over",
    "under", "again", "once", "you", "your", "yours", "yourself", "our", "ours", "her", "his", "its",
}


def extract_confirmed_speaker_roster(turns: list[dict[str, Any]], speakers: dict[str, Any] | None = None) -> list[str]:
    """Return distinct non-generic speaker names currently present on a recording."""
    roster: list[str] = []
    seen_low: set[str] = set()
    sources: list[str] = []
    if isinstance(speakers, dict):
        sources.extend(str(v or "").strip() for v in speakers.values())
    for t in turns:
        sources.append(str(t.get("speaker") or "").strip())
    for name in sources:
        if _is_generic_speaker(name):
            continue
        low = name.lower()
        if low not in seen_low:
            seen_low.add(low)
            roster.append(name)
    return roster


def _infer_clusters_via_local_llm(
    turns: list[dict[str, Any]],
    target_cks: list[str],
    *,
    cluster_key_fn: Any,
    known_map: dict[str, str],
    title: str = "",
) -> dict[str, Any]:
    """Ask a running local LLM (via Roshi Environment/Model Manager) to infer speaker labels AND repair obvious turn-level misattributions."""
    if not turns:
        return {"clusters": {}, "turn_fixes": [], "llm_model": None}
    try:
        from .intelligence import _discover_running_local_llm, _extract_llm_json
    except Exception:
        return {"clusters": {}, "turn_fixes": [], "llm_model": None}
    llm = _discover_running_local_llm()
    if not llm:
        return {"clusters": {}, "turn_fixes": [], "llm_model": None}
    import ssl
    import urllib.request

    # Representative sample across opening, middle, and ending turns
    total = len(turns)
    if total <= 150:
        indices = list(range(total))
    else:
        mid_start = max(85, total // 2 - 20)
        indices = (
            list(range(0, 85))
            + list(range(mid_start, min(total - 25, mid_start + 40)))
            + list(range(max(0, total - 25), total))
        )
    lines: list[str] = []
    prev_i = -1
    for i in indices:
        if prev_i >= 0 and i > prev_i + 1:
            lines.append(f"... ({i - prev_i - 1} turns omitted) ...")
        prev_i = i
        t = turns[i]
        ck = cluster_key_fn(t)
        # Only show already-locked manual labels; hide stale auto-guesses so the LLM reasons with zero anchor bias
        locked_sp = known_map.get(ck)
        tag = f"{ck} / {locked_sp}" if locked_sp else ck
        txt = " ".join(str(t.get("text") or "").split())
        if txt:
            lines.append(f"turn={int(t.get('turn_index', i + 1))} [{tag}] {txt[:260]}")

    known_str = ", ".join(f"{k}={v}" for k, v in known_map.items())
    user_prompt = (
        f"Recording title: {title or 'Audio recording'}\n"
        f"Current cluster labels: {known_str or 'None'}\n"
        f"Target clusters to identify/verify: {', '.join(target_cks) if target_cks else 'All'}\n\n"
        "Tasks:\n"
        "1. For each target cluster key, infer the most accurate Name, Title/Role, or Name (Title/Role) from full context.\n"
        "   Never fabricate a proper name not grounded in the transcript or title.\n"
        "2. Check the dialogue turns for OBVIOUS diarization turn-boundary misattributions (for example, if speaker A greets "
        "'Hey Isaac, how are you?' and the immediate reply 'I'm good. How are you?' was accidentally assigned to speaker A instead of Isaac).\n"
        "   Only list high-confidence turn fixes.\n\n"
        "Return ONLY valid JSON with this exact schema:\n"
        '{"reasoning": "2-4 concise sentences tracing who greets whom, who replies, and each speaker\'s actual role", '
        '"clusters": {"<cluster_key>": {"label": "Name or Name (Role)", "evidence": "short quote"}}, '
        '"turn_fixes": [{"turn_index": 2, "speaker": "Exact Speaker Label", "reason": "brief explanation"}]}\n\n'
        "Transcript excerpt:\n" + "\n".join(lines)[:6500]
    )
    ep = llm["endpoint"]
    chat_url = ep if ep.endswith("/chat/completions") else (f"{ep}/v1/chat/completions" if not ep.endswith("/v1") else f"{ep}/chat/completions")
    payload = {
        "model": llm["model"],
        "temperature": 0.1,
        "max_tokens": 1024,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": SPEAKER_INFERENCE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    ctx = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    req = urllib.request.Request(
        chat_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=90.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = str(body["choices"][0]["message"].get("content") or "").strip()
        parsed = _extract_llm_json(content)
        if not isinstance(parsed, dict):
            return {"clusters": {}, "turn_fixes": [], "llm_model": llm.get("display_name")}
        if "clusters" in parsed or "turn_fixes" in parsed:
            return {
                "clusters": parsed.get("clusters") if isinstance(parsed.get("clusters"), dict) else {},
                "turn_fixes": parsed.get("turn_fixes") if isinstance(parsed.get("turn_fixes"), list) else [],
                "llm_model": llm.get("display_name"),
            }
        # Back-compat if LLM returned flat {cluster_key: {label, evidence}}
        return {"clusters": parsed, "turn_fixes": [], "llm_model": llm.get("display_name")}
    except Exception:
        return {"clusters": {}, "turn_fixes": [], "llm_model": llm.get("display_name")}


def _persist_synced_transcript(
    vault: RecordingsVault,
    raw: dict[str, Any],
    transcript: dict[str, Any],
    turns: list[dict[str, Any]],
    speakers_map: dict[str, str],
    *,
    speaker_renames: dict[str, str] | None = None,
    re_render_job: bool = True,
) -> tuple[dict[str, Any], list[str], dict[str, Any] | None]:
    """Write updated turns to Vault (all formats + FTS5) and linked transcription job."""
    transcript["turns"] = turns
    transcript["turn_count"] = len(turns)
    transcript["text"] = "\n\n".join(f"[{t['speaker']}] {t['text']}" for t in turns)
    transcript["plain_text"] = " ".join(t["text"] for t in turns)
    transcript["word_count"] = len(transcript["plain_text"].split())

    updated_pub = vault.upsert_recording(
        {"recording_id": raw["recording_id"], "speakers": speakers_map},
        account=raw["account"],
        source=raw["source"],
        transcript=transcript,
    )

    folder = Path(updated_pub["transcript_dir"])
    (folder / "transcript.vtt").write_text(
        format_transcript(transcript, "vtt", title=updated_pub["title"]), encoding="utf-8"
    )
    court_obj = render_court_transcript_pages(
        turns,
        title=updated_pub["title"],
        created_at=updated_pub["created_at"],
        duration_display=updated_pub["duration_display"],
        account=updated_pub["account"],
    )
    (folder / "transcript_COURT.txt").write_text(court_obj["text"], encoding="utf-8")
    (folder / "transcript_COURT.md").write_text(court_obj["markdown"], encoding="utf-8")

    synced_files = [
        "vault.db (SQLite FTS5)",
        "transcript.json",
        "transcript.txt",
        "transcript.md",
        "transcript.srt",
        "transcript.vtt",
        "transcript_COURT.txt",
        "transcript_COURT.md",
    ]
    job_sync: dict[str, Any] | None = None
    if raw.get("transcription_job_dir"):
        job_sync = _sync_linked_transcription_job(
            Path(raw["transcription_job_dir"]),
            turns,
            speaker_renames=speaker_renames,
            re_render=re_render_job,
        )
        if job_sync.get("turns_json_updated"):
            synced_files.append("job/turns.json")
        if job_sync.get("speaker_map_updated"):
            synced_files.append("job/speaker_map.json")
        for fmt in job_sync.get("rendered_formats", []):
            synced_files.append(f"job/output/* ({fmt.upper()})")
    return updated_pub, synced_files, job_sync


def reanalyze_speakers_in_transcript(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    re_render_job: bool = True,
    use_local_llm: bool = True,
) -> dict[str, Any]:
    """Re-analyze & infer speaker names, titles/roles, or both across all turns from full context.

    1. Propagates any confirmed user-renamed speaker on a cluster (`cluster_id` / `speaker_id`)
       to ALL remaining generic/blank turns in that same cluster.
    2. Infers names via self-introductions ("This is ...", "I'm ...") and greeting/direct-address
       pairing across a 1-4 turn distinct-cluster reply window ("Hello, hey, Isaac..." -> replying cluster).
    3. Infers contextual titles/roles (Judge, Officer/Dispatch, Attorney/Counsel, Advisor/Counselor,
       Doctor/Clinician, Representative, Visitation Supervisor) and combines Name + Title when both apply.
    4. Calls any running local LLM (via Roshi Environment / Model Manager) with SPEAKER_INFERENCE_SYSTEM_PROMPT
       for clusters that remain unresolved.
    5. Syncs all transcript versions (JSON/TXT/MD/SRT/VTT/Court PDF/DOCX + SQLite FTS5).
    """
    from collections import Counter

    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    policy.ensure_recording_allowed(
        account=pub["account"],
        recording_id=pub["recording_id"],
        title=pub["title"],
        labels=pub["labels"] + pub["local_tags"],
        is_mutation=True,
    )

    transcript = _load_normalized_transcript(vault, raw)
    turns: list[dict[str, Any]] = transcript.get("turns", [])
    if not turns:
        raise ValueError("This recording has no transcript turns to re-analyze.")

    def _cluster_key(t: dict[str, Any]) -> str:
        cid = str(t.get("cluster_id") or "").strip()
        if cid:
            return f"c:{cid}"
        return f"s:{int(t.get('speaker_id') or 1)}"

    all_clusters: list[str] = []
    for t in turns:
        ck = _cluster_key(t)
        if ck not in all_clusters:
            all_clusters.append(ck)

    # Step 1: Discover ONLY manually user-confirmed speaker names per cluster (user edits win!)
    # Auto-inferred labels from prior re-analysis passes remain eligible for upgrade when a stronger local LLM runs.
    cluster_manual_votes: dict[str, Counter[str]] = {}
    cluster_prior_auto: dict[str, Counter[str]] = {}
    for t in turns:
        ck = _cluster_key(t)
        sp = str(t.get("speaker") or "").strip()
        if not _is_generic_speaker(sp):
            hist = t.get("correction_history") or []
            has_manual = any("re-analysis" not in str(h.get("reason") or "").lower() for h in hist)
            has_reanalysis = any("re-analysis" in str(h.get("reason") or "").lower() for h in hist)
            if has_manual:
                cluster_manual_votes.setdefault(ck, Counter())[sp] += 4
            elif not has_reanalysis:
                # Existing non-generic label from roster/original transcript
                cluster_prior_auto.setdefault(ck, Counter())[sp] += 1

    cluster_resolved: dict[str, tuple[str, str]] = {}
    for ck, votes in cluster_manual_votes.items():
        winner, _ = votes.most_common(1)[0]
        cluster_resolved[ck] = (winner, "user_cluster_propagation")

    # Step 2: Try flagship local LLM FIRST across all non-manually-locked clusters so it sees every speaker together!
    llm_turn_fixes: list[dict[str, Any]] = []
    llm_model_used: str | None = None
    unconfirmed_cks = [ck for ck in all_clusters if ck not in cluster_resolved]
    if use_local_llm and unconfirmed_cks:
        known_simple = {ck: val[0] for ck, val in cluster_resolved.items()}
        llm_pack = _infer_clusters_via_local_llm(
            turns,
            unconfirmed_cks,
            cluster_key_fn=_cluster_key,
            known_map=known_simple,
            title=str(pub.get("title") or ""),
        )
        llm_model_used = llm_pack.get("llm_model")
        llm_clusters = llm_pack.get("clusters") or {}
        llm_turn_fixes = llm_pack.get("turn_fixes") or []
        for ck in unconfirmed_cks:
            entry = llm_clusters.get(ck)
            if isinstance(entry, dict):
                lbl = str(entry.get("label") or "").strip()
                if lbl and not _is_generic_speaker(lbl):
                    cluster_resolved[ck] = (lbl, "context_llm")

    # Preserve non-generic prior labels for clusters the LLM didn't resolve
    for ck, votes in cluster_prior_auto.items():
        if ck not in cluster_resolved:
            winner, _ = votes.most_common(1)[0]
            cluster_resolved[ck] = (winner, "user_cluster_propagation")

    # Step 3: Fast heuristic fallback (self-intros, direct address, contextual roles) for any still-unresolved clusters
    intro_votes: dict[str, Counter[str]] = {}
    addr_votes: dict[str, Counter[str]] = {}
    role_votes: dict[str, Counter[str]] = {}
    roster_low = {n.lower(): n for n in extract_confirmed_speaker_roster(turns, pub.get("speakers"))}

    for idx, t in enumerate(turns):
        ck = _cluster_key(t)
        txt = str(t.get("text") or "")
        if not txt:
            continue

        for rpat, rlabel in _ROLE_CONTEXT_RULES:
            if rpat.search(txt):
                role_votes.setdefault(ck, Counter())[rlabel] += 2

        if ck not in cluster_resolved:
            for m in _SELF_INTRO_RE.finditer(txt):
                cand = " ".join(m.group(1).split()).strip(".,;:")
                parts = cand.split()
                if parts and parts[-1].lower() not in _NON_NAME_WORDS and parts[0].lower() not in _NON_NAME_WORDS:
                    intro_votes.setdefault(ck, Counter())[cand] += 3

        next_ck = None
        for look_idx in range(idx + 1, min(len(turns), idx + 5)):
            cand_ck = _cluster_key(turns[look_idx])
            if cand_ck != ck:
                next_ck = cand_ck
                break
        if next_ck and next_ck not in cluster_resolved:
            for m in _DIRECT_ADDR_RE.finditer(txt):
                raw_cand = m.group(1) or m.group(2) or ""
                cand = " ".join(raw_cand.split()).strip(".,;:")
                parts = cand.split()
                if not parts or parts[-1].lower() in _NON_NAME_WORDS or parts[0].lower() in _NON_NAME_WORDS:
                    continue
                canonical = roster_low.get(cand.lower(), cand)
                is_opening_greet = bool(re.search(r"\b(?:hello|hi|hey)\b", txt, re.I)) and idx <= 8
                weight = 3 if (is_opening_greet or cand.lower() in roster_low) else 1
                addr_votes.setdefault(next_ck, Counter())[canonical] += weight

    used_names = {v[0].lower() for v in cluster_resolved.values()}
    for ck, votes in intro_votes.items():
        if ck in cluster_resolved:
            continue
        cand, _ = votes.most_common(1)[0]
        if cand.lower() not in used_names:
            role_suffix = role_votes[ck].most_common(1)[0][0] if ck in role_votes else ""
            final_lbl = f"{cand} ({role_suffix})" if (role_suffix and role_suffix.lower() not in cand.lower()) else cand
            cluster_resolved[ck] = (final_lbl, "self_introduction")
            used_names.add(cand.lower())

    for ck, votes in addr_votes.items():
        if ck in cluster_resolved:
            continue
        cand, cnt = votes.most_common(1)[0]
        if cnt >= 2 and cand.lower() not in used_names:
            role_suffix = role_votes[ck].most_common(1)[0][0] if ck in role_votes else ""
            final_lbl = f"{cand} ({role_suffix})" if (role_suffix and role_suffix.lower() not in cand.lower()) else cand
            cluster_resolved[ck] = (final_lbl, "direct_address_pairing")
            used_names.add(cand.lower())

    for ck, votes in role_votes.items():
        if ck in cluster_resolved:
            continue
        role_lbl, _ = votes.most_common(1)[0]
        cluster_resolved[ck] = (role_lbl, "role_heuristic")

    # Step 4: Apply resolved names/titles to generic OR previously auto-inferred turns (never overwriting manual user edits)
    now = _utc_now_iso()
    turns_updated = 0
    speaker_renames: dict[str, str] = {}
    inferences: list[dict[str, Any]] = []
    recorded_ck: set[str] = set()

    for t in turns:
        ck = _cluster_key(t)
        cur_sp = str(t.get("speaker") or "").strip()
        hist = t.get("correction_history") or []
        has_manual = any("re-analysis" not in str(h.get("reason") or "").lower() for h in hist)
        is_replaceable = _is_generic_speaker(cur_sp) or (
            not has_manual and ck in cluster_resolved and cluster_resolved[ck][1] == "context_llm"
        )
        if ck in cluster_resolved and is_replaceable:
            new_sp, method = cluster_resolved[ck]
            if new_sp != cur_sp:
                old_disp = cur_sp or f"Speaker {int(t.get('speaker_id') or 1)}"
                t.setdefault("correction_history", []).append(
                    {
                        "at": now,
                        "reason": f"Speaker diarization re-analysis ({method})",
                        "previous_speaker": old_disp,
                        "old_speaker": old_disp,
                        "new_speaker": new_sp,
                    }
                )
                speaker_renames[old_disp] = new_sp
                t["speaker"] = new_sp
                turns_updated += 1
                if ck not in recorded_ck:
                    recorded_ck.add(ck)
                    inferences.append({"cluster": ck, "from": old_disp, "to": new_sp, "method": method})

    # Apply high-confidence LLM turn-boundary speaker repairs (never clobbering manual user edits)
    if llm_turn_fixes:
        turn_by_idx = {int(t.get("turn_index", i + 1)): t for i, t in enumerate(turns)}
        for fix in llm_turn_fixes:
            if not isinstance(fix, dict):
                continue
            try:
                tidx = int(fix.get("turn_index"))
            except Exception:
                continue
            new_sp = str(fix.get("speaker") or "").strip()
            if not new_sp or _is_generic_speaker(new_sp) or tidx not in turn_by_idx:
                continue
            t = turn_by_idx[tidx]
            # Respect prior explicit manual edits (non-reanalysis)
            prior_manual = any(
                "re-analysis" not in str(h.get("reason") or "").lower()
                for h in (t.get("correction_history") or [])
            )
            if prior_manual:
                continue
            cur_sp = str(t.get("speaker") or "").strip()
            if cur_sp.lower() == new_sp.lower():
                continue
            fix_reason = str(fix.get("reason") or "contextual turn-boundary repair").strip()
            t.setdefault("correction_history", []).append(
                {
                    "at": now,
                    "reason": f"Speaker diarization re-analysis (context_llm_turn_repair: {fix_reason})",
                    "previous_speaker": cur_sp,
                    "old_speaker": cur_sp,
                    "new_speaker": new_sp,
                }
            )
            t["speaker"] = new_sp
            turns_updated += 1
            inferences.append({"turn_index": tidx, "from": cur_sp, "to": new_sp, "method": "context_llm_turn_repair", "reason": fix_reason})

    # Re-index speaker_id cleanly so unified speakers share one consistent ID
    name_to_sid: dict[str, int] = {}
    speakers_map: dict[str, str] = {}
    for t in turns:
        sp = str(t.get("speaker") or "").strip() or f"Speaker {int(t.get('speaker_id') or 1)}"
        t["speaker"] = sp
        low = sp.lower()
        if low not in name_to_sid:
            sid = len(name_to_sid) + 1
            name_to_sid[low] = sid
            speakers_map[str(sid)] = sp
        t["speaker_id"] = name_to_sid[low]

    if turns_updated > 0:
        transcript["edited_at"] = now

    updated_pub, synced_files, job_sync = _persist_synced_transcript(
        vault,
        raw,
        transcript,
        turns,
        speakers_map,
        speaker_renames=speaker_renames or None,
        re_render_job=re_render_job,
    )
    roster = extract_confirmed_speaker_roster(turns, speakers_map)
    return {
        "status": "ok",
        "recording_id": updated_pub["recording_id"],
        "turns_updated": turns_updated,
        "inferences": inferences,
        "speakers": list(speakers_map.values()),
        "confirmed_roster": roster,
        "synced_files": synced_files,
        "job_sync": job_sync,
    }


def reset_transcript_to_original(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    reset_title: bool = False,
    re_render_job: bool = True,
) -> dict[str, Any]:
    """Revert manual transcript/speaker edits back to the untouched original source transcript."""
    from .content_tags import ANALYSIS_FILENAME

    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    policy.ensure_recording_allowed(
        account=pub["account"],
        recording_id=pub["recording_id"],
        title=pub["title"],
        labels=pub["labels"] + pub["local_tags"],
        is_mutation=True,
    )

    t_dir = Path(raw["transcript_dir"]) if raw.get("transcript_dir") else None
    restored_from = "raw_turn_backups"
    restored_transcript: dict[str, Any] | None = None

    # 1. Prefer untouched original Google backup if present and no court job, or revert raw_text/speaker backups
    if t_dir and (t_dir / "google_transcript.json").is_file() and not raw.get("transcription_job_dir"):
        try:
            gdata = json.loads((t_dir / "google_transcript.json").read_text(encoding="utf-8"))
            if isinstance(gdata, dict) and gdata.get("turns"):
                restored_transcript = gdata
                restored_from = "google_transcript.json"
        except Exception:
            restored_transcript = None

    if restored_transcript is None:
        current = _load_normalized_transcript(vault, raw)
        turns = current.get("turns", [])
        for idx, t in enumerate(turns):
            if t.get("raw_text"):
                t["text"] = str(t["raw_text"])
            hist = t.get("correction_history") or []
            if hist:
                first_old_sp = next(
                    (h.get("previous_speaker") or h.get("old_speaker") for h in hist if h.get("previous_speaker") or h.get("old_speaker")),
                    None,
                )
                if first_old_sp:
                    t["speaker"] = str(first_old_sp)
            t["correction_history"] = []
            t["edited"] = False
            t["turn_index"] = idx
        current["edited_at"] = ""
        restored_transcript = current

    turns = restored_transcript.get("turns", [])
    name_to_sid: dict[str, int] = {}
    speakers_map: dict[str, str] = {}
    for idx, t in enumerate(turns):
        sp = str(t.get("speaker") or f"Speaker {t.get('speaker_id') or 1}").strip() or "Speaker 1"
        low = sp.lower()
        if low not in name_to_sid:
            sid = len(name_to_sid) + 1
            name_to_sid[low] = sid
            speakers_map[str(sid)] = sp
        t["speaker_id"] = name_to_sid[low]
        t["turn_index"] = idx
        t["edited"] = False
        t["correction_history"] = []
    restored_transcript["edited_at"] = ""

    # Optionally restore original title before clearing cached analysis.json
    if reset_title and t_dir and (t_dir / ANALYSIS_FILENAME).is_file():
        try:
            adata = json.loads((t_dir / ANALYSIS_FILENAME).read_text(encoding="utf-8"))
            orig_t = str(adata.get("original_title") or "").strip()
            if orig_t:
                vault.update_local_metadata(raw["recording_id"], title=orig_t)
        except Exception:
            pass

    if t_dir and (t_dir / ANALYSIS_FILENAME).is_file():
        try:
            (t_dir / ANALYSIS_FILENAME).unlink(missing_ok=True)
        except OSError:
            pass

    updated_pub, synced_files, job_sync = _persist_synced_transcript(
        vault,
        raw,
        restored_transcript,
        turns,
        speakers_map,
        speaker_renames=None,
        re_render_job=re_render_job,
    )
    return {
        "status": "ok",
        "recording_id": updated_pub["recording_id"],
        "restored_from": restored_from,
        "reset_title": reset_title,
        "synced_files": synced_files,
        "job_sync": job_sync,
    }


def _heuristic_parse_ai_modify_instruction(
    instruction: str,
    speakers: list[str],
    turns: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministic fallback parser when no local LLM is running (supports rename & find/replace directives)."""
    text = str(instruction or "").strip()
    speaker_renames: list[dict[str, str]] = []
    find_replaces: list[dict[str, Any]] = []
    turn_edits: list[dict[str, Any]] = []

    sp_by_low = {s.lower(): s for s in speakers}
    # Match: rename/change "<X>" to "<Y>" (or unquoted X to Y)
    for m in re.finditer(
        r"(?:rename|change|label|set|call)\s+(?:speaker\s+)?['\"]?([^'\",;\n]+?)['\"]?\s+(?:to|as)\s+['\"]?([^'\",;\n]+?)['\"]?(?=\s*(?:,|;|and\s+(?:rename|change|replace|fix|turn)|\.|$))",
        text,
        re.IGNORECASE,
    ):
        src = m.group(1).strip().strip("'\"")
        dst = m.group(2).strip().strip("'\"")
        if not src or not dst:
            continue
        matched_sp = sp_by_low.get(src.lower())
        if not matched_sp:
            for sp in speakers:
                if src.lower() in sp.lower():
                    matched_sp = sp
                    break
        if matched_sp:
            speaker_renames.append({"from": matched_sp, "to": dst})

    # Match: replace/fix "<X>" with/to "<Y>"
    for m in re.finditer(
        r"(?:replace|fix|correct|spell)\s+['\"]([^'\"]+)['\"]\s+(?:with|to|as)\s+['\"]([^'\"]+)['\"]",
        text,
        re.IGNORECASE,
    ):
        find_replaces.append({"find": m.group(1), "replace": m.group(2), "case_sensitive": False})

    # Match: turn N speaker -> Name (1-based or 0-based)
    for m in re.finditer(
        r"\bturn\s*#?(\d+)\s+(?:speaker\s+(?:to|is|was|should\s+be|as)|is|was|should\s+be|to|speaker)\s+(?:actually\s+)?['\"]?([A-Za-z][A-Za-z0-9 ()/_.-]{1,40})['\"]?",
        text,
        re.IGNORECASE,
    ):
        num = int(m.group(1))
        sp_val = re.sub(r"^(?:to|as)\s+", "", m.group(2).strip(), flags=re.IGNORECASE).rstrip(".,;")
        # Match 1-based display number first if turns are 0-indexed
        idx = num - 1 if (turns and int(turns[0].get("turn_index", 0)) == 0 and 1 <= num <= len(turns)) else num
        if 0 <= idx < len(turns):
            turn_edits.append({"turn_index": int(turns[idx].get("turn_index", idx)), "speaker": sp_val, "reason": "Direct user turn instruction"})

    return {
        "summary": "Parsed modification plan from instruction (local heuristic fallback — start a local LLM in Roshi Model Manager for complex natural-language edits).",
        "speaker_renames": speaker_renames,
        "find_replaces": find_replaces,
        "turn_edits": turn_edits,
        "engine": "Local Rule Parser",
    }


def _plan_ai_modify_with_llm(
    instruction: str,
    turns: list[dict[str, Any]],
    speakers: list[str],
    title: str,
) -> dict[str, Any] | None:
    """Use the running local LLM (e.g. Qwen3.8-27B via Roshi Model Manager) to translate a natural-language edit request into a structured modification plan."""
    try:
        from .intelligence import _discover_running_local_llm, _extract_llm_json
    except Exception:
        return None
    llm = _discover_running_local_llm()
    if not llm:
        return None
    import ssl
    import urllib.request
    from collections import Counter

    # Speaker counts summary
    sp_counts = Counter(str(t.get("speaker") or "Speaker 1") for t in turns)
    sp_summary = ", ".join(f'"{sp}" ({cnt} turns)' for sp, cnt in sp_counts.most_common())

    # Pick turns specifically mentioned by number or keyword in instruction + compact opening sample
    wanted_indices: set[int] = set(range(min(14, len(turns))))
    for m in re.finditer(r"\b(\d{1,4})\b", instruction):
        n = int(m.group(1))
        for cand in (n - 1, n):
            if 0 <= cand < len(turns):
                for j in range(max(0, cand - 2), min(len(turns), cand + 3)):
                    wanted_indices.add(j)
    # Include turns matching quoted or notable words from instruction
    instr_words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", instruction) if w.lower() not in _NON_NAME_WORDS]
    if instr_words:
        matches_added = 0
        for i, t in enumerate(turns):
            low_t = str(t.get("text") or "").lower()
            if any(w in low_t for w in instr_words[:10]):
                wanted_indices.add(i)
                matches_added += 1
                if matches_added >= 18:
                    break

    lines: list[str] = []
    for i in sorted(wanted_indices):
        t = turns[i]
        tidx = int(t.get("turn_index", i))
        ts = t.get("start_display") or ""
        sp = str(t.get("speaker") or "Speaker 1")
        txt = " ".join(str(t.get("text") or "").split())
        lines.append(f"turn_index={tidx} (display #{i + 1}) [{ts}] [{sp}]: {txt[:200]}")

    system_prompt = (
        "You are a precise transcript & speaker editing assistant inside Roshi's Recorder MCP. "
        "Convert the user's natural-language modification request into an exact, non-destructive JSON edit plan.\n"
        "Rules:\n"
        "- Use exact existing speaker names in speaker_renames[].from.\n"
        "- Use exact turn_index values shown in the transcript excerpt for turn_edits (note: users may say 'turn 4' meaning display #4 -> check turn_index!).\n"
        "- Only include changes the user explicitly requested or implied; never fabricate unrelated edits.\n"
        "- Return ONLY valid JSON with this exact schema:\n"
        '{"reasoning": "1-2 concise sentences mapping the request to exact speaker names/turn_index/text replacements", '
        '"summary": "1 crisp sentence describing the exact edits to apply", '
        '"speaker_renames": [{"from": "Exact Existing Speaker", "to": "New Speaker Name"}], '
        '"find_replaces": [{"find": "exact text to find", "replace": "replacement text", "case_sensitive": false}], '
        '"turn_edits": [{"turn_index": 0, "speaker": "Optional New Speaker", "text": "Optional Updated Text", "reason": "why"}]}'
    )
    user_prompt = (
        f"Recording title: {title or 'Audio recording'}\n"
        f"Total turns: {len(turns)}\n"
        f"Current speakers: {sp_summary or 'None'}\n\n"
        f"USER INSTRUCTION:\n{instruction}\n\n"
        f"Relevant transcript turns:\n" + "\n".join(lines)[:3800]
    )
    ep = llm["endpoint"]
    chat_url = ep if ep.endswith("/chat/completions") else (f"{ep}/v1/chat/completions" if not ep.endswith("/v1") else f"{ep}/chat/completions")
    payload = {
        "model": llm["model"],
        "temperature": 0.1,
        "max_tokens": 700,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    ctx = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    req = urllib.request.Request(
        chat_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=60.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = str(body["choices"][0]["message"].get("content") or "").strip()
        parsed = _extract_llm_json(content)
        if not isinstance(parsed, dict):
            return None
        parsed["engine"] = f"Local LLM ({llm.get('display_name') or llm.get('model')})"
        return parsed
    except Exception:
        return None


def ai_modify_transcript(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    instruction: str = "",
    apply: bool = False,
    provided_plan: dict[str, Any] | None = None,
    re_render_job: bool = True,
) -> dict[str, Any]:
    """Translate a natural-language transcript/speaker edit directive into a previewable plan and optionally apply & sync all versions."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    policy.ensure_recording_allowed(
        account=pub["account"],
        recording_id=pub["recording_id"],
        title=pub["title"],
        labels=pub["labels"] + pub["local_tags"],
        is_mutation=bool(apply),
    )

    transcript = _load_normalized_transcript(vault, raw)
    turns: list[dict[str, Any]] = transcript.get("turns", [])
    if not turns:
        raise ValueError("This recording has no transcript turns to modify.")

    speakers = sorted({str(t.get("speaker") or "Speaker 1") for t in turns})
    clean_instr = str(instruction or "").strip()

    if isinstance(provided_plan, dict) and (
        provided_plan.get("speaker_renames") or provided_plan.get("find_replaces") or provided_plan.get("turn_edits")
    ):
        plan = dict(provided_plan)
    else:
        if not clean_instr:
            raise ValueError("Please describe how you want the transcript or speakers modified.")
        plan = _plan_ai_modify_with_llm(clean_instr, turns, speakers, str(pub.get("title") or ""))
        if not plan:
            plan = _heuristic_parse_ai_modify_instruction(clean_instr, speakers, turns)

    # Normalize & compute exact preview counts against current turns
    turn_by_idx = {int(t.get("turn_index", i)): t for i, t in enumerate(turns)}
    norm_renames: list[dict[str, Any]] = []
    for item in (plan.get("speaker_renames") or []):
        if not isinstance(item, dict):
            continue
        src = str(item.get("from") or "").strip()
        dst = str(item.get("to") or "").strip()
        if not src or not dst or src == dst:
            continue
        cnt = sum(1 for t in turns if str(t.get("speaker") or "").strip().lower() == src.lower())
        if cnt > 0:
            norm_renames.append({"from": src, "to": dst, "affected_turns": cnt})

    norm_replaces: list[dict[str, Any]] = []
    for item in (plan.get("find_replaces") or []):
        if not isinstance(item, dict):
            continue
        f_txt = str(item.get("find") or "")
        r_txt = "" if item.get("replace") is None else str(item.get("replace"))
        cs = bool(item.get("case_sensitive", False))
        if not f_txt or f_txt == r_txt:
            continue
        rx = re.compile(re.escape(f_txt), 0 if cs else re.IGNORECASE)
        cnt = sum(len(rx.findall(str(t.get("text") or ""))) for t in turns)
        if cnt > 0:
            norm_replaces.append({"find": f_txt, "replace": r_txt, "case_sensitive": cs, "matches": cnt})

    norm_turn_edits: list[dict[str, Any]] = []
    for item in (plan.get("turn_edits") or []):
        if not isinstance(item, dict):
            continue
        try:
            tidx = int(item.get("turn_index"))
        except Exception:
            continue
        if tidx not in turn_by_idx:
            continue
        orig = turn_by_idx[tidx]
        ed: dict[str, Any] = {
            "turn_index": tidx,
            "timestamp": orig.get("start_display") or "",
            "previous_speaker": str(orig.get("speaker") or ""),
            "previous_text": str(orig.get("text") or ""),
            "reason": str(item.get("reason") or "AI-directed edit").strip(),
        }
        has_change = False
        if item.get("speaker") and str(item.get("speaker")).strip() != ed["previous_speaker"]:
            ed["speaker"] = str(item["speaker"]).strip()
            has_change = True
        if item.get("text") is not None and str(item.get("text")).strip() and str(item.get("text")).strip() != ed["previous_text"]:
            ed["text"] = str(item["text"]).strip()
            has_change = True
        if has_change:
            norm_turn_edits.append(ed)

    normalized_plan = {
        "summary": str(plan.get("summary") or "Proposed transcript & speaker modifications."),
        "engine": str(plan.get("engine") or "Local LLM"),
        "speaker_renames": norm_renames,
        "find_replaces": norm_replaces,
        "turn_edits": norm_turn_edits,
        "total_actions": len(norm_renames) + len(norm_replaces) + len(norm_turn_edits),
    }

    if not apply:
        return {
            "status": "preview",
            "recording_id": pub["recording_id"],
            "instruction": clean_instr,
            "plan": normalized_plan,
        }

    # Apply all planned edits non-destructively via edit_and_sync_transcript (chain-of-custody preserved!)
    total_edits = 0
    synced_files: list[str] = []
    reason_tag = f"AI Modify: {clean_instr[:80]}" if clean_instr else "AI Modify"

    for rn in norm_renames:
        r = edit_and_sync_transcript(
            vault,
            policy,
            recording_id,
            rename_speaker_from=rn["from"],
            rename_speaker_to=rn["to"],
            reason=reason_tag,
            re_render_job=False,
        )
        total_edits += int(r.get("edits_applied") or 0)
        synced_files = r.get("synced_files") or synced_files

    for fr in norm_replaces:
        r = edit_and_sync_transcript(
            vault,
            policy,
            recording_id,
            find_text=fr["find"],
            replace_text=fr["replace"],
            case_sensitive=bool(fr.get("case_sensitive", False)),
            reason=reason_tag,
            re_render_job=False,
        )
        total_edits += int(r.get("edits_applied") or 0)
        synced_files = r.get("synced_files") or synced_files

    if norm_turn_edits:
        payload_edits = []
        for te in norm_turn_edits:
            pe: dict[str, Any] = {"turn_index": te["turn_index"]}
            if "speaker" in te:
                pe["speaker"] = te["speaker"]
            if "text" in te:
                pe["text"] = te["text"]
            payload_edits.append(pe)
        r = edit_and_sync_transcript(
            vault,
            policy,
            recording_id,
            turn_edits=payload_edits,
            reason=reason_tag,
            re_render_job=re_render_job,
        )
        total_edits += int(r.get("edits_applied") or 0)
        synced_files = r.get("synced_files") or synced_files
    elif total_edits > 0 and re_render_job and raw.get("transcription_job_dir"):
        # Re-render linked Court PDF/DOCX once at the end after renames/replaces
        cur_tr = _load_normalized_transcript(vault, vault.get_recording_raw(recording_id) or raw)
        _sync_linked_transcription_job(
            Path(raw["transcription_job_dir"]),
            cur_tr.get("turns") or [],
            speaker_renames={rn["from"]: rn["to"] for rn in norm_renames} or None,
            re_render=True,
        )

    return {
        "status": "applied" if total_edits > 0 else "no_changes",
        "recording_id": pub["recording_id"],
        "edits_applied": total_edits,
        "plan": normalized_plan,
        "synced_files": synced_files,
        "studio": load_recording_studio_payload(vault, policy, pub["recording_id"]),
    }


_REC_HONORIFIC_NAME_RE = re.compile(r"\b(Mr\.?|Mrs\.?|Ms\.?|Miss|Dr\.?|Judge)\s+([A-Z][a-z]{2,20})\b")


def build_verification_questions(
    turns: list[dict[str, Any]],
    speakers: list[str],
    *,
    dismissed_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build actionable post-transcription verification questions with voice-clip playback for unidentified speakers or uncertain roles."""
    dismissed = set(dismissed_ids or set())
    questions: list[dict[str, Any]] = []
    if not turns:
        return questions

    by_sp: dict[str, list[dict[str, Any]]] = {}
    sp_manual: dict[str, bool] = {}
    for t in turns:
        sp = str(t.get("speaker") or "Speaker 1").strip()
        by_sp.setdefault(sp, []).append(t)
        hist = t.get("correction_history") or []
        if any(
            ("re-analysis" not in str(h.get("reason") or "").lower())
            and (h.get("new_speaker") or h.get("previous_speaker"))
            for h in hist
        ):
            sp_manual[sp] = True

    def _best_clip(sp_turns: list[dict[str, Any]]) -> tuple[float, float, str, str]:
        best = max(
            sp_turns,
            key=lambda x: min(10000, max(1000, int(x.get("end_ms") or 0) - int(x.get("start_ms") or 0))) + min(40, len(str(x.get("text") or "").split())) * 80,
        )
        s_sec = max(0.0, float(best.get("start_ms") or 0) / 1000.0)
        e_sec = min(s_sec + 8.0, max(s_sec + 2.5, float(best.get("end_ms") or 0) / 1000.0))
        quote = " ".join(str(best.get("text") or "").split())[:150]
        ts = str(best.get("start_display") or "")
        return round(s_sec, 2), round(e_sec, 2), quote, ts

    other_known = [s for s in speakers if not _is_generic_speaker(s)][:6]
    for sp, sp_turns in by_sp.items():
        if sp_manual.get(sp):
            continue
        low = sp.lower()
        if low in ("the court", "judge", "the clerk", "bailiff") or low.startswith("the court"):
            continue
        qid = f"spk:{low}"
        if qid in dismissed:
            continue
        s_sec, e_sec, quote, ts = _best_clip(sp_turns)

        if _is_generic_speaker(sp) or low in ("counsel", "attorney", "witness", "representative", "caller"):
            opts = list(dict.fromkeys([*other_known, "Respondent", "Petitioner", "Counsel", "THE COURT", "Witness"]))[:7]
            questions.append(
                {
                    "id": qid,
                    "kind": "speaker_identity",
                    "target_speaker": sp,
                    "prompt": f"Who is \"{sp}\" ({len(sp_turns)} turn{'s' if len(sp_turns) != 1 else ''})?",
                    "clip_start_sec": s_sec,
                    "clip_end_sec": e_sec,
                    "timestamp": ts,
                    "quote": quote,
                    "options": opts,
                    "placeholder": "Type exact name or role…",
                }
            )
        elif any(tok in low for tok in ("petitioner", "respondent")):
            base_name = re.sub(r"\s*\([^)]*\)\s*$", "", sp).strip()
            questions.append(
                {
                    "id": qid,
                    "kind": "speaker_role",
                    "target_speaker": sp,
                    "prompt": f"Confirm role for \"{sp}\" — is {base_name} the Respondent, Petitioner, or Counsel?",
                    "clip_start_sec": s_sec,
                    "clip_end_sec": e_sec,
                    "timestamp": ts,
                    "quote": quote,
                    "options": [f"{base_name} (Respondent)", f"{base_name} (Petitioner)", f"{base_name} (Counsel)", base_name],
                    "placeholder": f"Or type exact label for {base_name}…",
                }
            )

    return questions[:8]


def answer_verification_question(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    question_id: str,
    kind: str = "",
    answer: str = "",
    target_speaker: str = "",
    find_text: str = "",
    dismiss: bool = False,
    re_render_job: bool = True,
) -> dict[str, Any]:
    """Apply a user's answer or dismissal to a Recorder Studio Verification Question and sync all formats."""
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found.")

    clean_ans = str(answer or "").strip()
    qid = str(question_id or "").strip()

    if not dismiss and clean_ans:
        if kind in ("speaker_identity", "speaker_role") and target_speaker:
            if clean_ans != target_speaker:
                edit_and_sync_transcript(
                    vault,
                    policy,
                    recording_id,
                    rename_speaker_from=target_speaker,
                    rename_speaker_to=clean_ans,
                    reason="User verified speaker identity",
                    re_render_job=re_render_job,
                )
            else:
                tr = _load_normalized_transcript(vault, vault.get_recording_raw(recording_id) or raw)
                now = _utc_now_iso()
                for t in tr.get("turns") or []:
                    if str(t.get("speaker") or "").strip().lower() == target_speaker.strip().lower():
                        t.setdefault("correction_history", []).append(
                            {"at": now, "previous_speaker": target_speaker, "new_speaker": clean_ans, "reason": "User confirmed speaker identity"}
                        )
                vault.upsert_recording({"recording_id": raw["recording_id"]}, account=raw["account"], source=raw["source"], transcript=tr)
        elif kind == "spelling" and find_text:
            if clean_ans != find_text:
                edit_and_sync_transcript(
                    vault,
                    policy,
                    recording_id,
                    find_text=find_text,
                    replace_text=clean_ans,
                    case_sensitive=False,
                    whole_word=True,
                    reason=f"User verified spelling '{find_text}' -> '{clean_ans}'",
                    re_render_job=re_render_job,
                )

    if qid:
        cur_raw = vault.get_recording_raw(recording_id) or raw
        tr = _load_normalized_transcript(vault, cur_raw)
        tr["dismissed_questions"] = list(dict.fromkeys([*(tr.get("dismissed_questions") or []), qid]))
        vault.upsert_recording({"recording_id": raw["recording_id"]}, account=raw["account"], source=raw["source"], transcript=tr)

    return {
        "status": "ok",
        "recording_id": pub["recording_id"],
        "question_id": qid,
        "dismissed": bool(dismiss),
        "answer": clean_ans,
        "studio": load_recording_studio_payload(vault, policy, pub["recording_id"]),
    }
