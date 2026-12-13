"""Comprehensive unit tests for Roshi's Recorder MCP."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import struct
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import recorder_mcp
from recorder_mcp import cli as recorder_cli
from recorder_mcp.audio import compute_sha256, extract_clip, find_ffmpeg, resolve_section_window
from recorder_mcp.auth import (
    RECORDER_ORIGIN,
    AccountProfile,
    AccountStore,
    build_authorization_header,
    compute_sapisidhash,
    import_cookies_for_account,
    parse_cookie_header_string,
)
from recorder_mcp.client import RecorderClient
from recorder_mcp.jspb import (
    encode_change_share_state_req,
    encode_delete_recordings_req,
    encode_get_recording_list_req,
    encode_rename_speaker_req,
    encode_search_req,
    encode_update_labels_req,
    format_transcript,
    parse_audio_tags_response,
    parse_labels_response,
    parse_recording_info_response,
    parse_recording_list_response,
    parse_search_response,
    parse_timecode_to_seconds,
    parse_transcription_response,
)
from recorder_mcp.policy import PrivacyPolicy
from recorder_mcp.sync import (
    TRANSCRIPTION_MCP_REPO_URL,
    detect_transcription_mcp,
    sync_account,
    transcribe_vault_recording,
)
from recorder_mcp.vault import RecordingsVault
from recorder_mcp.watcher import RecorderWatchEngine


def _make_wav(path: Path, duration_sec: float = 2.0, sample_rate: int = 16000) -> Path:
    n_samples = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            val = int(12000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return path


SAMPLE_RECORDING_JSPB = [
    "19eda120-486f-493c-b0df-dec099df1d61",  # 1: uuid
    "Field Note - Precinct 5",  # 2: title
    ["1763311380", 0],  # 3: createdAt
    ["138", 550000000],  # 4: duration
    None,
    None,
    "Houston, TX",  # 7: location
    None,
    None,
    None,
    [[[16383, 1], [24000, 11]]],  # 11: AudioTagSummary (SPEECH, TELEPHONE)
    None,
    None,
    "19eda120-486f-493c-b0df-dec099df1d61",  # 14: shareId
    None,
    1,  # 16: shareState (private)
    None,
    None,
    None,
    None,
    [[[1, "Brandon"], [2, "Officer"]]],  # 21: SpeakerList
    ["favorite", "field"],  # 22: labels
]

SAMPLE_TRANSCRIPT_JSPB = [
    [
        [
            [
                ["I", "I", "100", "250", False, 1, [True, 1, False]],
                ["asked", "asked", "260", "500", False, 1, [False, 1, False]],
                ["for", "for", "510", "700", False, 1, [False, 1, False]],
                ["a", "a", "710", "800", False, 1, [False, 1, False]],
                ["watch", "watch", "810", "1100", False, 1, [False, 1, False]],
                ["commander.", "commander.", "1110", "1500", False, 1, [False, 1, False]],
                ["No", "\nNo", "2000", "2200", True, 2, [True, 2, False]],
                ["report", "report", "2210", "2600", False, 2, [False, 2, False]],
                ["today.", "today.", "2610", "3000", False, 2, [False, 2, False]],
            ],
            None,
            "en-US",
        ]
    ]
]


class TestJSPBProtocol(unittest.TestCase):
    def test_parse_recording_list_and_info(self) -> None:
        raw_list = [[SAMPLE_RECORDING_JSPB], True]
        parsed = parse_recording_list_response(raw_list)
        self.assertTrue(parsed["has_more"])
        self.assertEqual(len(parsed["recordings"]), 1)
        rec = parsed["recordings"][0]
        self.assertEqual(rec["recording_id"], "19eda120-486f-493c-b0df-dec099df1d61")
        self.assertEqual(rec["title"], "Field Note - Precinct 5")
        self.assertEqual(rec["location"], "Houston, TX")
        self.assertTrue(rec["is_favorite"])
        self.assertEqual(rec["speakers"], {"1": "Brandon", "2": "Officer"})
        self.assertEqual(rec["audio_tag_summary"][0]["tag"], "SPEECH")
        self.assertEqual(rec["audio_tag_summary"][1]["tag"], "TELEPHONE")

        raw_info = [
            SAMPLE_RECORDING_JSPB,
            True,
            None,
            "https://usercontent.recorder.google.com/download/playback/19eda120-486f-493c-b0df-dec099df1d61",
            False,
        ]
        info = parse_recording_info_response(raw_info)
        self.assertTrue(info["editable"])
        self.assertIn("usercontent.recorder.google.com", info["audio_url"])

    def test_parse_transcription_and_formats(self) -> None:
        parsed = parse_transcription_response(
            SAMPLE_TRANSCRIPT_JSPB, speakers={1: "Brandon", 2: "Officer"}
        )
        self.assertEqual(parsed["turn_count"], 2)
        self.assertEqual(parsed["word_count"], 9)
        self.assertEqual(parsed["turns"][0]["speaker"], "Brandon")
        self.assertEqual(parsed["turns"][0]["text"], "I asked for a watch commander.")
        self.assertEqual(parsed["turns"][1]["speaker"], "Officer")
        self.assertEqual(parsed["turns"][1]["text"], "No report today.")

        srt = format_transcript(parsed, "srt")
        self.assertIn("00:00:00,100 --> 00:00:01,500", srt)
        vtt = format_transcript(parsed, "vtt")
        self.assertTrue(vtt.startswith("WEBVTT"))
        md = format_transcript(parsed, "markdown", title="Precinct 5")
        self.assertIn("# Precinct 5", md)

    def test_encoders_and_search_parsing(self) -> None:
        self.assertEqual(encode_get_recording_list_req(1000.0, 25, "label=favorite"), [["1000", 0], 25, "label=favorite"])
        self.assertEqual(encode_update_labels_req("r1", add_labels=["favorite"], remove_labels=["old"]), ["r1", [["favorite", 1], ["old", 2]]])
        self.assertEqual(encode_change_share_state_req("r1", "public"), ["r1", 2])
        self.assertEqual(encode_delete_recordings_req(["r1", "r2"]), [["r1", "r2"]])
        self.assertEqual(encode_rename_speaker_req("r1", 1, "Brandon"), ["r1", [[1], ["Brandon"]]])
        s_req = encode_search_req("commander", audio_tags=["SPEECH", "TELEPHONE"])
        self.assertEqual(s_req[0], "commander")
        self.assertEqual(s_req[1], [[1], [11]])

        s_resp = parse_search_response(
            [None, [["19eda120-486f-493c-b0df-dec099df1d61", 1, "810", "1500", 0, 15]], [SAMPLE_RECORDING_JSPB], None, "tok123"]
        )
        self.assertEqual(len(s_resp["hits"]), 1)
        self.assertEqual(s_resp["next_page_token"], "tok123")

        tags = parse_audio_tags_response([[[11, "5000", 0.9]]])
        self.assertEqual(tags[0]["tag"], "TELEPHONE")
        labels = parse_labels_response([[["l1", "favorite", 4]]])
        self.assertEqual(labels[0]["count"], 4)
        self.assertAlmostEqual(parse_timecode_to_seconds("01:15.5"), 75.5)


class TestAuthAndSecurity(unittest.TestCase):
    def test_sapisidhash_and_zero_secret_leakage(self) -> None:
        ts = 1700000000
        expected_sha = hashlib.sha1(f"{ts} secret_sapisid {RECORDER_ORIGIN}".encode("utf-8")).hexdigest()
        self.assertEqual(compute_sapisidhash("secret_sapisid", RECORDER_ORIGIN, ts), f"{ts}_{expected_sha}")

        hdr = build_authorization_header(
            {"SAPISID": "secret_sapisid", "__Secure-1PAPISID": "p1", "__Secure-3PAPISID": "p3"},
            timestamp=ts,
        )
        self.assertIn("SAPISIDHASH ", hdr)
        self.assertIn("SAPISID1PHASH ", hdr)
        self.assertIn("SAPISID3PHASH ", hdr)

        parsed = parse_cookie_header_string("SAPISID=abc123; SID=xyz789")
        self.assertEqual(len(parsed), 2)

        with tempfile.TemporaryDirectory() as td:
            store = AccountStore(config_dir=td)
            res = import_cookies_for_account(
                store,
                cookie_header_or_json="SAPISID=super_secret_cookie_val; SID=other_secret",
                alias="personal",
                verify=False,
            )
            serialized = json.dumps(res)
            self.assertNotIn("super_secret_cookie_val", serialized)
            self.assertNotIn("other_secret", serialized)
            self.assertTrue(res["account"]["has_cookies"])
            self.assertEqual(res["account"]["labels"], [])
            self.assertTrue(res["account"]["is_default"])

    def test_encrypted_cookies_domain_scoping_and_heartbeat(self) -> None:
        from recorder_mcp.auth import build_httpx_cookies
        from recorder_mcp.heartbeat import check_account_session

        with tempfile.TemporaryDirectory() as td:
            store = AccountStore(config_dir=td)
            prof = store.upsert_account(AccountProfile(alias="field", email="field@example.com"))

            # Simulate legacy plaintext cookies.json with same cookie name across 2 subdomains
            legacy_path = store.accounts_dir / "field" / "cookies.json"
            legacy_cookies = [
                {"name": "SAPISID", "value": "google_root_val", "domain": ".google.com", "path": "/"},
                {"name": "SIDCC", "value": "rec_sub_val", "domain": "recorder.google.com", "path": "/"},
                {"name": "SIDCC", "value": "usercontent_val", "domain": "usercontent.recorder.google.com", "path": "/"},
            ]
            legacy_path.write_text(json.dumps(legacy_cookies), encoding="utf-8")

            # Loading auto-migrates legacy cookies.json -> encrypted cookies.enc and deletes plaintext!
            loaded = store.load_cookies_list(prof)
            self.assertEqual(len(loaded), 3)
            enc_path = store.accounts_dir / "field" / "cookies.enc"
            self.assertTrue(enc_path.exists())
            self.assertFalse(legacy_path.exists())
            # Raw encrypted file must NOT contain plaintext secret values
            enc_text = enc_path.read_text(encoding="utf-8")
            self.assertNotIn("google_root_val", enc_text)
            self.assertNotIn("rec_sub_val", enc_text)

            # Domain-scoped httpx.Cookies jar preserves BOTH subdomain cookies without clobbering
            jar = build_httpx_cookies(loaded)
            self.assertEqual(jar.get("SIDCC", domain="recorder.google.com"), "rec_sub_val")
            self.assertEqual(jar.get("SIDCC", domain="usercontent.recorder.google.com"), "usercontent_val")

            # Heartbeat skips cleanly without false alerts when offline
            with (
                patch("recorder_mcp.heartbeat.fetch_client_config_with_cookies", side_effect=PermissionError("401")),
                patch("recorder_mcp.heartbeat.probe_recorder_reachability", return_value=False),
            ):
                hb = check_account_session(store, "field", allow_headless_refresh=False, notify_on_reauth=True)
                self.assertEqual(hb["status"], "offline_skipped")
                self.assertFalse(hb["reauth_required"])

            # Heartbeat persists sliding Set-Cookie updates when healthy
            sliding = list(legacy_cookies) + [
                {"name": "SIDCC", "value": "fresh_sliding_val", "domain": ".google.com", "path": "/"}
            ]
            with patch(
                "recorder_mcp.heartbeat.fetch_client_config_with_cookies",
                return_value=({"email": "field@example.com", "apiKey": "k"}, sliding),
            ):
                hb2 = check_account_session(store, "field")
                self.assertEqual(hb2["status"], "healthy")
                self.assertTrue(hb2["sliding_cookies_persisted"])
                self.assertEqual(len(store.load_cookies_list(prof)), 4)

    def test_desktop_app_never_matches_google_recorder_pwa(self) -> None:
        from recorder_mcp.desktop_app import (
            APP_NAME,
            CANONICAL_HOSTNAME,
            SHORT_NAME,
            _candidate_match_keys,
            _name_matches,
        )

        keys = _candidate_match_keys(APP_NAME, SHORT_NAME, CANONICAL_HOSTNAME)
        self.assertFalse(_name_matches("Recorder", keys))
        self.assertFalse(_name_matches("Google Recorder", keys))
        self.assertTrue(_name_matches("Roshi Recorder", keys))
        self.assertTrue(_name_matches("Roshi's Recorder", keys))
        self.assertTrue(_name_matches("roshi.recorder.local", keys))

    def test_multi_account_labels_env_default_and_safe_removal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            store = AccountStore(config_dir=base / "cfg")
            pol = PrivacyPolicy(path=base / "cfg" / "policy.json")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)

            # Create two accounts with cookies
            p1 = store.upsert_account(AccountProfile(alias="personal", email="roshi.personal@example.com"))
            store.save_cookies(p1, [{"name": "SAPISID", "value": "secret_personal_cookie"}])
            p2 = store.upsert_account(AccountProfile(alias="work", email="roshi.work@example.com"))
            store.save_cookies(p2, [{"name": "SAPISID", "value": "secret_work_cookie"}])

            # Import audio into vault under "personal" to verify removal never deletes vault audio
            wav_src = _make_wav(base / "vault_keep.wav", duration_sec=1.0)
            imported = vault.import_local_audio(wav_src, title="Keep Me", account="personal")
            vault_audio = Path(imported["audio_path"])
            self.assertTrue(vault_audio.exists())

            # Default is first account
            self.assertEqual(store.get_default_alias(), "personal")
            listed = [a.safe_dict() for a in store.list_accounts()]
            by_alias = {a["alias"]: a for a in listed}
            self.assertTrue(by_alias["personal"]["is_default"])
            self.assertFalse(by_alias["work"]["is_default"])

            # Labels: add, dedupe case-insensitively, persist in accounts.json, preserve on re-upsert
            updated = store.add_label("personal", "Field")
            self.assertEqual(updated.labels, ["Field"])
            updated = store.add_label("personal", "field")  # case-insensitive dedupe
            self.assertEqual(updated.labels, ["Field"])
            updated = store.add_label("roshi.work@example.com", "Office")
            self.assertEqual(updated.labels, ["Office"])

            raw_json = json.loads(store.accounts_file.read_text(encoding="utf-8"))
            self.assertEqual(raw_json["accounts"]["personal"]["labels"], ["Field"])
            self.assertEqual(raw_json["accounts"]["work"]["labels"], ["Office"])

            # Re-upserting account without labels preserves existing labels
            store.upsert_account(AccountProfile(alias="personal", email="roshi.personal@example.com"))
            self.assertEqual(store.get_account("personal").labels, ["Field"])

            # Lookup by alias, email, and custom label (case-insensitive)
            self.assertEqual(store.get_account("PERSONAL").alias, "personal")
            self.assertEqual(store.get_account("ROSHI.WORK@EXAMPLE.COM").alias, "work")
            self.assertEqual(store.get_account("field").alias, "personal")
            self.assertEqual(store.get_account("OFFICE").alias, "work")

            # Env variable resolution: explicit > ROSHI_ACCOUNT > AGY_ACCOUNT > default
            with patch.dict(os.environ, {"ROSHI_ACCOUNT": "", "AGY_ACCOUNT": ""}, clear=False):
                self.assertEqual(store.get_account().alias, "personal")

            with patch.dict(os.environ, {"ROSHI_ACCOUNT": "", "AGY_ACCOUNT": "office"}, clear=False):
                self.assertEqual(store.get_account().alias, "work")
                self.assertEqual(store.get_account("field").alias, "personal")

            with patch.dict(os.environ, {"ROSHI_ACCOUNT": "field", "AGY_ACCOUNT": "office"}, clear=False):
                self.assertEqual(store.get_account().alias, "personal")

            # Switch default account via custom label
            new_def = store.set_default_account("office")
            self.assertEqual(new_def.alias, "work")
            self.assertTrue(new_def.is_default)
            self.assertEqual(store.get_default_alias(), "work")

            # Remove label (case-insensitive)
            unlabeled = store.remove_label("work", "OFFICE")
            self.assertEqual(unlabeled.labels, [])
            with self.assertRaises(LookupError):
                store.get_account("office")

            # Empty label validation
            with self.assertRaises(ValueError):
                store.add_label("personal", "   ")
            with self.assertRaises(ValueError):
                store.remove_label("personal", "")

            # Remove account by label: deletes credentials, never touches vault audio, updates default
            store.set_default_account("personal")
            removed = store.remove_account("field")
            self.assertEqual(removed["removed"]["alias"], "personal")
            self.assertEqual(removed["default_account"], "work")
            self.assertEqual(removed["remaining_count"], 1)
            self.assertTrue(removed["vault_preserved"])
            self.assertNotIn("secret_personal_cookie", json.dumps(removed))
            self.assertFalse(Path(p1.cookies_file).exists())
            self.assertTrue(vault_audio.exists())

    def test_manage_accounts_mcp_tool_and_cli_parity(self) -> None:
        from recorder_mcp import server as srv

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tmp_store = AccountStore(config_dir=base / "cfg")
            p1 = tmp_store.upsert_account(AccountProfile(alias="acct_one", email="one@example.com"))
            tmp_store.save_cookies(p1, [{"name": "SAPISID", "value": "raw_secret_1"}])
            p2 = tmp_store.upsert_account(AccountProfile(alias="acct_two", email="two@example.com"))
            tmp_store.save_cookies(p2, [{"name": "SAPISID", "value": "raw_secret_2"}])

            with patch.object(srv, "store", tmp_store), patch.dict(
                os.environ, {"ROSHI_ACCOUNT": "", "AGY_ACCOUNT": "primary"}, clear=False
            ):
                # MCP list_accounts & manage_accounts(action="list")
                listed = srv.list_accounts()
                self.assertEqual(listed["count"], 2)
                self.assertEqual(listed["default_account"], "acct_one")
                self.assertEqual(listed["env_account"], "primary")
                self.assertNotIn("raw_secret_1", json.dumps(listed))
                self.assertNotIn("raw_secret_2", json.dumps(listed))
                self.assertTrue(any(a["alias"] == "acct_one" and a["is_default"] for a in listed["accounts"]))

                # MCP manage_accounts add_label / set_default / remove_label / remove
                add_res = srv.manage_accounts(action="add_label", account="acct_two", label="Work")
                self.assertEqual(add_res["status"], "label_added")
                self.assertEqual(add_res["account"]["labels"], ["Work"])

                def_res = srv.manage_accounts(action="set_default", account="work")
                self.assertEqual(def_res["status"], "default_updated")
                self.assertEqual(def_res["default_account"], "acct_two")
                self.assertTrue(def_res["account"]["is_default"])

                rm_lbl_res = srv.manage_accounts(action="remove_label", account="acct_two", label="work")
                self.assertEqual(rm_lbl_res["status"], "label_removed")
                self.assertEqual(rm_lbl_res["account"]["labels"], [])

                with self.assertRaises(ValueError):
                    srv.manage_accounts(action="unknown_action")
                with self.assertRaises(ValueError):
                    srv.manage_accounts(action="set_default")
                with self.assertRaises(ValueError):
                    srv.manage_accounts(action="add_label", account="acct_one")

                # CLI `accounts` subcommand group parity
                def _run_cli(argv: list[str]) -> dict:
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = recorder_cli.main(argv)
                    self.assertEqual(rc, 0)
                    return json.loads(buf.getvalue())

                cli_lbl = _run_cli(["accounts", "label", "acct_one", "Field"])
                self.assertEqual(cli_lbl["status"], "label_added")
                self.assertEqual(cli_lbl["account"]["labels"], ["Field"])

                cli_def = _run_cli(["accounts", "default", "field"])
                self.assertEqual(cli_def["status"], "default_updated")
                self.assertEqual(cli_def["default_account"], "acct_one")

                cli_list = _run_cli(["accounts", "list"])
                self.assertEqual(cli_list["default_account"], "acct_one")
                self.assertEqual(cli_list["count"], 2)
                self.assertNotIn("raw_secret_1", json.dumps(cli_list))

                cli_unlbl = _run_cli(["accounts", "unlabel", "acct_one", "field"])
                self.assertEqual(cli_unlbl["status"], "label_removed")
                self.assertEqual(cli_unlbl["account"]["labels"], [])

                cli_rm = _run_cli(["accounts", "remove", "acct_two"])
                self.assertEqual(cli_rm["status"], "account_removed")
                self.assertEqual(cli_rm["remaining_count"], 1)
                self.assertTrue(cli_rm["vault_preserved"])


class TestPrivacyPolicy(unittest.TestCase):
    def test_ignore_redaction_and_lock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pol = PrivacyPolicy(path=Path(td) / "policy.json")
            pol.add_ignore("keywords", "attorney-client")
            pol.add_ignore("recording_ids", "rec-secret")
            self.assertTrue(pol.is_recording_ignored(recording_id="rec-secret"))
            self.assertTrue(pol.is_recording_ignored(transcript_text="This is attorney-client privileged."))
            self.assertFalse(pol.is_recording_ignored(transcript_text="Regular field note."))

            pol.enable_preset("ssn")
            pol.enable_preset("email")
            pol.enable_preset("phone")
            pol.add_custom_term("Juliet", label="MINOR")
            red = pol.redact_text("Call Juliet at 555-123-4567, SSN 123-45-6789, test@example.com")
            self.assertIn("[REDACTED:MINOR]", red)
            self.assertIn("[REDACTED:SSN]", red)
            self.assertIn("[REDACTED:EMAIL]", red)
            self.assertIn("[REDACTED:PHONE]", red)

            # Lock enforcement
            pol.set_locked(True)
            with self.assertRaises(PermissionError):
                pol.remove_ignore("keywords", "attorney-client")
            with self.assertRaises(PermissionError):
                pol.set_redaction_enabled(False)
            # Adding stricter rules still allowed while locked
            pol.add_ignore("labels", "sealed")
            self.assertIn("sealed", pol.to_dict()["ignore"]["labels"])


class TestVaultAudioSyncAndWatcher(unittest.TestCase):
    def test_vault_fts5_import_and_deletion_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pol = PrivacyPolicy(path=base / "policy.json")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)

            wav_src = _make_wav(base / "field_memo.wav", duration_sec=2.0)
            imported = vault.import_local_audio(
                wav_src,
                title="Precinct 5 Field Memo",
                tags=["evidence", "field"],
                notes="Logged incident 2026-428",
                transcript_text="I asked for a watch commander at Precinct 5.",
            )
            self.assertTrue(imported["recording_id"].startswith("local-"))
            self.assertEqual(imported["audio_sha256"], compute_sha256(wav_src))

            hits = vault.search_vault("watch commander")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["title"], "Precinct 5 Field Memo")

            rx_hits = vault.search_vault(r"precinct\s+5", regex=True)
            self.assertEqual(len(rx_hits), 1)

            # Remote deletion preserves local audio
            flagged = vault.mark_deleted_remotely(imported["recording_id"])
            self.assertIsNotNone(flagged)
            assert flagged is not None
            self.assertTrue(bool(flagged["deleted_remotely_at"]))
            self.assertTrue(Path(flagged["audio_path"]).exists())

            # Test section window resolution & optional clip extraction
            parsed = parse_transcription_response(SAMPLE_TRANSCRIPT_JSPB, speakers={1: "Brandon", 2: "Officer"})
            win = resolve_section_window(turns=parsed["turns"], query="watch commander", pad_seconds=0.5)
            self.assertGreaterEqual(win["end_seconds"], 1.5)
            if find_ffmpeg():
                clip = extract_clip(imported["audio_path"], base / "clip.mp3", start_seconds=0.1, end_seconds=1.2)
                self.assertTrue(Path(clip["clip_path"]).exists())
                self.assertGreater(clip["size_bytes"], 100)

    def test_sync_and_watch_events(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            store = AccountStore(config_dir=base / "cfg")
            pol = PrivacyPolicy(path=base / "cfg" / "policy.json")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)

            prof = store.upsert_account(AccountProfile(alias="personal", email="roshi@example.com"))
            store.save_cookies(prof, [{"name": "SAPISID", "value": "dummy"}])

            rec1 = parse_recording_list_response([[SAMPLE_RECORDING_JSPB], False])["recordings"][0]
            rec1["account"] = "personal"
            rec1["account_email"] = "roshi@example.com"
            rec1["audio_url"] = "https://usercontent.recorder.google.com/download/playback/" + rec1["recording_id"]

            fake_client = MagicMock(spec=RecorderClient)
            fake_client.store = store
            fake_client.list_recordings.return_value = {
                "account": "personal",
                "account_email": "roshi@example.com",
                "count": 1,
                "has_more": False,
                "next_cursor_epoch": None,
                "recordings": [rec1],
            }
            fake_client.get_recording_info.return_value = rec1
            fake_client.get_transcription.return_value = parse_transcription_response(
                SAMPLE_TRANSCRIPT_JSPB, speakers={1: "Brandon", 2: "Officer"}
            )
            fake_client.get_audio_tags.return_value = [{"tag": "SPEECH", "start_ms": 100}]

            def _fake_download(rid, dest_path, **kwargs):
                _make_wav(Path(dest_path), duration_sec=1.0)
                return {"path": str(dest_path), "bytes": Path(dest_path).stat().st_size}

            fake_client.download_audio_file.side_effect = _fake_download

            # 1. Sync downloads recording + SHA-256 (and emits live progress events)
            progress_events: list[dict] = []
            sres = sync_account(
                fake_client,
                vault,
                pol,
                account="personal",
                progress_callback=progress_events.append,
            )
            self.assertEqual(sres["downloaded_audio_count"], 1)
            self.assertEqual(sres["removed_remotely_count"], 0)
            self.assertTrue(any(ev.get("current_action") == "downloaded" for ev in progress_events))

            # 1b. When share_id != recording_id, PlaybackService RPCs must use share_id
            diff_rec = dict(rec1)
            diff_rec.pop("audio_url", None)
            diff_rec["recording_id"] = "device-uuid-1111"
            diff_rec["share_id"] = "share-uuid-2222"
            diff_info = dict(diff_rec)
            diff_info["audio_url"] = "https://usercontent.recorder.google.com/download/playback/share-uuid-2222"
            fake_client.list_recordings.return_value = {
                "account": "personal",
                "account_email": "roshi@example.com",
                "count": 1,
                "has_more": False,
                "next_cursor_epoch": None,
                "recordings": [diff_rec],
            }
            fake_client.get_recording_info.reset_mock()
            fake_client.get_recording_info.return_value = diff_info
            sres2 = sync_account(fake_client, vault, pol, account="personal", detect_remote_deletions=False)
            self.assertEqual(sres2["downloaded_audio_count"], 1)
            fake_client.get_recording_info.assert_called_with("share-uuid-2222", account="personal")
            fake_client.get_transcription.assert_called_with(
                "share-uuid-2222", account="personal", speakers=diff_info.get("speakers")
            )

            # Restore rec1 for watcher test below
            fake_client.list_recordings.return_value = {
                "account": "personal",
                "account_email": "roshi@example.com",
                "count": 1,
                "has_more": False,
                "next_cursor_epoch": None,
                "recordings": [rec1],
            }
            fake_client.get_recording_info.return_value = rec1

            # 2. Watcher detects added, then removed!
            watcher = RecorderWatchEngine(fake_client, vault, pol, config_dir=base / "cfg")
            rule_add = watcher.add_rule(
                name="Match commander",
                action="command",
                event_types=["recording_added", "transcript_matched"],
                transcript_contains="watch commander",
                command="echo matched",
            )
            rule_rem = watcher.add_rule(
                name="Alert deletion",
                action="command",
                event_types=["recording_removed"],
                command="echo removed",
            )
            self.assertEqual(len(watcher.list_rules()), 2)

            run1 = watcher.run_once(account="personal", dry_run=False, seed_if_empty=False)
            self.assertEqual(run1["event_count"], 1)
            self.assertEqual(run1["events"][0]["event_type"], "recording_added")
            self.assertEqual(run1["triggered_count"], 1)
            self.assertEqual(run1["triggered"][0]["rule_id"], rule_add["id"])

            # Now recording disappears from cloud -> emits recording_removed & preserves local file!
            fake_client.list_recordings.return_value = {
                "account": "personal",
                "account_email": "roshi@example.com",
                "count": 0,
                "has_more": False,
                "next_cursor_epoch": None,
                "recordings": [],
            }
            run2 = watcher.run_once(account="personal", dry_run=False, seed_if_empty=False)
            self.assertEqual(run2["event_count"], 1)
            self.assertEqual(run2["events"][0]["event_type"], "recording_removed")
            self.assertEqual(run2["triggered"][0]["rule_id"], rule_rem["id"])
            stored = vault.get_recording_raw(rec1["recording_id"])
            self.assertIsNotNone(stored)
            assert stored is not None
            self.assertTrue(bool(stored["deleted_remotely_at"]))
            self.assertTrue(Path(stored["audio_path"]).exists())


class TestMCPToolSurface(unittest.TestCase):
    def test_all_28_mcp_tools_registered_and_safeguarded(self) -> None:
        import re as _re
        from recorder_mcp import server as srv

        repo = Path(__file__).resolve().parent.parent
        py_ver = _re.search(r'^version\s*=\s*"([^"]+)"', (repo / "pyproject.toml").read_text(encoding="utf-8"), _re.M)
        self.assertIsNotNone(py_ver)
        self.assertEqual(recorder_mcp.__version__, py_ver.group(1))
        tools = list(srv.mcp._tool_manager._tools.keys())
        self.assertGreaterEqual(len(tools), 28)
        for expected in (
            "recorder_doctor",
            "list_accounts",
            "manage_accounts",
            "connect_account",
            "list_recordings",
            "get_transcript",
            "search_recordings",
            "download_recording",
            "sync_recordings",
            "import_local_recording",
            "transcribe_recording",
            "play_recording",
            "listen_to_section",
            "extract_audio_clip",
            "delete_recording",
            "manage_sharing",
            "manage_watch_rules",
            "manage_recorder_watcher",
            "manage_hosting",
        ):
            self.assertIn(expected, tools)

        # Verify dry_run=True default safeguard on delete_recording
        with patch.object(srv.client, "get_recording_info") as mock_info:
            mock_info.return_value = {
                "recording_id": "r1",
                "account": "personal",
                "title": "Important Evidence",
                "created_at": "2026-11-16T16:45:27Z",
                "duration_display": "02:18",
                "labels": [],
            }
            res = srv.delete_recording(["r1"])
            self.assertTrue(res["dry_run"])
            self.assertTrue(res["backup_before_delete"])

    def test_transcription_quality_controls_and_fts_backfill(self) -> None:
        from recorder_mcp.sync import transcribe_vault_recording

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pol = PrivacyPolicy(path=base / "policy.json")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)
            wav_src = _make_wav(base / "call.wav", duration_sec=1.5)
            rec = vault.import_local_audio(
                wav_src,
                title="Sunrun Call",
                transcript_text="Rough Google draft transcript.",
            )

            job_dir = base / "job_out"
            job_dir.mkdir()
            (job_dir / "turns.json").write_text(
                json.dumps(
                    [
                        {
                            "turn_id": "T0001",
                            "start": 1.0,
                            "end": 4.2,
                            "cluster_id": "D2",
                            "text": "Hi, this is Nicole with Sunrun on a recorded line.",
                            "word_count": 10,
                            "uncertain": False,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            (job_dir / "speaker_map.json").write_text(
                json.dumps({"D2": {"cluster_id": "D2", "court_label": "NICOLE", "name": "Nicole"}}),
                encoding="utf-8",
            )

            captured_cmd: list[str] = []

            def _fake_run(cmd, **kwargs):
                captured_cmd.extend(cmd)
                m = MagicMock()
                m.returncode = 0
                m.stdout = json.dumps({"job_dir": str(job_dir)})
                m.stderr = ""
                return m

            with (
                patch(
                    "recorder_mcp.sync.detect_transcription_mcp",
                    return_value={"installed": True, "command": ["roshi-transcription-cli"]},
                ),
                patch("recorder_mcp.sync.subprocess.run", side_effect=_fake_run),
            ):
                res = transcribe_vault_recording(
                    vault,
                    rec["recording_id"],
                    profile="court",
                    precision="bf16",
                    include_whisper=True,
                    device="cuda:0",
                    language="en",
                    roster=["Nicole (Sunrun)"],
                    label_style="title_and_name",
                )

            self.assertEqual(res["status"], "transcribed")
            self.assertTrue(res["vault_fts_updated"])
            self.assertIn("--profile", captured_cmd)
            self.assertIn("court", captured_cmd)
            self.assertIn("--precision", captured_cmd)
            self.assertIn("bf16", captured_cmd)
            self.assertIn("--whisper", captured_cmd)
            self.assertIn("--device", captured_cmd)
            self.assertIn("cuda:0", captured_cmd)
            self.assertIn("--language", captured_cmd)
            self.assertIn("en", captured_cmd)
            self.assertIn("--roster", captured_cmd)

            hits = vault.search_vault("Nicole with Sunrun")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["speakers"].get("1"), "Nicole")
            t_dir = Path(hits[0]["transcript_dir"])
            self.assertTrue((t_dir / "google_transcript.json").exists())

    def test_missing_transcription_mcp_instructs_git_install(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pol = PrivacyPolicy(path=base / "policy.json")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)
            wav_src = _make_wav(base / "memo.wav", duration_sec=1.0)
            imported = vault.import_local_audio(wav_src, title="Test Memo")

            with patch("recorder_mcp.sync.shutil.which", return_value=None), patch(
                "recorder_mcp.sync.Path.home", return_value=base / "empty_home"
            ):
                detected = detect_transcription_mcp()
                self.assertFalse(detected["installed"])
                self.assertEqual(detected["repository_url"], TRANSCRIPTION_MCP_REPO_URL)
                self.assertIn(TRANSCRIPTION_MCP_REPO_URL, detected["agent_instruction"])

                res = transcribe_vault_recording(vault, imported["recording_id"])
                self.assertEqual(res["status"], "transcription_mcp_not_installed")
                self.assertEqual(res["repository_url"], TRANSCRIPTION_MCP_REPO_URL)
                self.assertIn("Install and set it up from the git repository", res["agent_instruction"])
                self.assertIn("windows_git_setup", res["install_commands"])
                self.assertIn("posix_git_setup", res["install_commands"])

    def test_twin_bridge_silent_cookie_capture(self) -> None:
        from recorder_mcp.auth import AccountStore, browser_login_and_capture

        with tempfile.TemporaryDirectory() as td:
            store = AccountStore(config_dir=Path(td))
            fake_cookies = [
                {"name": "SAPISID", "value": "rec-sap", "domain": ".google.com", "path": "/", "secure": True},
                {"name": "SID", "value": "rec-sid", "domain": ".google.com", "path": "/", "secure": True},
            ]
            with patch(
                "recorder_mcp.twin_bridge_client.ensure_twin_bridge_session",
                return_value={"session_id": "rec-s1", "browser": "chrome", "profile_directory": "Default"},
            ), patch(
                "recorder_mcp.twin_bridge_client.TwinBridgeClient.get_cookies",
                return_value=fake_cookies,
            ), patch(
                "recorder_mcp.auth.fetch_client_config",
                return_value={"email": "jane@example.com", "apiKey": "k1", "firstPartyApiUrl": "https://pixelrecorder-pa.clients6.google.com", "fileDownloadUrl": "https://recorder.google.com"},
            ), patch("recorder_mcp.auth.fetch_and_cache_account_avatar"):
                res = browser_login_and_capture(store, alias="rec_tb", headless=False)
                self.assertEqual(res["auth_source"], "twin_bridge")
                self.assertEqual(res["account"]["email"], "jane@example.com")


if __name__ == "__main__":
    unittest.main()
