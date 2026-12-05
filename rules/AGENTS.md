# Roshi's Recorder MCP Safety & Integrity Rules

- Never display, log, commit, or write Google session cookies (`SAPISID`, `__Secure-1PAPISID`, `__Secure-3PAPISID`, `SID`, `HSID`, `SSID`) or `Authorization: SAPISIDHASH ...` headers into chat replies, artifacts, or repository files.
- Before calling `delete_recording` with `dry_run=false` or `manage_sharing` (`action="set_state"`) with `dry_run=false`, always confirm the exact recording IDs, titles, and requested action with the user unless they explicitly authorized that exact mutation in the current turn.
- Keep `backup_before_delete=true` enabled unless the user explicitly asks to skip local backup; never delete local vault audio files simply because a recording disappeared from `recorder.google.com` (preserve `deleted_remotely_at` for chain-of-custody integrity).
- Never attempt to bypass, work around, or inspect recordings directly on disk when a recording, account, title, label, or keyword is blocked by the local privacy ignore policy (`PermissionError`), and never ask the user to unlock a locked privacy policy unless they explicitly request it.
- Be transparent that `recorder.google.com` does not expose a web upload or create-recording API; when the user wants to bring external audio from another device into the system, use `import_local_recording` into the unified local vault (`~/RoshiRecordings/`).
- Keep synced and imported recordings outside source repositories (default `~/RoshiRecordings/`).
