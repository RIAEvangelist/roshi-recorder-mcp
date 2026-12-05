---
name: roshi-recorder-mcp
description: Connect to Google Recorder (recorder.google.com) and a local SHA-256 audio vault across multiple accounts. Search transcripts and audio tags, play recordings or listen to exact timestamped/phrase sections, extract MP3/WAV/M4A clips, crash-safe bulk sync with non-destructive deletion preservation, watch for new/updated/removed recordings to trigger automations or local GPU transcription, import external audio from any device, and enforce lockable privacy/redaction policies. Use when the user asks to search, listen to, clip, download, sync, watch, organize, or archive Google Recorder or voice-note recordings.
---

# Roshi's Recorder MCP

Connects Antigravity (and any MCP client such as Claude Code, Claude Desktop, OpenAI Codex, or Cursor) directly to **Google Recorder (`recorder.google.com`)** via its live `pixelrecorder-pa.clients6.google.com` RPC protocol plus a crash-safe, SHA-256 verified **local SQLite FTS5 vault (`~/RoshiRecordings/`)**.

## 1. Connect Accounts & Verify Readiness

- **Diagnostics**: Call `recorder_doctor()` to inspect browser availability, FFmpeg, connected accounts, vault stats, watcher status, and `roshi-transcription-mcp` bridge readiness.
- **Sign in once**: Call `connect_account(alias="personal", authuser=0)` to launch an isolated Chrome/Edge profile at `~/.roshi-recorder-mcp/accounts/<alias>/browser_profile` so the user can sign into `recorder.google.com` once. Subsequent session expirations refresh silently in headless mode (`refresh_account_session`).
- **Multi-account management & labels**: Connect additional accounts with separate aliases and/or `authuser` indices (`?authuser=0`, `?authuser=1`, ...; never `/u/N/`). Use `manage_accounts(action="list"|"set_default"|"add_label"|"remove_label"|"remove", account=..., label=...)` to attach custom labels (e.g. `"personal"`, `"work"`, `"field"`), switch defaults, or disconnect credentials without deleting local vault audio. Any tool's `account` parameter—or `ROSHI_ACCOUNT` / `AGY_ACCOUNT` env vars when `account` is omitted—matches by alias, email, or custom label (case-insensitive). Full CLI parity via `roshi-recorder-cli accounts list|default|label|unlabel|remove`.

## 2. Search, Read & Inspect Transcripts

- **List recordings**: `list_recordings(account=..., source="auto"|"cloud"|"vault", favorites_only=..., label=..., since=..., until=..., limit=50)`
- **Search across all recordings**: `search_recordings(query, source="both"|"vault"|"cloud", audio_tags=["SPEECH","TELEPHONE","LAUGHTER"], since=..., until=..., speaker=..., regex=..., context_turns=1)`
  - Prefer `source="vault"` (or `"both"`) when recordings are synced locally for instant offline SQLite FTS5 + regex + speaker + `±N` context-turn search.
- **Search inside one recording**: `search_in_recording(recording_id, query, regex=..., context_turns=1)` returns exact `start_ms`/`end_ms` hits ready for clipping or playback.
- **Read full transcript**: `get_transcript(recording_id, format="structured"|"markdown"|"text"|"srt"|"vtt"|"words", include_words=False)`
- **Sound events & waveform**: `get_audio_tags(recording_id, include_waveform=False)` returns Google Recorder's sound-event timeline (`SPEECH`, `MUSIC`, `LAUGHTER`, `APPLAUSE`, `TELEPHONE`, `KNOCK`, etc.).

## 3. Play Audio, Listen to Sections & Extract Clips

- **Play full recording**: `play_recording(recording_id, open_player=True)` (auto-downloads `.m4a` to the vault if not yet local).
- **Listen to any section**: `listen_to_section(recording_id, start_time="01:10", end_time="01:35", open_player=True)` OR pass `start_turn_index`/`end_turn_index` OR pass `query="exact phrase"` with `pad_seconds=2.0`. Cuts a clean clip, launches it in the OS audio player, and returns the surrounding transcript excerpt.
- **Extract evidence/review clips**: `extract_audio_clip(recording_id, start_time=..., end_time=..., output_format="mp3"|"wav"|"m4a", normalize=False)`

## 4. Crash-Safe Bulk Sync, External Audio Import & GPU Transcription

- **Download one recording**: `download_recording(recording_id, account=..., skip_existing=True)` atomically downloads `.m4a` + `transcript.json/.txt/.md/.srt` + `audio_tags.json` + SHA-256 `manifest.json`.
- **Incremental multi-account sync**: `sync_recordings(account=..., all_accounts=False, auto_transcribe=False, transcribe_profile="dual")`
  - Never deletes local files if a recording disappears from `recorder.google.com` — preserves the local copy, sets `deleted_remotely_at`, and reports it in `removed_remotely`.
- **Import external audio from any device**: `import_local_recording(audio_path, title=..., tags=[...], notes=...)`
  - `recorder.google.com` does not expose a web upload/create-recording endpoint; `import_local_recording` brings external `.m4a`/`.mp3`/`.wav`/`.flac`/`.ogg` files into the exact same searchable local vault with SHA-256 hashing and `ffprobe` timestamps.
- **Local GPU court-grade transcription handoff**: `transcribe_recording(recording_id, profile="fast"|"dual"|"court", precision="auto"|"f32"|"bf16"|"f16"|"q8_0"|"q6_k"|"q4_k", include_whisper=False, device="auto"|"cuda:0"|"cpu", language=None, roster=[...], roster_file=None, label_style="court_standard"|"title_and_name"|"name_only"|"title_only", update_vault_transcript=True)` hands the vaulted audio directly to `roshi-transcription-mcp` (Nemotron-3-Diarization + Whisper `large-v3` / Parakeet TDT v3 / Nemotron-3.5) and indexes the upgraded speaker-diarized turns back into the vault's FTS5 search index while preserving Google's original transcript in `google_transcript.json`. The same quality parameters (`transcribe_profile`, `transcribe_precision`, `transcribe_include_whisper`, `transcribe_device`, `transcribe_language`, `transcribe_label_style`) are available on `sync_recordings` and `manage_watch_rules`.
  - If `transcribe_recording` (or `recorder_doctor` / watcher / sync) returns `status: "transcription_mcp_not_installed"`, **install and set up Roshi's Transcription MCP from `https://github.com/RIAEvangelist/roshi-transcription-mcp.git`** (clone + run `.\setup.ps1 -InstallPlugin` on Windows or `./setup.sh --install-plugin` on macOS/Linux, or `agy plugin install RIAEvangelist/roshi-transcription-mcp`), then retry `transcribe_recording`.

## 5. Watch & Trigger Automation (Field Capture -> Remote Machine)

- **Manage rules**: `manage_watch_rules(action="add"|"list"|"toggle"|"delete", name=..., rule_action="sync"|"transcribe"|"antigravity_task"|"command", event_types=["recording_added","recording_updated","recording_removed","transcript_matched"], title_contains=..., transcript_contains=..., regex=..., label=..., min_duration_seconds=..., cooldown_seconds=10.0)`
  - Ideal for remote field-note or evidence workflows: record on Pixel in the field -> remote workstation logged into the same Google account automatically archives SHA-256 copies, transcribes on local GPU, kicks off an Antigravity task, or alerts if a recording is deleted remotely!
- **Run watcher**:
  - One-shot for `/schedule` or cron: `manage_recorder_watcher(action="run_once", dry_run=False, seed_if_empty=True)`
  - Live background daemon: `manage_recorder_watcher(action="start", poll_interval_seconds=30.0)` / `"status"` / `"stop"`

## 6. Cloud Organization, Safeguarded Mutations & Privacy Policy

- **Organize**: `rename_recording`, `manage_labels` (`"list"`, `"update_cloud"` for favorites/labels, `"update_local"` for local vault tags & notes), `rename_speaker`.
- **Safeguarded mutations**: `manage_sharing` and `delete_recording` default to `dry_run=True` (and `backup_before_delete=True`). Always confirm with the user before setting `dry_run=False`.
- **Privacy policy**: `get_privacy_policy`, `manage_ignore_list`, `manage_redaction_rules` (`ssn`, `credit_card`, `email`, `phone`, `secrets`, `bank_account`, `ipv4`, custom terms/regexes, `action="test"`). Lock/unlock via CLI (`recorder-tool.ps1 policy lock`).

## 7. Local-Only / Intranet (LAN) Hosting & Sanctuary Status Dashboard

- **Default**: Runs over `stdio` in strict `local_only` mode.
- **MCP tool**: `manage_hosting(action="status"|"enable_intranet"|"disable_intranet"|"start"|"stop"|"rotate_token", require_auth=True)` controls the built-in Sanctuary Status & Hosting Dashboard (`https://roshi.recorder.local/`) and syncs exposure with `roshi-server-manager-mcp` (`https://roshi.servers.local/`).
- **CLI**: `roshi-recorder-cli hosting status|start|stop|enable-intranet|disable-intranet|rotate-token|serve [--mcp-http --intranet]`.
- **Security**: Bearer auth (`rsh_...`, stored in `~/.roshi-recorder-mcp/hosting.json`) is enforced on all non-loopback requests in `intranet` mode; only masked previews (`rsh_...abcd`) are returned by status/tool outputs, and token reveal is strictly loopback-only.

<!-- ROSHI-ECOSYSTEM-INTEGRATION -->
<!-- ROSHI-AGENT-BOARD-HERMES-V2 -->
## Roshi / TWiN Ecosystem & Hostname (`https://roshi.recorder.local`)

- Canonical local URL: `https://roshi.recorder.local` (prefers `roshi-server-manager-mcp` at `https://roshi.servers.local` when installed; degrades cleanly standalone if declined).
- Inter-agent / inter-project / cross-machine communication: prefers `roshi-agent-board-mcp` (`https://roshi.board.local`, plus Git-backed sync boards).
- **Local AI Models (`roshi-model-manager-mcp`):** Prefers `https://roshi.models.local` for shared GPU VRAM leases and local model reuse when installed; runs standalone if declined.
- First-class support across **Hermes**, **OpenClaw**, **goose**, **Cline**, **Continue**, **VS Code / GitHub Copilot**, **Antigravity**, **Codex**, and **Claude Code**.
- Preferred sibling Roshi MCPs: `roshi-server-manager-mcp`, `roshi-transcription-mcp`, `roshi-model-manager-mcp`, `roshi-speech-mcp`.
