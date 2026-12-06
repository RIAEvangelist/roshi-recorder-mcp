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
        f"  AUTOMATED TRANSCRIPT (UNCERTIFIED) — {title.upper()[:46]}",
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
        f"> **Automated Transcript (Uncertified)** · Date: `{created_at or 'Unknown'}` · Duration: `{duration_display or '00:00'}`",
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
        turns = []
        for idx, t in enumerate(loaded["turns"]):
            if not isinstance(t, dict):
                continue
            nt = dict(t)
            nt.setdefault("turn_index", idx)
            nt.setdefault("turn_id", f"T{idx + 1:04d}")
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
        ct["speaker"] = policy.redact_text(str(ct.get("speaker") or "Speaker"))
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

    return {
        "status": "ok",
        "recording": pub,
        "has_audio": has_audio,
        "audio_url": audio_url,
        "audio_stream_url": audio_url,
        "speakers": speakers_seen,
        "speakers_list": speakers_seen,
        "turns": red_turns,
        "turn_count": len(red_turns),
        "words": red_words,
        "edited_at": str(transcript.get("edited_at") or ""),
        "correction_count": correction_count,
        "transcript": {
            "source_engine": transcript.get("source_engine", raw.get("source", "google_recorder")),
            "languages": transcript.get("languages", ["en-US"]),
            "word_count": transcript.get("word_count", 0),
            "turn_count": len(red_turns),
            "turns": red_turns,
            "words": red_words,
            "edited_at": str(transcript.get("edited_at") or ""),
        },
        "court": {
            "has_job_court_files": bool(exports.get("pdf") or exports.get("docx")),
            "lines_per_page": court_generated["lines_per_page"],
            "page_count": court_generated["page_count"],
            "pages": court_generated["pages"],
            "text": court_file_text or court_generated["text"],
            "rendered_text": court_generated["text"],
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
