"""Local Recordings Vault (`~/RoshiRecordings/`) with SQLite FTS5 search & chain-of-custody.

Stores synced Google Recorder audio/transcripts AND imported external audio files
side by side with:
- Immutable SHA-256 audio digests + `ffprobe` creation_time verification
- Non-destructive remote deletion tracking (`deleted_remotely_at`) — never silently
  deletes local evidence when a recording disappears from `recorder.google.com`
- Instant offline SQLite FTS5 full-text search across all accounts & local imports
- Local custom tags, categories, notes, and linked `roshi-transcription-mcp` outputs
"""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .audio import compute_sha256, probe_audio
from .auth import slugify_account
from .jspb import format_duration, format_transcript
from .policy import PrivacyPolicy

DEFAULT_VAULT_DIR = Path.home() / "RoshiRecordings"
SUPPORTED_AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus", ".aac", ".webm", ".mp4"}


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def sanitize_filename(name: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return (cleaned[:max_len].rstrip("._")) or "recording"


def _parse_date_bound(value: str | None, *, end_of_day: bool = False) -> float | None:
    if not value:
        return None
    s = value.strip()
    if not s:
        return None
    # Relative shorthand: 7d, 24h
    m = re.fullmatch(r"(\d+)\s*([dhm])", s.lower())
    if m:
        amt = int(m.group(1))
        unit = m.group(2)
        delta = {"d": dt.timedelta(days=amt), "h": dt.timedelta(hours=amt), "m": dt.timedelta(minutes=amt)}[unit]
        return (dt.datetime.now(dt.timezone.utc) - delta).timestamp()
    # Numeric epoch
    try:
        num = float(s)
        return num / 1000.0 if num > 1e12 else num
    except ValueError:
        pass
    # Date-only YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        y, mo, d = map(int, s.split("-"))
        if end_of_day:
            t = dt.datetime(y, mo, d, 23, 59, 59, 999000, tzinfo=dt.timezone.utc)
        else:
            t = dt.datetime(y, mo, d, 0, 0, 0, tzinfo=dt.timezone.utc)
        return t.timestamp()
    # ISO-8601
    iso = s.replace("Z", "+00:00")
    parsed = dt.datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


class RecordingsVault:
    """Local vault manager backed by SQLite + FTS5 and per-recording folders."""

    def __init__(
        self,
        vault_dir: Path | str | None = None,
        *,
        policy: PrivacyPolicy | None = None,
    ) -> None:
        env_dir = os.environ.get("RECORDER_MCP_VAULT_DIR")
        self.vault_dir = Path(vault_dir) if vault_dir else (Path(env_dir) if env_dir else DEFAULT_VAULT_DIR)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.vault_dir / "vault.db"
        self.clips_dir = self.vault_dir / "_clips"
        self.policy = policy or PrivacyPolicy()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS recordings (
                    recording_id TEXT PRIMARY KEY,
                    account TEXT NOT NULL,
                    account_email TEXT DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'google_recorder',
                    share_id TEXT DEFAULT '',
                    url TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    created_at TEXT DEFAULT '',
                    created_epoch REAL DEFAULT 0,
                    duration_seconds REAL DEFAULT 0,
                    location TEXT DEFAULT '',
                    share_state TEXT DEFAULT 'private',
                    speakers_json TEXT DEFAULT '{}',
                    labels_json TEXT DEFAULT '[]',
                    local_tags_json TEXT DEFAULT '[]',
                    notes TEXT DEFAULT '',
                    audio_path TEXT DEFAULT '',
                    audio_sha256 TEXT DEFAULT '',
                    audio_size_bytes INTEGER DEFAULT 0,
                    ffprobe_creation_time TEXT DEFAULT '',
                    transcript_dir TEXT DEFAULT '',
                    transcript_text TEXT DEFAULT '',
                    transcript_json_path TEXT DEFAULT '',
                    transcription_job_dir TEXT DEFAULT '',
                    synced_at TEXT DEFAULT '',
                    updated_at TEXT DEFAULT '',
                    deleted_remotely_at TEXT DEFAULT ''
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS recordings_fts USING fts5(
                    recording_id UNINDEXED,
                    title,
                    transcript_text,
                    notes,
                    labels,
                    speakers
                );

                CREATE TABLE IF NOT EXISTS longform_transcription_jobs (
                    recording_id TEXT PRIMARY KEY,
                    audio_sha256 TEXT NOT NULL,
                    chunk_seconds REAL NOT NULL,
                    overlap_seconds REAL NOT NULL DEFAULT 0.0,
                    total_chunks INTEGER NOT NULL,
                    completed_chunks INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'in_progress',
                    profile TEXT DEFAULT 'dual',
                    precision TEXT DEFAULT 'auto',
                    label_style TEXT DEFAULT 'court_standard',
                    params_hash TEXT DEFAULT '',
                    genesis_sha256 TEXT NOT NULL,
                    chain_head_sha256 TEXT NOT NULL,
                    last_completed_end_ms INTEGER DEFAULT 0,
                    jsonl_path TEXT DEFAULT '',
                    started_at TEXT DEFAULT '',
                    updated_at TEXT DEFAULT '',
                    completed_at TEXT DEFAULT '',
                    error TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS longform_transcription_chunks (
                    recording_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    audio_chunk_sha256 TEXT NOT NULL,
                    turns_sha256 TEXT NOT NULL,
                    prev_chain_sha256 TEXT NOT NULL,
                    chain_sha256 TEXT NOT NULL,
                    turn_count INTEGER DEFAULT 0,
                    word_count INTEGER DEFAULT 0,
                    turns_json TEXT NOT NULL,
                    speakers_json TEXT DEFAULT '{}',
                    created_at TEXT DEFAULT '',
                    PRIMARY KEY (recording_id, chunk_index)
                );
                """
            )

    def _sync_fts(self, conn: sqlite3.Connection, row: dict[str, Any]) -> None:
        rid = row["recording_id"]
        conn.execute("DELETE FROM recordings_fts WHERE recording_id = ?", (rid,))
        labels_str = " ".join(json.loads(row.get("labels_json") or "[]") + json.loads(row.get("local_tags_json") or "[]"))
        speakers_str = " ".join(str(v) for v in json.loads(row.get("speakers_json") or "{}").values())
        conn.execute(
            """
            INSERT INTO recordings_fts (recording_id, title, transcript_text, notes, labels, speakers)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                rid,
                row.get("title", ""),
                row.get("transcript_text", ""),
                row.get("notes", ""),
                labels_str,
                speakers_str,
            ),
        )

    def recording_folder(self, account: str, recording_id: str, title: str, created_at: str = "") -> Path:
        acct_slug = slugify_account(account)
        date_prefix = created_at[:10] if len(created_at) >= 10 and created_at[4] == "-" else "undated"
        safe_title = sanitize_filename(self.policy.redact_text(title) if self.policy._data["redaction"].get("redact_filenames") else title, max_len=55)
        short_id = sanitize_filename(recording_id, max_len=12)[:8]
        folder = self.vault_dir / acct_slug / f"{date_prefix}_{safe_title}_{short_id}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def upsert_recording(
        self,
        metadata: dict[str, Any],
        *,
        account: str,
        source: str = "google_recorder",
        audio_path: Path | str | None = None,
        transcript: dict[str, Any] | None = None,
        audio_tags: list[dict[str, Any]] | None = None,
        waveform: list[float] | None = None,
        transcription_job_dir: str | None = None,
        notes: str | None = None,
        local_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Store or update a recording's metadata, files, SHA-256 hash, and FTS5 index."""
        rid = str(metadata.get("recording_id") or "").strip()
        if not rid:
            raise ValueError("Recording metadata must include `recording_id`.")

        existing = self.get_recording_raw(rid)
        title = str(metadata.get("title") or (existing["title"] if existing else "Untitled"))
        # Preserve smart-applied or user-modified local titles across future cloud re-syncs
        if existing and existing.get("title") and existing.get("transcript_dir"):
            ap = Path(str(existing["transcript_dir"])) / "analysis.json"
            if ap.is_file():
                try:
                    adata = json.loads(ap.read_text(encoding="utf-8"))
                    if isinstance(adata, dict) and (adata.get("user_modified_title") or adata.get("title_applied")):
                        title = str(existing["title"])
                except Exception:
                    pass
        created_at = str(metadata.get("created_at") or (existing["created_at"] if existing else ""))
        created_epoch = float(metadata.get("created_epoch") or (existing["created_epoch"] if existing else 0.0))
        duration_seconds = float(metadata.get("duration_seconds") or (existing["duration_seconds"] if existing else 0.0))

        # Preserve existing directory if already vaulted so paths stay stable
        if existing and existing.get("transcript_dir") and Path(existing["transcript_dir"]).exists():
            folder = Path(existing["transcript_dir"])
        else:
            folder = self.recording_folder(account, rid, title, created_at)

        audio_path_str = str(audio_path) if audio_path else (existing["audio_path"] if existing else "")
        audio_sha256 = existing["audio_sha256"] if existing else ""
        audio_size = int(existing["audio_size_bytes"]) if existing else 0
        ffprobe_ct = existing["ffprobe_creation_time"] if existing else ""

        if audio_path_str and Path(audio_path_str).exists():
            p = Path(audio_path_str)
            cur_size = p.stat().st_size
            same_cached = (
                existing
                and existing.get("audio_path") == audio_path_str
                and bool(existing.get("audio_sha256"))
                and int(existing.get("audio_size_bytes") or 0) == cur_size
            )
            audio_size = cur_size
            if not same_cached:
                audio_sha256 = compute_sha256(p)
                probed = probe_audio(p)
                if probed.get("creation_time"):
                    ffprobe_ct = str(probed["creation_time"])
                if duration_seconds <= 0 and probed.get("duration_seconds", 0) > 0:
                    duration_seconds = float(probed["duration_seconds"])

        transcript_text = existing["transcript_text"] if existing else ""
        transcript_json_path = existing["transcript_json_path"] if existing else ""
        if transcript is not None:
            transcript_text = str(transcript.get("text") or transcript.get("plain_text") or "")
            t_json = folder / "transcript.json"
            clean_transcript = {k: v for k, v in transcript.items() if k != "raw_jspb"}
            t_json.write_text(json.dumps(clean_transcript, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            transcript_json_path = str(t_json)

            # Write human-readable & subtitle exports alongside JSON
            (folder / "transcript.txt").write_text(
                format_transcript(clean_transcript, "text", title=title), encoding="utf-8"
            )
            (folder / "transcript.md").write_text(
                format_transcript(clean_transcript, "markdown", title=title), encoding="utf-8"
            )
            (folder / "transcript.srt").write_text(
                format_transcript(clean_transcript, "srt", title=title), encoding="utf-8"
            )
            if "raw_jspb" in transcript:
                (folder / "transcript_raw_jspb.json").write_text(
                    json.dumps(transcript["raw_jspb"], ensure_ascii=False), encoding="utf-8"
                )

        if audio_tags is not None:
            (folder / "audio_tags.json").write_text(
                json.dumps(audio_tags, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        if waveform is not None:
            (folder / "waveform.json").write_text(
                json.dumps(waveform), encoding="utf-8"
            )

        now = _now_iso()
        speakers = metadata.get("speakers")
        if speakers is None and existing:
            speakers = json.loads(existing["speakers_json"] or "{}")
        labels = metadata.get("labels")
        if labels is None and existing:
            labels = json.loads(existing["labels_json"] or "[]")
        merged_local_tags = local_tags if local_tags is not None else (
            json.loads(existing["local_tags_json"] or "[]") if existing else []
        )
        merged_notes = notes if notes is not None else (existing["notes"] if existing else "")
        merged_job = transcription_job_dir if transcription_job_dir is not None else (
            existing["transcription_job_dir"] if existing else ""
        )

        record = {
            "recording_id": rid,
            "account": account,
            "account_email": str(metadata.get("account_email") or (existing["account_email"] if existing else "")),
            "source": source,
            "share_id": str(metadata.get("share_id") or (existing["share_id"] if existing else rid)),
            "url": str(metadata.get("url") or (existing["url"] if existing else "")),
            "title": title,
            "created_at": created_at,
            "created_epoch": created_epoch,
            "duration_seconds": duration_seconds,
            "location": str(metadata.get("location") or (existing["location"] if existing else "")),
            "share_state": str(metadata.get("share_state") or (existing["share_state"] if existing else "private")),
            "speakers_json": json.dumps(speakers or {}, ensure_ascii=False),
            "labels_json": json.dumps(labels or [], ensure_ascii=False),
            "local_tags_json": json.dumps(sorted(set(merged_local_tags)), ensure_ascii=False),
            "notes": merged_notes,
            "audio_path": audio_path_str,
            "audio_sha256": audio_sha256,
            "audio_size_bytes": audio_size,
            "ffprobe_creation_time": ffprobe_ct,
            "transcript_dir": str(folder),
            "transcript_text": transcript_text,
            "transcript_json_path": transcript_json_path,
            "transcription_job_dir": merged_job,
            "synced_at": existing["synced_at"] if (existing and existing.get("synced_at")) else now,
            "updated_at": now,
            "deleted_remotely_at": "",
        }

        # Write manifest.json inside recording folder for portable chain-of-custody
        manifest_path = folder / "manifest.json"
        manifest_payload = {k: v for k, v in record.items() if k != "transcript_text"}
        manifest_path.write_text(json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        with self._connect() as conn:
            cols = list(record.keys())
            placeholders = ", ".join("?" for _ in cols)
            updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "recording_id")
            conn.execute(
                f"INSERT INTO recordings ({', '.join(cols)}) VALUES ({placeholders}) "
                f"ON CONFLICT(recording_id) DO UPDATE SET {updates}",
                [record[c] for c in cols],
            )
            self._sync_fts(conn, record)

        return self._row_to_public(record)

    def mark_deleted_remotely(self, recording_id: str) -> dict[str, Any] | None:
        """Flag a recording as removed from cloud while preserving all local files intact."""
        existing = self.get_recording_raw(recording_id)
        if not existing:
            return None
        if existing.get("deleted_remotely_at"):
            return self._row_to_public(existing)
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE recordings SET deleted_remotely_at = ?, updated_at = ? WHERE recording_id = ?",
                (now, now, recording_id),
            )
        updated = self.get_recording_raw(recording_id)
        if updated and updated.get("transcript_dir"):
            mpath = Path(updated["transcript_dir"]) / "manifest.json"
            if mpath.exists():
                try:
                    mdata = json.loads(mpath.read_text(encoding="utf-8"))
                    mdata["deleted_remotely_at"] = now
                    mdata["updated_at"] = now
                    mpath.write_text(json.dumps(mdata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                except Exception:
                    pass
        return self._row_to_public(updated) if updated else None

    def get_recording_raw(self, recording_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM recordings WHERE recording_id = ? OR share_id = ?",
                (recording_id, recording_id),
            ).fetchone()
        return dict(row) if row else None

    def get_recording(self, recording_id: str) -> dict[str, Any] | None:
        raw = self.get_recording_raw(recording_id)
        if not raw:
            return None
        pub = self._row_to_public(raw)
        self.policy.ensure_recording_allowed(
            account=pub.get("account"),
            recording_id=pub.get("recording_id"),
            title=pub.get("title"),
            labels=pub.get("labels", []) + pub.get("local_tags", []),
            transcript_text=raw.get("transcript_text", ""),
        )
        return self.policy.redact_recording_dict(pub)

    def load_transcript(self, recording_id: str) -> dict[str, Any] | None:
        raw = self.get_recording_raw(recording_id)
        if not raw:
            return None
        tpath = raw.get("transcript_json_path")
        if not tpath or not Path(tpath).exists():
            return None
        return json.loads(Path(tpath).read_text(encoding="utf-8"))

    def list_recordings(
        self,
        *,
        account: str | None = None,
        source: str | None = None,
        label: str | None = None,
        since: str | None = None,
        until: str | None = None,
        include_deleted_remotely: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if account:
            clauses.append("(LOWER(account) = LOWER(?) OR LOWER(account_email) = LOWER(?))")
            params.extend([account, account])
        if source:
            clauses.append("source = ?")
            params.append(source)
        if not include_deleted_remotely:
            clauses.append("(deleted_remotely_at IS NULL OR deleted_remotely_at = '')")
        since_ep = _parse_date_bound(since, end_of_day=False)
        until_ep = _parse_date_bound(until, end_of_day=True)
        if since_ep is not None:
            clauses.append("created_epoch >= ?")
            params.append(since_ep)
        if until_ep is not None:
            clauses.append("created_epoch <= ?")
            params.append(until_ep)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM recordings {where} ORDER BY created_epoch DESC, updated_at DESC"
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        results: list[dict[str, Any]] = []
        lbl_low = label.strip().lower() if label else None
        for row in rows:
            pub = self._row_to_public(row)
            all_labels = [x.lower() for x in (pub["labels"] + pub["local_tags"])]
            if lbl_low and lbl_low not in all_labels:
                continue
            if self.policy.is_recording_ignored(
                account=pub["account"],
                recording_id=pub["recording_id"],
                title=pub["title"],
                labels=pub["labels"] + pub["local_tags"],
                transcript_text=row.get("transcript_text", ""),
            ):
                continue
            results.append(self.policy.redact_recording_dict(pub))

        return results[offset : offset + max(1, limit)]

    def search_vault(
        self,
        query: str,
        *,
        account: str | None = None,
        since: str | None = None,
        until: str | None = None,
        label: str | None = None,
        speaker: str | None = None,
        regex: bool = False,
        context_turns: int = 1,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Search across all vaulted recordings using SQLite FTS5 or regex."""
        q = query.strip()
        if not q:
            return []

        since_ep = _parse_date_bound(since, end_of_day=False)
        until_ep = _parse_date_bound(until, end_of_day=True)

        with self._connect() as conn:
            if regex:
                rows = [dict(r) for r in conn.execute("SELECT * FROM recordings ORDER BY created_epoch DESC").fetchall()]
                rx = re.compile(q, re.IGNORECASE)
            else:
                # Safe FTS5 query quoting unless user supplied explicit FTS operators
                fts_q = q if any(op in q for op in (" AND ", " OR ", " NOT ", '"', "*")) else f'"{q.replace(chr(34), "")}"'
                try:
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            """
                            SELECT r.* FROM recordings_fts f
                            JOIN recordings r ON r.recording_id = f.recording_id
                            WHERE recordings_fts MATCH ?
                            ORDER BY bm25(recordings_fts), r.created_epoch DESC
                            """,
                            (fts_q,),
                        ).fetchall()
                    ]
                except sqlite3.OperationalError:
                    like = f"%{q}%"
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            """
                            SELECT * FROM recordings
                            WHERE title LIKE ? OR transcript_text LIKE ? OR notes LIKE ?
                            ORDER BY created_epoch DESC
                            """,
                            (like, like, like),
                        ).fetchall()
                    ]
                rx = re.compile(re.escape(q), re.IGNORECASE)

        matches: list[dict[str, Any]] = []
        acct_low = account.strip().lower() if account else None
        lbl_low = label.strip().lower() if label else None
        spk_low = speaker.strip().lower() if speaker else None

        for row in rows:
            if acct_low and row["account"].lower() != acct_low and row["account_email"].lower() != acct_low:
                continue
            if since_ep is not None and float(row["created_epoch"] or 0) < since_ep:
                continue
            if until_ep is not None and float(row["created_epoch"] or 0) > until_ep:
                continue

            pub = self._row_to_public(row)
            all_labels = [x.lower() for x in (pub["labels"] + pub["local_tags"])]
            if lbl_low and lbl_low not in all_labels:
                continue

            if self.policy.is_recording_ignored(
                account=pub["account"],
                recording_id=pub["recording_id"],
                title=pub["title"],
                labels=pub["labels"] + pub["local_tags"],
                transcript_text=row.get("transcript_text", ""),
            ):
                continue

            # Check turn-level hits if transcript JSON exists
            turn_hits: list[dict[str, Any]] = []
            t_data = self.load_transcript(pub["recording_id"])
            turns = t_data.get("turns", []) if isinstance(t_data, dict) else []
            for idx, turn in enumerate(turns):
                if spk_low and spk_low not in str(turn.get("speaker", "")).lower():
                    continue
                if rx.search(str(turn.get("text", ""))):
                    lo = max(0, idx - max(0, context_turns))
                    hi = min(len(turns), idx + max(0, context_turns) + 1)
                    ctx = [
                        {
                            "turn_index": t["turn_index"],
                            "speaker": self.policy.redact_text(t["speaker"]),
                            "start_display": t["start_display"],
                            "end_display": t["end_display"],
                            "text": self.policy.redact_text(t["text"]),
                        }
                        for t in turns[lo:hi]
                    ]
                    turn_hits.append(
                        {
                            "turn_index": turn["turn_index"],
                            "speaker": self.policy.redact_text(turn["speaker"]),
                            "start_ms": turn["start_ms"],
                            "end_ms": turn["end_ms"],
                            "start_display": turn["start_display"],
                            "end_display": turn["end_display"],
                            "text": self.policy.redact_text(turn["text"]),
                            "context": ctx,
                        }
                    )
                    if len(turn_hits) >= 5:
                        break

            haystack = f"{row['title']}\n{row['transcript_text']}\n{row['notes']}"
            if regex and not turn_hits and not rx.search(haystack):
                continue
            if spk_low and not turn_hits:
                continue

            red_pub = self.policy.redact_recording_dict(pub)
            red_pub["hit_count"] = len(turn_hits)
            red_pub["turn_hits"] = turn_hits
            matches.append(red_pub)
            if len(matches) >= limit:
                break

        return matches

    def import_local_audio(
        self,
        source_path: Path | str,
        *,
        title: str | None = None,
        account: str = "local",
        tags: list[str] | None = None,
        notes: str = "",
        transcript_text: str | None = None,
        copy_file: bool = True,
    ) -> dict[str, Any]:
        """Import an external audio file (from any device) into the local vault."""
        src = Path(source_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"Audio file not found: {src}")
        if src.suffix.lower() not in SUPPORTED_AUDIO_EXTS:
            raise ValueError(
                f"Unsupported audio extension {src.suffix!r}. Supported: {sorted(SUPPORTED_AUDIO_EXTS)}"
            )

        probed = probe_audio(src)
        file_title = title or src.stem.replace("_", " ")
        created_at = probed.get("creation_time") or dt.datetime.fromtimestamp(
            src.stat().st_mtime, tz=dt.timezone.utc
        ).isoformat().replace("+00:00", "Z")
        try:
            created_epoch = dt.datetime.fromisoformat(created_at.replace("Z", "+00:00")).timestamp()
        except Exception:
            created_epoch = src.stat().st_mtime

        sha = compute_sha256(src)
        # Deterministic ID from SHA-256 prefix so re-importing the exact same file is idempotent
        rec_id = f"local-{sha[:16]}"
        folder = self.recording_folder(account, rec_id, file_title, created_at)

        if copy_file:
            dest_audio = folder / f"{sanitize_filename(file_title)}{src.suffix.lower()}"
            if not dest_audio.exists() or compute_sha256(dest_audio) != sha:
                shutil.copy2(src, dest_audio)
            final_audio = dest_audio
        else:
            final_audio = src

        transcript_payload = None
        if transcript_text:
            transcript_payload = {
                "languages": ["en-US"],
                "word_count": len(transcript_text.split()),
                "turn_count": 1,
                "turns": [
                    {
                        "turn_index": 0,
                        "speaker_id": 1,
                        "speaker": "Speaker 1",
                        "start_ms": 0,
                        "end_ms": int(probed.get("duration_seconds", 0) * 1000),
                        "start_display": "00:00:00.000",
                        "end_display": format_duration(probed.get("duration_seconds", 0)),
                        "text": transcript_text.strip(),
                    }
                ],
                "words": [],
                "text": transcript_text.strip(),
                "plain_text": transcript_text.strip(),
            }

        meta = {
            "recording_id": rec_id,
            "share_id": rec_id,
            "url": "",
            "title": file_title,
            "created_at": created_at,
            "created_epoch": created_epoch,
            "duration_seconds": probed.get("duration_seconds", 0.0),
            "location": "",
            "share_state": "local_only",
            "speakers": {},
            "labels": [],
        }
        return self.upsert_recording(
            meta,
            account=account,
            source="local_import",
            audio_path=final_audio,
            transcript=transcript_payload,
            notes=notes,
            local_tags=tags or ["local-import"],
        )

    def update_local_metadata(
        self,
        recording_id: str,
        *,
        add_tags: list[str] | None = None,
        remove_tags: list[str] | None = None,
        notes: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        raw = self.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found in local vault.")
        tags = set(json.loads(raw.get("local_tags_json") or "[]"))
        for t in add_tags or []:
            if t.strip():
                tags.add(t.strip())
        for t in remove_tags or []:
            tags.discard(t.strip())
        new_notes = raw["notes"] if notes is None else notes
        new_title = raw["title"] if title is None else title
        now = _now_iso()
        raw["local_tags_json"] = json.dumps(sorted(tags), ensure_ascii=False)
        raw["notes"] = new_notes
        raw["title"] = new_title
        raw["updated_at"] = now
        with self._connect() as conn:
            conn.execute(
                "UPDATE recordings SET local_tags_json=?, notes=?, title=?, updated_at=? WHERE recording_id=?",
                (raw["local_tags_json"], new_notes, new_title, now, raw["recording_id"]),
            )
            self._sync_fts(conn, raw)
        return self._row_to_public(raw)

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM recordings").fetchone()[0]
            with_audio = conn.execute("SELECT COUNT(*) FROM recordings WHERE audio_path != ''").fetchone()[0]
            with_transcript = conn.execute("SELECT COUNT(*) FROM recordings WHERE transcript_text != ''").fetchone()[0]
            deleted_remotely = conn.execute("SELECT COUNT(*) FROM recordings WHERE deleted_remotely_at != ''").fetchone()[0]
            total_dur = conn.execute("SELECT COALESCE(SUM(duration_seconds), 0) FROM recordings").fetchone()[0]
            by_acct = [
                {"account": r[0], "count": r[1]}
                for r in conn.execute("SELECT account, COUNT(*) FROM recordings GROUP BY account").fetchall()
            ]
        return {
            "vault_dir": str(self.vault_dir),
            "db_path": str(self.db_path),
            "total_recordings": int(total),
            "with_local_audio": int(with_audio),
            "with_transcript": int(with_transcript),
            "deleted_remotely_preserved": int(deleted_remotely),
            "total_duration_seconds": round(float(total_dur), 2),
            "total_duration_display": format_duration(float(total_dur)),
            "by_account": by_acct,
        }

    def _row_to_public(self, row: dict[str, Any]) -> dict[str, Any]:
        dur = float(row.get("duration_seconds") or 0.0)
        labels = json.loads(row.get("labels_json") or "[]")
        local_tags = json.loads(row.get("local_tags_json") or "[]")
        speakers = json.loads(row.get("speakers_json") or "{}")
        return {
            "recording_id": row["recording_id"],
            "account": row["account"],
            "account_email": row.get("account_email", ""),
            "source": row.get("source", "google_recorder"),
            "share_id": row.get("share_id", ""),
            "url": row.get("url", ""),
            "title": row.get("title", ""),
            "created_at": row.get("created_at", ""),
            "created_epoch": float(row.get("created_epoch") or 0.0),
            "duration_seconds": dur,
            "duration_display": format_duration(dur),
            "location": row.get("location", ""),
            "share_state": row.get("share_state", "private"),
            "speakers": speakers,
            "labels": labels,
            "local_tags": local_tags,
            "is_favorite": "favorite" in {x.lower() for x in labels},
            "notes": row.get("notes", ""),
            "audio_path": row.get("audio_path", ""),
            "audio_sha256": row.get("audio_sha256", ""),
            "audio_size_bytes": int(row.get("audio_size_bytes") or 0),
            "ffprobe_creation_time": row.get("ffprobe_creation_time", ""),
            "transcript_dir": row.get("transcript_dir", ""),
            "transcript_json_path": row.get("transcript_json_path", ""),
            "has_transcript": bool(row.get("transcript_text")),
            "transcription_job_dir": row.get("transcription_job_dir", ""),
            "synced_at": row.get("synced_at", ""),
            "updated_at": row.get("updated_at", ""),
            "deleted_remotely_at": row.get("deleted_remotely_at", ""),
        }

    # ------------------------------------------------------------------
    # Long-Form Safe-Vault Checkpoints & Real-Time Streaming Snapshots
    # ------------------------------------------------------------------

    def flush_live_transcript_snapshot(
        self,
        recording_id: str,
        transcript: dict[str, Any],
        *,
        speakers: dict[str, str] | None = None,
        longform_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically update live transcript exports, FTS5 search index, and manifest without re-hashing audio."""
        raw = self.get_recording_raw(recording_id)
        if not raw:
            raise LookupError(f"Recording {recording_id!r} not found in local vault.")
        title = str(raw.get("title") or "Untitled")
        folder = (
            Path(str(raw["transcript_dir"]))
            if raw.get("transcript_dir") and Path(str(raw["transcript_dir"])).exists()
            else self.recording_folder(str(raw["account"]), str(raw["recording_id"]), title, str(raw.get("created_at") or ""))
        )
        clean_transcript = {k: v for k, v in transcript.items() if k != "raw_jspb"}
        t_json = folder / "transcript.json"
        tmp_json = folder / "transcript.json.tmp"
        tmp_json.write_text(json.dumps(clean_transcript, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp_json, t_json)

        for ext, fmt_name in ((".txt", "text"), (".md", "markdown"), (".srt", "srt")):
            target = folder / f"transcript{ext}"
            tmp_f = folder / f"transcript{ext}.tmp"
            tmp_f.write_text(format_transcript(clean_transcript, fmt_name, title=title), encoding="utf-8")
            os.replace(tmp_f, target)

        now = _now_iso()
        transcript_text = str(clean_transcript.get("text") or clean_transcript.get("plain_text") or "")
        merged_speakers = speakers if speakers is not None else json.loads(raw.get("speakers_json") or "{}")
        speakers_json = json.dumps(merged_speakers or {}, ensure_ascii=False)

        raw["transcript_text"] = transcript_text
        raw["transcript_json_path"] = str(t_json)
        raw["transcript_dir"] = str(folder)
        raw["speakers_json"] = speakers_json
        raw["updated_at"] = now

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE recordings
                SET transcript_text = ?, transcript_json_path = ?, transcript_dir = ?,
                    speakers_json = ?, updated_at = ?
                WHERE recording_id = ?
                """,
                (transcript_text, str(t_json), str(folder), speakers_json, now, raw["recording_id"]),
            )
            self._sync_fts(conn, raw)

        manifest_path = folder / "manifest.json"
        manifest_payload: dict[str, Any] = {}
        if manifest_path.is_file():
            try:
                loaded_m = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded_m, dict):
                    manifest_payload = loaded_m
            except Exception:
                manifest_payload = {}
        if not manifest_payload:
            manifest_payload = {k: v for k, v in raw.items() if k != "transcript_text"}
        manifest_payload["speakers_json"] = speakers_json
        manifest_payload["transcript_json_path"] = str(t_json)
        manifest_payload["updated_at"] = now
        if longform_meta is not None:
            manifest_payload["longform_checkpoint"] = longform_meta
        tmp_m = folder / "manifest.json.tmp"
        tmp_m.write_text(json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp_m, manifest_path)
        return self._row_to_public(raw)

    def get_longform_job(self, recording_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM longform_transcription_jobs WHERE recording_id = ?",
                (recording_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_longform_chunks(self, recording_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM longform_transcription_chunks WHERE recording_id = ? ORDER BY chunk_index ASC",
                (recording_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_longform_job(self, job: dict[str, Any]) -> None:
        cols = [
            "recording_id",
            "audio_sha256",
            "chunk_seconds",
            "overlap_seconds",
            "total_chunks",
            "completed_chunks",
            "status",
            "profile",
            "precision",
            "label_style",
            "params_hash",
            "genesis_sha256",
            "chain_head_sha256",
            "last_completed_end_ms",
            "jsonl_path",
            "started_at",
            "updated_at",
            "completed_at",
            "error",
        ]
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "recording_id")
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO longform_transcription_jobs ({', '.join(cols)}) VALUES ({placeholders}) "
                f"ON CONFLICT(recording_id) DO UPDATE SET {updates}",
                [job[c] for c in cols],
            )

    def save_longform_chunk_and_advance_job(
        self,
        chunk: dict[str, Any],
        *,
        completed_chunks: int,
        chain_head_sha256: str,
        last_completed_end_ms: int,
        updated_at: str,
    ) -> None:
        cols = [
            "recording_id",
            "chunk_index",
            "start_ms",
            "end_ms",
            "audio_chunk_sha256",
            "turns_sha256",
            "prev_chain_sha256",
            "chain_sha256",
            "turn_count",
            "word_count",
            "turns_json",
            "speakers_json",
            "created_at",
        ]
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in ("recording_id", "chunk_index"))
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO longform_transcription_chunks ({', '.join(cols)}) VALUES ({placeholders}) "
                f"ON CONFLICT(recording_id, chunk_index) DO UPDATE SET {updates}",
                [chunk[c] for c in cols],
            )
            conn.execute(
                """
                UPDATE longform_transcription_jobs
                SET completed_chunks = ?, chain_head_sha256 = ?, last_completed_end_ms = ?,
                    status = 'in_progress', updated_at = ?, error = ''
                WHERE recording_id = ?
                """,
                (int(completed_chunks), chain_head_sha256, int(last_completed_end_ms), updated_at, chunk["recording_id"]),
            )

    def reset_longform_job(self, recording_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM longform_transcription_chunks WHERE recording_id = ?", (recording_id,))
            conn.execute("DELETE FROM longform_transcription_jobs WHERE recording_id = ?", (recording_id,))
