"""Standalone CLI for Roshi's Recorder MCP (`roshi-recorder-cli` / `recorder-tool.ps1`)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import server as srv


def _emit(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="roshi-recorder-cli",
        description="Roshi's Recorder MCP standalone CLI — manage, search, sync, clip, play & watch Google Recorder.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Inspect runtime, browser, FFmpeg, accounts, and vault health.")

    # auth
    p_auth = sub.add_parser("auth", help="Connect, list, or refresh Google Recorder accounts.")
    auth_sub = p_auth.add_subparsers(dest="auth_cmd", required=True)
    p_login = auth_sub.add_parser("login", help="Sign into recorder.google.com in a persistent Chrome/Edge profile.")
    p_login.add_argument("--alias", default=None)
    p_login.add_argument("--authuser", type=int, default=0)
    p_login.add_argument("--headless", action="store_true")
    p_login.add_argument("--timeout", type=int, default=180)

    p_imp_c = auth_sub.add_parser("import-cookies", help="Import cookies from a file or stdin.")
    p_imp_c.add_argument("cookie_file", help="Path to JSON cookies or raw Cookie header file (or '-' for stdin).")
    p_imp_c.add_argument("--alias", default=None)
    p_imp_c.add_argument("--authuser", type=int, default=0)

    auth_sub.add_parser("list", help="List connected accounts.")
    p_ref = auth_sub.add_parser("refresh", help="Verify or silently refresh an account session.")
    p_ref.add_argument("--account", default=None)
    p_ref.add_argument("--force", action="store_true")

    # accounts
    p_accts = sub.add_parser(
        "accounts",
        help="List, label, switch default, or remove connected Google Recorder accounts.",
    )
    accts_sub = p_accts.add_subparsers(dest="accts_cmd", required=True)
    accts_sub.add_parser("list", help="List connected accounts with labels and default status.")

    p_accts_def = accts_sub.add_parser("default", help="Set the active default Google Recorder account.")
    p_accts_def.add_argument("account", help="Account alias, email, or custom label.")

    p_accts_lbl = accts_sub.add_parser("label", help="Attach a custom label to an account.")
    p_accts_lbl.add_argument("account", help="Account alias, email, or existing label.")
    p_accts_lbl.add_argument("label", help="Custom label (e.g. 'personal', 'work', 'field').")

    p_accts_unlbl = accts_sub.add_parser("unlabel", help="Remove a custom label from an account.")
    p_accts_unlbl.add_argument("account", help="Account alias, email, or label.")
    p_accts_unlbl.add_argument("label", help="Custom label to remove.")

    p_accts_rm = accts_sub.add_parser(
        "remove",
        help="Disconnect an account (preserves all local vault audio files).",
    )
    p_accts_rm.add_argument("account", help="Account alias, email, or label to disconnect.")

    # list
    p_list = sub.add_parser("list", help="List recordings from cloud or local vault.")
    p_list.add_argument("--account", default=None)
    p_list.add_argument("--source", default="auto", choices=["auto", "cloud", "vault"])
    p_list.add_argument("--favorites", action="store_true")
    p_list.add_argument("--label", default=None)
    p_list.add_argument("--since", default=None)
    p_list.add_argument("--until", default=None)
    p_list.add_argument("--limit", type=int, default=50)

    # get / transcript
    p_get = sub.add_parser("get", help="Get full recording metadata.")
    p_get.add_argument("recording_id")
    p_get.add_argument("--account", default=None)
    p_get.add_argument("--source", default="auto", choices=["auto", "cloud", "vault"])

    p_tr = sub.add_parser("transcript", help="Fetch a recording transcript.")
    p_tr.add_argument("recording_id")
    p_tr.add_argument("--account", default=None)
    p_tr.add_argument("--format", default="markdown", choices=["structured", "markdown", "text", "srt", "vtt", "words"])

    # search
    p_search = sub.add_parser("search", help="Search recordings & transcripts.")
    p_search.add_argument("query")
    p_search.add_argument("--account", default=None)
    p_search.add_argument("--source", default="both", choices=["vault", "cloud", "both"])
    p_search.add_argument("--regex", action="store_true")
    p_search.add_argument("--speaker", default=None)
    p_search.add_argument("--since", default=None)
    p_search.add_argument("--until", default=None)
    p_search.add_argument("--limit", type=int, default=25)

    # download & sync
    p_dl = sub.add_parser("download", help="Download a single recording + transcript into the local vault.")
    p_dl.add_argument("recording_id")
    p_dl.add_argument("--account", default=None)
    p_dl.add_argument("--force", action="store_true")

    p_sync = sub.add_parser("sync", help="Incrementally sync one or all Google Recorder accounts.")
    p_sync.add_argument("--account", default=None)
    p_sync.add_argument("--all", action="store_true", dest="all_accounts")
    p_sync.add_argument("--no-audio", action="store_true")
    p_sync.add_argument("--limit", type=int, default=None)
    p_sync.add_argument("--auto-transcribe", action="store_true")
    p_sync.add_argument("--transcribe-profile", default="dual", choices=["fast", "dual", "court"])
    p_sync.add_argument("--transcribe-precision", default="auto", choices=["auto", "f32", "bf16", "f16", "q8_0", "q6_k", "q4_k"])
    p_sync.add_argument("--whisper", action="store_true", dest="transcribe_whisper")

    # import-local
    p_imp = sub.add_parser("import-local", help="Import an external audio file into the local vault.")
    p_imp.add_argument("audio_path")
    p_imp.add_argument("--title", default=None)
    p_imp.add_argument("--account", default="local")
    p_imp.add_argument("--tag", action="append", default=None)
    p_imp.add_argument("--notes", default="")
    p_imp.add_argument("--no-copy", action="store_true")

    # play / listen / clip
    p_play = sub.add_parser("play", help="Play a recording in the system audio player.")
    p_play.add_argument("recording_id")
    p_play.add_argument("--account", default=None)

    p_listen = sub.add_parser("listen", help="Cut and play a specific section by timecode, turn, or query.")
    p_listen.add_argument("recording_id")
    p_listen.add_argument("--account", default=None)
    p_listen.add_argument("--start", default=None)
    p_listen.add_argument("--end", default=None)
    p_listen.add_argument("--query", default=None)
    p_listen.add_argument("--pad", type=float, default=2.0)
    p_listen.add_argument("--no-open", action="store_true")

    p_clip = sub.add_parser("clip", help="Extract an audio clip (.mp3/.wav/.m4a).")
    p_clip.add_argument("recording_id")
    p_clip.add_argument("--start", required=True)
    p_clip.add_argument("--end", default=None)
    p_clip.add_argument("--duration", type=float, default=None)
    p_clip.add_argument("--format", default="mp3")
    p_clip.add_argument("--output", default=None)
    p_clip.add_argument("--normalize", action="store_true")

    # transcribe
    p_tx = sub.add_parser("transcribe", help="Hand off a recording to local GPU roshi-transcription-mcp (auto-streams 18+ hr files).")
    p_tx.add_argument("recording_id")
    p_tx.add_argument("--profile", default="dual", choices=["fast", "dual", "court"])
    p_tx.add_argument("--precision", default="auto", choices=["auto", "f32", "bf16", "f16", "q8_0", "q6_k", "q4_k"])
    p_tx.add_argument("--whisper", action="store_true")
    p_tx.add_argument("--device", default="auto")
    p_tx.add_argument("--language", default=None)
    p_tx.add_argument("--label-style", default="court_standard", choices=["court_standard", "title_and_name", "name_only", "title_only"])
    p_tx.add_argument("--roster", action="append", default=None)
    p_tx.add_argument("--roster-file", default=None)
    p_tx.add_argument("--no-vault-update", action="store_true")
    p_tx.add_argument("--chunk-seconds", type=float, default=900.0)
    p_tx.add_argument("--overlap-seconds", type=float, default=0.0)
    p_tx.add_argument("--stream-chunks", action="store_true", default=None)
    p_tx.add_argument("--no-resume", action="store_true")
    p_tx.add_argument("--resource-profile", default="balanced", choices=["gentle", "balanced", "max"])

    # checkpoint
    p_ckpt = sub.add_parser("checkpoint", help="Inspect & verify SHA-256 chain for a long-form safe-vault transcription.")
    p_ckpt.add_argument("recording_id")
    p_ckpt.add_argument("--no-verify", action="store_true")

    # policy (includes CLI-only lock/unlock)
    p_pol = sub.add_parser("policy", help="Inspect or lock/unlock the local privacy policy.")
    pol_sub = p_pol.add_subparsers(dest="pol_cmd", required=True)
    pol_sub.add_parser("show", help="Show active privacy policy.")
    pol_sub.add_parser("lock", help="Lock privacy policy (prevents MCP from weakening rules).")
    pol_sub.add_parser("unlock", help="Unlock privacy policy (CLI-only).")

    # watch
    p_watch = sub.add_parser("watch", help="Check recording changes, run watch rules, or run polling daemon.")
    w_sub = p_watch.add_subparsers(dest="w_cmd", required=True)
    w_sub.add_parser("status", help="Show watcher status.")
    w_sub.add_parser("rules", help="List configured watch rules.")
    p_wrun = w_sub.add_parser("run-once", help="Run one poll + rule evaluation cycle.")
    p_wrun.add_argument("--account", default=None)
    p_wrun.add_argument("--dry-run", action="store_true")
    p_wrun.add_argument("--seed", action="store_true")
    p_wprobe = w_sub.add_parser("probe", help="Run cheap metadata-signature delta probe (Emissary-compatible JSON).")
    p_wprobe.add_argument("--account", default=None)
    p_wprobe.add_argument("--seed", action="store_true", help="Seed baseline snapshot without emitting changes on first run.")
    p_wprobe.add_argument("--no-save", action="store_true", help="Do not update saved delta snapshots.")
    p_wdaem = w_sub.add_parser("daemon", help="Run foreground polling loop until Ctrl+C.")
    p_wdaem.add_argument("--account", default=None)
    p_wdaem.add_argument("--interval", type=float, default=30.0)

    # hosting
    p_host = sub.add_parser(
        "hosting",
        help="Manage Local-Only / Intranet (LAN) hosting, Sanctuary Status Dashboard, and optional Streamable HTTP MCP.",
    )
    h_sub = p_host.add_subparsers(dest="host_cmd", required=True)
    h_sub.add_parser("status", help="Show hosting mode, canonical URL, LAN URLs, and masked Bearer auth status.")

    p_hstart = h_sub.add_parser("start", help="Start the Sanctuary Status & Hosting Dashboard server.")
    p_hstart.add_argument("--port", type=int, default=None, help="Override internal dashboard port (default 8786).")
    p_hstart.add_argument("--foreground", action="store_true", help="Run in foreground instead of detached background.")

    h_sub.add_parser("stop", help="Stop the running Sanctuary Status & Hosting Dashboard server.")

    p_hen = h_sub.add_parser("enable-intranet", help="Opt into Intranet (LAN) hosting with Bearer auth.")
    p_hen.add_argument("--no-auth", action="store_true", help="Disable Bearer auth enforcement (not recommended).")

    h_sub.add_parser("disable-intranet", help="Return to strict Local-Only hosting mode.")
    h_sub.add_parser("rotate-token", help="Generate a new Intranet Bearer token (never prints raw token).")

    p_hopen = h_sub.add_parser(
        "open-dashboard",
        help="Start the Sanctuary Dashboard if needed and open it as a native chromeless desktop app window.",
    )
    p_hopen.add_argument("--port", type=int, default=None, help="Override internal dashboard port (default 8786).")

    p_hinst = h_sub.add_parser(
        "install-app",
        help="Install Roshi's Recorder as a local desktop app (Start Menu / Desktop shortcut).",
    )
    p_hinst.add_argument("--port", type=int, default=None, help="Override internal dashboard port (default 8786).")
    p_hinst.add_argument(
        "--no-desktop-shortcut",
        action="store_true",
        help="Skip creating a Desktop shortcut (Start Menu / Applications entry only).",
    )

    p_hserve = h_sub.add_parser(
        "serve",
        help="Run the Sanctuary Status Dashboard (or Streamable HTTP MCP with --mcp-http) in the foreground.",
    )
    p_hserve.add_argument("--port", type=int, default=None, help="Override port.")
    p_hserve.add_argument("--intranet", action="store_true", help="Enable Intranet (LAN) mode before serving.")
    p_hserve.add_argument("--no-auth", action="store_true", help="Disable Bearer auth when enabling Intranet.")
    p_hserve.add_argument("--mcp-http", action="store_true", help="Serve the MCP server over Streamable HTTP (/mcp).")
    p_hserve.add_argument("--path", default="/mcp", help="Streamable HTTP path when using --mcp-http (default /mcp).")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.cmd == "doctor":
        _emit(srv.recorder_doctor())
        return 0

    if args.cmd == "auth":
        if args.auth_cmd == "login":
            _emit(
                srv.connect_account(
                    alias=args.alias,
                    authuser=args.authuser,
                    headless=args.headless,
                    timeout_seconds=args.timeout,
                )
            )
            return 0
        if args.auth_cmd == "import-cookies":
            if args.cookie_file == "-":
                raw = sys.stdin.read()
            else:
                from pathlib import Path
                raw = Path(args.cookie_file).read_text(encoding="utf-8")
            _emit(
                srv.connect_account(
                    alias=args.alias,
                    authuser=args.authuser,
                    cookie_header_or_json=raw,
                )
            )
            return 0
        if args.auth_cmd == "list":
            _emit(srv.list_accounts())
            return 0
        if args.auth_cmd == "refresh":
            _emit(srv.refresh_account_session(account=args.account, force_headless_refresh=args.force))
            return 0

    if args.cmd == "accounts":
        if args.accts_cmd == "list":
            _emit(srv.manage_accounts(action="list"))
            return 0
        if args.accts_cmd == "default":
            _emit(srv.manage_accounts(action="set_default", account=args.account))
            return 0
        if args.accts_cmd == "label":
            _emit(srv.manage_accounts(action="add_label", account=args.account, label=args.label))
            return 0
        if args.accts_cmd == "unlabel":
            _emit(srv.manage_accounts(action="remove_label", account=args.account, label=args.label))
            return 0
        if args.accts_cmd == "remove":
            _emit(srv.manage_accounts(action="remove", account=args.account))
            return 0

    if args.cmd == "list":
        _emit(
            srv.list_recordings(
                account=args.account,
                source=args.source,
                favorites_only=args.favorites,
                label=args.label,
                since=args.since,
                until=args.until,
                limit=args.limit,
            )
        )
        return 0

    if args.cmd == "get":
        _emit(srv.get_recording(args.recording_id, account=args.account, source=args.source))
        return 0

    if args.cmd == "transcript":
        res = srv.get_transcript(args.recording_id, account=args.account, format=args.format)
        if "content" in res:
            print(res["content"])
        else:
            _emit(res)
        return 0

    if args.cmd == "search":
        _emit(
            srv.search_recordings(
                args.query,
                account=args.account,
                source=args.source,
                regex=args.regex,
                speaker=args.speaker,
                since=args.since,
                until=args.until,
                limit=args.limit,
            )
        )
        return 0

    if args.cmd == "download":
        _emit(srv.download_recording(args.recording_id, account=args.account, skip_existing=not args.force))
        return 0

    if args.cmd == "sync":
        _emit(
            srv.sync_recordings(
                account=args.account,
                all_accounts=args.all_accounts,
                include_audio=not args.no_audio,
                limit=args.limit,
                auto_transcribe=args.auto_transcribe,
                transcribe_profile=args.transcribe_profile,
                transcribe_precision=args.transcribe_precision,
                transcribe_include_whisper=args.transcribe_whisper,
            )
        )
        return 0

    if args.cmd == "import-local":
        _emit(
            srv.import_local_recording(
                args.audio_path,
                title=args.title,
                account=args.account,
                tags=args.tag,
                notes=args.notes,
                copy_file=not args.no_copy,
            )
        )
        return 0

    if args.cmd == "play":
        _emit(srv.play_recording(args.recording_id, account=args.account, open_player=True))
        return 0

    if args.cmd == "listen":
        _emit(
            srv.listen_to_section(
                args.recording_id,
                account=args.account,
                start_time=args.start,
                end_time=args.end,
                query=args.query,
                pad_seconds=args.pad,
                open_player=not args.no_open,
            )
        )
        return 0

    if args.cmd == "clip":
        _emit(
            srv.extract_audio_clip(
                args.recording_id,
                start_time=args.start,
                end_time=args.end,
                duration_seconds=args.duration,
                output_format=args.format,
                output_path=args.output,
                normalize=args.normalize,
            )
        )
        return 0

    if args.cmd == "transcribe":
        _emit(
            srv.transcribe_recording(
                args.recording_id,
                profile=args.profile,
                precision=args.precision,
                include_whisper=args.whisper,
                device=args.device,
                language=args.language,
                roster=args.roster,
                roster_file=args.roster_file,
                label_style=args.label_style,
                update_vault_transcript=not args.no_vault_update,
                chunk_seconds=args.chunk_seconds,
                overlap_seconds=args.overlap_seconds,
                stream_chunks=args.stream_chunks,
                resume=not args.no_resume,
                resource_profile=args.resource_profile,
            )
        )
        return 0

    if args.cmd == "checkpoint":
        _emit(srv.get_transcription_checkpoint(args.recording_id, verify_chain=not args.no_verify))
        return 0

    if args.cmd == "policy":
        if args.pol_cmd == "show":
            _emit(srv.policy.to_dict())
            return 0
        if args.pol_cmd == "lock":
            _emit(srv.policy.set_locked(True))
            return 0
        if args.pol_cmd == "unlock":
            _emit(srv.policy.set_locked(False))
            return 0

    if args.cmd == "watch":
        if args.w_cmd == "status":
            _emit(srv.watcher.status())
            return 0
        if args.w_cmd == "rules":
            _emit({"rules": srv.watcher.list_rules()})
            return 0
        if args.w_cmd == "run-once":
            _emit(srv.watcher.run_once(account=args.account, dry_run=args.dry_run, seed_if_empty=args.seed))
            return 0
        if args.w_cmd == "probe":
            res = srv.watcher.delta_probe(
                account=args.account,
                seed_if_empty=args.seed,
                update_snapshots=not args.no_save,
            )
            _emit(res)
            return 0 if res.get("status") == "ok" else 1
        if args.w_cmd == "daemon":
            import time

            print(
                f"[roshi-recorder-mcp] Watching Google Recorder every {args.interval}s (Ctrl+C to stop)...",
                file=sys.stderr,
            )
            try:
                while True:
                    res = srv.watcher.run_once(account=args.account, dry_run=False, seed_if_empty=True)
                    if res["event_count"] or res["triggered_count"]:
                        _emit(res)
                    time.sleep(max(5.0, args.interval))
            except KeyboardInterrupt:
                return 0

    if args.cmd == "hosting":
        from . import hosting as hmod

        if args.host_cmd == "status":
            _emit(srv.manage_hosting(action="status"))
            return 0
        if args.host_cmd == "enable-intranet":
            _emit(srv.manage_hosting(action="enable_intranet", require_auth=not args.no_auth))
            return 0
        if args.host_cmd == "disable-intranet":
            _emit(srv.manage_hosting(action="disable_intranet"))
            return 0
        if args.host_cmd == "rotate-token":
            _emit(srv.manage_hosting(action="rotate_token"))
            return 0
        if args.host_cmd == "start":
            if args.foreground:
                _emit(hmod.start_hosting_server(port=args.port, background=False))
            else:
                _emit(hmod.start_detached_hosting_process(port=args.port))
            return 0
        if args.host_cmd == "stop":
            _emit(hmod.stop_detached_hosting_process())
            return 0
        if args.host_cmd == "open-dashboard":
            from . import desktop_app as dapp

            _emit(dapp.open_dashboard_window(port=args.port, detached_server=True))
            return 0
        if args.host_cmd == "install-app":
            from . import desktop_app as dapp

            cfg = hmod.load_hosting_config()
            target_port = int(cfg["port"] if args.port is None else args.port)
            _emit(
                dapp.install_local_desktop_app(
                    port=target_port,
                    create_desktop_shortcut=not args.no_desktop_shortcut,
                )
            )
            return 0
        if args.host_cmd == "serve":
            if args.intranet:
                hmod.enable_intranet(require_auth=not args.no_auth)
            if args.mcp_http:
                hmod.serve_mcp_http(
                    srv.mcp,
                    mode="intranet" if args.intranet else None,
                    port=args.port,
                    streamable_http_path=args.path,
                    require_auth=not args.no_auth,
                )
                return 0
            hmod.start_hosting_server(port=args.port, background=False)
            return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
