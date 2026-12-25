<!-- mcp-name: io.github.RIAEvangelist/roshi-recorder-mcp -->

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-recorder-mcp/">
    <img src="assets/roshi-recorder-mcp-header.png" alt="Roshi's Recorder MCP — Google Recorder & SHA-256 Local Audio Vault MCP server" width="100%">
  </a>
</p>

<h1 align="center">Roshi's Recorder MCP</h1>

<p align="center">
  <strong>Manage, Search, Play, Clip, Sync, Watch &amp; Archive Google Recorder (<code>recorder.google.com</code>) from Any AI</strong><br>
  Hermes &middot; Antigravity Plugin &middot; Claude Code &amp; Desktop Plugin &middot; OpenAI Codex Plugin &middot; Open MCP 2.x Server &middot; Standalone CLI
</p>

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-recorder-mcp/"><strong>Documentation Site</strong></a> &middot;
  <a href="https://riaevangelist.github.io/roshi-recorder-mcp/workflows.html"><strong>Field &amp; Evidence Workflows</strong></a> &middot;
  <a href="https://riaevangelist.github.io/roshi-recorder-mcp/tools.html"><strong>28 MCP Tools Reference</strong></a> &middot;
  <a href="https://github.com/RIAEvangelist/roshi-recorder-mcp"><strong>GitHub Repository</strong></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.3.3-0E7490" alt="Version 0.3.3">
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-12d9c4?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/MCP-2.x%20stdio%20%2B%20HTTP-12d9c4" alt="MCP 2.x stdio + HTTP">
  <img src="https://img.shields.io/badge/Hermes%20%7C%20Antigravity%20%7C%20Claude%20%7C%20Codex%20%7C%20VS%20Code-plugin-0E7490" alt="Multi-AI Plugin">
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-3A76F0" alt="Cross-platform">
  <img src="https://img.shields.io/badge/license-MIT-F5A623" alt="MIT License">
  <a href="https://pypi.org/project/roshi-recorder-mcp/"><img src="https://img.shields.io/pypi/v/roshi-recorder-mcp?color=00897B&label=PyPI" alt="PyPI"></a>
  <a href="https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.RIAEvangelist/roshi-recorder-mcp"><img src="https://img.shields.io/badge/MCP%20Registry-listed-38bdf8" alt="Official MCP Registry"></a>
</p>

<p align="center">
  <strong>Directories &amp; Registries:</strong>
  <a href="https://pypi.org/project/roshi-recorder-mcp/"><strong>PyPI</strong></a> &middot;
  <a href="https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.RIAEvangelist/roshi-recorder-mcp"><strong>Official MCP Registry</strong></a> &middot;
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-recorder-mcp"><strong>Glama Directory</strong></a>
</p>

<p align="center">
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-recorder-mcp">
    <img width="380" height="200" src="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-recorder-mcp/badge" alt="Roshi's Recorder MCP on Glama" />
  </a>
</p>

> **100% Local-First Software:** Installed and run locally on **your own machine, device, or private server** — never a cloud SaaS. All data, vaults, and credentials remain on hardware you control (defaults to `local_only`; optional Bearer-authenticated Intranet/LAN hosting is opt-in).

---

## Why Roshi's Recorder MCP?

Google Recorder (`recorder.google.com`) has **no official public API** and only lets you click and download recordings one by one in a browser tab. When you have dozens or hundreds of voice memos, field notes, meetings, or evidentiary recordings spread across accounts, pulling them down manually takes hours.

**Roshi's Recorder MCP** speaks directly to Google Recorder's real backend protocol (`pixelrecorder-pa.clients6.google.com` + `usercontent.recorder.google.com`) while maintaining a **crash-safe, SHA-256 verified local SQLite FTS5 vault (`~/RoshiRecordings/`)** and a **declarative watch & trigger engine**:

- **Personal Voice Notes & Second Brain**: Capture ideas on your Pixel in the field → your workstation automatically syncs, indexes full transcripts, and triggers AI summaries or Antigravity tasks.
- **Clandestine / Evidentiary Chain-of-Custody**: Every downloaded `.m4a` gets an immutable **SHA-256 digest** and `ffprobe` creation timestamp. If a recording is ever deleted remotely from `recorder.google.com`, your vault **never wipes the local copy** — it flags `deleted_remotely_at` and fires a **`recording_removed`** alert.
- **Listen & Clip in Seconds**: Jump straight to any timestamp (`01:10`–`01:35`), speaker turn, or spoken phrase (`query="watch commander"`), cut a playable `.mp3`/`.wav`/`.m4a` clip, and open it in your audio player alongside the transcript.
- **Cross-Device Local Vault Import**: `recorder.google.com` does not expose a web upload/create-recording RPC (cloud uploads are restricted to the native Pixel app). Use **`import_local_recording`** to bring audio from *any* device (iPhone, Zoom, FTR courtroom recordings, Signal voice notes, desktop mic) into the exact same searchable vault.
- **Seamless Roshi Suite Integration**: Hands off vaulted audio directly to **[Roshi's Transcription MCP](https://github.com/RIAEvangelist/roshi-transcription-mcp)** for local GPU NVIDIA Nemotron-3-Diarization + Whisper `large-v3` court-reporter PDF/DOCX transcripts, and shares the same lockable privacy/redaction & watch-trigger architecture as **[Roshi's Signal MCP](https://github.com/RIAEvangelist/roshi-signal-mcp)**.

---

## Install in Seconds

### Google Antigravity (one command)

```bash
agy plugin install RIAEvangelist/roshi-recorder-mcp
```

Installs **all 28 MCP tools**, the **`roshi-recorder-mcp` skill**, and **bundled safety rules**, bootstrapping an isolated Python environment automatically on first launch via [`bootstrap_mcp.py`](./bootstrap_mcp.py).

### Windows / macOS / Linux (local clone)

```powershell
# Windows (PowerShell)
git clone https://github.com/RIAEvangelist/roshi-recorder-mcp.git
cd roshi-recorder-mcp
.\setup.ps1 -InstallPlugin
```

```bash
# macOS / Linux
git clone https://github.com/RIAEvangelist/roshi-recorder-mcp.git
cd roshi-recorder-mcp
./setup.sh --install-plugin
```

---

## Works with Every Major AI Client

| AI Client / Environment | Integration | Setup |
| --- | --- | --- |
| **Google Antigravity** (App, CLI, IDE) | Native Plugin (MCP + Skill + Rules) | `agy plugin install RIAEvangelist/roshi-recorder-mcp` |
| **Claude Code & Claude Desktop** | Native Plugin (`.claude-plugin/`) or `uvx` | `claude mcp add roshi-recorder-mcp -- uvx roshi-recorder-mcp` |
| **OpenAI Codex** (CLI & App) | Native Plugin (`.codex-plugin/`) or `uvx` | Add `[mcp_servers.roshi-recorder-mcp]` to `~/.codex/config.toml` |
| **Cursor / Windsurf / Zed / Gemini CLI** | Standard MCP 2.x stdio server | `command: "uvx"`, `args: ["roshi-recorder-mcp"]` |
| **Docker / Glama** | Containerized MCP stdio image | `docker build -t roshi-recorder-mcp .` |
| **Standalone CLI (No AI required)** | PowerShell / Python CLI | `.\recorder-tool.ps1 <cmd>` or `roshi-recorder-cli <cmd>` |

<details>
<summary><strong>Copy-paste MCP configs (uvx / Codex / Claude Desktop / Cursor)</strong></summary>

**JSON MCP config (Claude Desktop, Cursor, Windsurf, Gemini CLI):**
```json
{
  "mcpServers": {
    "roshi-recorder-mcp": {
      "command": "uvx",
      "args": ["roshi-recorder-mcp"]
    }
  }
}
```

**OpenAI Codex (`~/.codex/config.toml`):**
```toml
[mcp_servers.roshi-recorder-mcp]
command = "uvx"
args = ["roshi-recorder-mcp"]
```

</details>

---

## Capabilities at a Glance

| Capability | Tools |
| --- | --- |
| **Multi-account persistent Chrome/Edge auth, custom labels, env selection & silent headless refresh** | `connect_account`, `list_accounts`, `manage_accounts`, `refresh_account_session`, `recorder_doctor` |
| **Browse, read & search transcripts + audio tags (cloud + instant FTS5 vault)** | `list_recordings`, `get_recording`, `get_transcript`, `get_audio_tags`, `search_recordings`, `search_in_recording` |
| **Crash-safe bulk sync, SHA-256 chain-of-custody & external audio import** | `download_recording`, `sync_recordings`, `import_local_recording`, `transcribe_recording` |
| **Play full audio, jump to spoken phrases & cut MP3/WAV/M4A clips** | `play_recording`, `listen_to_section`, `extract_audio_clip` |
| **Cloud organization, speaker naming & safeguarded sharing/deletion** | `rename_recording`, `manage_labels`, `rename_speaker`, `manage_sharing`, `delete_recording` |
| **Lockable local privacy policy (ignore lists + PII/custom redaction)** | `get_privacy_policy`, `manage_ignore_list`, `manage_redaction_rules` |
| **Declarative watch & trigger engine (added/updated/removed/matched)** | `manage_watch_rules`, `manage_recorder_watcher` |
| **Local-Only / Intranet (LAN) hosting, Sanctuary Status Dashboard & Streamable HTTP MCP** | `manage_hosting` (`https://roshi.recorder.local/`) |

---

## Watch & Trigger Automations (Field Capture → Workstation)

Record on your Pixel phone in the field, and let a remote computer signed into the same Google account automatically react:

- **Events**: `recording_added`, `recording_updated`, `recording_removed`, `transcript_matched`
- **Matchers**: `account`, `title_contains`, `transcript_contains`, `regex`, `label`, `min_duration_seconds`, `max_duration_seconds`, `cooldown_seconds`
- **Actions**:
  - `sync`: Immediately download `.m4a` + transcript + SHA-256 hash into `~/RoshiRecordings/`
  - `transcribe`: Sync and run local GPU `roshi-transcription-mcp` (`fast` / `dual` / `court`)
  - `antigravity_task`: Spawn an Antigravity conversation via `ConversationService`
  - `command`: Run any shell, webhook, Codex, or Signal notification script with redacted `RECORDER_*` environment variables

Run one-shot checks with `/schedule` or cron (`manage_recorder_watcher(action="run_once")`), or start the live polling loop (`manage_recorder_watcher(action="start", poll_interval_seconds=30)`).

---

## Can You Upload Audio to `recorder.google.com`?

**Honestly: no — Google does not expose any upload or create-recording RPC on `recorder.google.com`.** Inspection of the live Google Recorder web frontend confirms its backend only implements `PlaybackService` (16 methods) and `EditingService` (9 methods); cloud recording creation is restricted to the native Pixel/Android app.

**How Roshi's Recorder MCP solves cross-device audio anyway:** Call `import_local_recording(audio_path=..., title=..., tags=[...])` to ingest `.m4a`, `.mp3`, `.wav`, `.flac`, or `.ogg` files from *any* device into `~/RoshiRecordings/local/` — giving external recordings the exact same SHA-256 vault manifest, SQLite FTS5 search, section clipping, playback, and local GPU Nemotron transcription handoff.

---

## Security & Trust Boundary

- **Zero credential leakage**: Session cookies (`SAPISID`, `__Secure-1PAPISID`, `__Secure-3PAPISID`) stay private inside `~/.roshi-recorder-mcp/accounts/<alias>/` (mode `0600` on POSIX) and are never returned in tool outputs.
- **Safeguarded mutations**: `delete_recording` and `manage_sharing` mutations default to `dry_run=True` (and `backup_before_delete=True`).
- **Lockable privacy policy**: Run `.\recorder-tool.ps1 policy lock` (or `roshi-recorder-cli policy lock`) so MCP tools can add stricter ignore/redaction rules but cannot weaken or remove protections until unlocked from your terminal.
- **Non-destructive sync**: Cloud deletions never erase local vault evidence; recordings are stamped with `deleted_remotely_at`.

---

## Standalone CLI Quick Reference

All CLI commands work across Antigravity, Hermes, OpenClaw, Codex, Claude Code, and plain terminals. Target any account by **alias**, **email**, or **custom label** via `--account` or `ROSHI_ACCOUNT` / `AGY_ACCOUNT`:

```powershell
.\recorder-tool.ps1 doctor
.\recorder-tool.ps1 auth login --alias personal
.\recorder-tool.ps1 accounts list
.\recorder-tool.ps1 accounts label personal field
.\recorder-tool.ps1 accounts default work
.\recorder-tool.ps1 accounts unlabel personal field
.\recorder-tool.ps1 accounts remove old-account
$env:ROSHI_ACCOUNT = "work"; .\recorder-tool.ps1 list --favorites
.\recorder-tool.ps1 sync --all
.\recorder-tool.ps1 search "watch commander" --source both
.\recorder-tool.ps1 listen <recording_id> --query "coercive control"
.\recorder-tool.ps1 clip <recording_id> --start 01:10 --end 01:35 --format mp3
.\recorder-tool.ps1 import-local "C:\path\to\voice_memo.m4a" --tag field-note
.\recorder-tool.ps1 transcribe <recording_id> --profile court --precision bf16 --whisper
.\recorder-tool.ps1 policy lock
.\recorder-tool.ps1 watch daemon --interval 30
.\recorder-tool.ps1 hosting status
.\recorder-tool.ps1 hosting start
.\recorder-tool.ps1 hosting enable-intranet
.\recorder-tool.ps1 hosting disable-intranet
.\recorder-tool.ps1 hosting rotate-token
.\recorder-tool.ps1 hosting serve --mcp-http --intranet
```

## Local-Only / Intranet Hosting & Sanctuary Status Dashboard (`https://roshi.recorder.local/`)

Roshi's Recorder MCP runs over **`stdio`** by default in strict **`local_only`** mode, and includes an opt-in **Sanctuary Status & Hosting Dashboard** at `https://roshi.recorder.local/` plus optional **Streamable HTTP MCP** hosting for peer devices on your private LAN:

- **MCP tool**: `manage_hosting(action="status"|"enable_intranet"|"disable_intranet"|"start"|"stop"|"rotate_token", require_auth=True)`
- **Bearer Auth Guard**: Enabling `intranet` automatically generates an `rsh_...` Bearer token stored with `0600` permissions in `~/.roshi-recorder-mcp/hosting.json`. Non-loopback requests require `Authorization: Bearer <token>`, status calls expose only masked previews (`rsh_...abcd`), and token reveal is strictly loopback-only.
- **Central Control Plane**: Automatically registers and syncs live exposure (`local_only` / `intranet`) with **Roshi's Server Manager** (`https://roshi.servers.local/`).

## License

MIT — see [LICENSE](./LICENSE).

<!-- mcp-name: io.github.RIAEvangelist/roshi-recorder-mcp -->

<!-- ROSHI-ECOSYSTEM-INTEGRATION -->
<!-- ROSHI-AGENT-BOARD-HERMES-V2 -->
## Roshi & TWiN Local MCP Ecosystem (`https://roshi.recorder.local`)

- **First-Class Open-Source & Local AI Support:** Works out of the box with **Hermes**, **OpenClaw**, **goose**, **Cline**, **Continue**, **VS Code / GitHub Copilot**, **Ollama / local open-source stacks**, **Antigravity**, **Codex**, and **Claude Code** via standard `stdio` MCP (`bootstrap_mcp.py`) with zero vendor lock-in.
- **Canonical Local URL:** `https://roshi.recorder.local` (registered automatically via `roshi-server-manager-mcp`)
- **Server Manager Preference (`roshi-server-manager-mcp`):** Automatically detects and registers with `https://roshi.servers.local` whenever installed, and proceeds gracefully standalone if you opt not to install it.
- **Agent Board Preference (`roshi-agent-board-mcp`):** Prefers `https://roshi.board.local` (plus optional Git-backed sync boards) for all inter-task, inter-project, inter-agent, inter-system, and cross-machine/team communication, notifications, handoffs, and resource locks.
- **Local AI Models (`roshi-model-manager-mcp`):** Prefers `https://roshi.models.local` for shared GPU VRAM leases and local model reuse when installed; runs standalone if declined.
- **Preferred Sibling Roshi MCPs:** `roshi-server-manager-mcp`, `roshi-transcription-mcp`, `roshi-model-manager-mcp`, `roshi-speech-mcp`

### Multi-Host Install (Hermes · VS Code / GitHub Copilot · OpenClaw · goose · Antigravity · Codex · Claude Code)

- **Nous Research Hermes Agent** (`config.yaml`):
  ```yaml
  mcp_servers:
    roshi-recorder-mcp:
      command: python
      args: ["bootstrap_mcp.py"]
  ```
- **VS Code / GitHub Copilot** (`.vscode/mcp.json` included in this repo):
  ```json
  {
    "servers": {
      "roshi-recorder-mcp": {
        "type": "stdio",
        "command": "python",
        "args": ["bootstrap_mcp.py"]
      }
    }
  }
  ```
- **Official MCP Registry / GitHub MCP Registry / PyPI:** `io.github.RIAEvangelist/roshi-recorder-mcp` (`pip install roshi-recorder-mcp`)

---

## Accessibility & Internationalization (WAI-ARIA 1.2 + 10 Locales)

The documentation site and local status/intranet UI ([`site/app.js`](site/app.js), [`recorder_mcp/hosting.py`](recorder_mcp/hosting.py), [`recorder_mcp/lan_share.py`](recorder_mcp/lan_share.py)) provide accessible, localized interfaces:

- **WAI-ARIA 1.2 & Keyboard Ergonomics:** Semantic landmarks, skip-to-content navigation, accessible labels/status announcements, responsive mobile layouts, and keyboard focus management.
- **10 Languages with RTL Support (`Intl.Locale`):** Browser auto-detection and switcher support for `en`, `es`, `fr`, `de`, `pt`, `ar` (RTL `dir="rtl"`), `zh`, `ja`, `hi`, `vi`.

---

## The Wizard Nexus & Roshi Ecosystem

**Roshi's Recorder MCP** (`v0.3.3`) is built by **RIAEvangelist (Roshi)** as part of **The Wizard Nexus (TWiN)** local-first audio vault, litigation-evidence, and AI workflow ecosystem:

- **The Wizard Nexus:** [https://thewizardnexus.com/](https://thewizardnexus.com/) | **Technology & Architecture:** [https://thewizardnexus.com/technology.html](https://thewizardnexus.com/technology.html)
- **Roshi MCP Environment & Storefront:** [https://roshi.thewizardnexus.com/](https://roshi.thewizardnexus.com/)
- **Companion TWiN Platforms:** **Redress** ([https://redress.thewizardnexus.com/](https://redress.thewizardnexus.com/)) | **Sentinel** ([https://sentinel.thewizardnexus.com/](https://sentinel.thewizardnexus.com/)) | **PreCrisis** ([https://precrisis.ai/](https://precrisis.ai/))
- **Documentation Site:** [https://riaevangelist.github.io/roshi-recorder-mcp/](https://riaevangelist.github.io/roshi-recorder-mcp/)

**Licensing:** MIT License; see [LICENSE](LICENSE). Commercial storefront and ecosystem information: [https://roshi.thewizardnexus.com/](https://roshi.thewizardnexus.com/).
