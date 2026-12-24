"""Zero-PII unit tests for Recorder delta probe, Emissary cadence registration, and auto_star hooks."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from recorder_mcp import cli, roshi_ecosystem, watch_delta
from recorder_mcp.policy import PrivacyPolicy
from recorder_mcp.watcher import RecorderWatchEngine


def _make_profile(alias: str = "acct_demo", email: str = "user@example.com") -> SimpleNamespace:
    return SimpleNamespace(
        alias=alias,
        email=email,
        expected_email=email,
        profile_directory="",
        labels=[],
        extra={"expected_email": email},
    )


class TestWatchDeltaHelpers(unittest.TestCase):
    def test_delta_hash_deterministic_and_key_order_independent(self) -> None:
        h1 = watch_delta.compute_delta_hash({"b": 2, "a": 1, "labels": ["work"]})
        h2 = watch_delta.compute_delta_hash({"labels": ["work"], "a": 1, "b": 2})
        h3 = watch_delta.compute_delta_hash({"a": 1, "b": 3, "labels": ["work"]})
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)

    def test_diff_delta_snapshots(self) -> None:
        prev = {
            "r1": {"hash": "aaaa"},
            "r2": {"hash": "bbbb"},
            "r3": {"hash": "cccc"},
        }
        cur = {
            "r1": {"hash": "aaaa"},
            "r2": {"hash": "zzzz"},
            "r4": {"hash": "dddd"},
        }
        diff = watch_delta.diff_delta_snapshots(prev, cur)
        self.assertEqual(diff["added"], ["r4"])
        self.assertEqual(diff["updated"], ["r2"])
        self.assertEqual(diff["removed"], ["r3"])
        self.assertEqual(diff["unchanged"], ["r1"])
        self.assertEqual(diff["skipped_items"], ["r1"])
        self.assertEqual(diff["checked_items"], ["r1", "r2", "r4"])
        self.assertEqual(diff["changed_items"], ["r4", "r2", "r3"])
        self.assertTrue(diff["any_changed"])

    def test_emissary_constants_and_graceful_offline_degradation(self) -> None:
        self.assertEqual(roshi_ecosystem.EMISSARY_URL, "https://roshi.emissary.local")
        self.assertEqual(roshi_ecosystem.CANONICAL_HOSTNAMES["roshi-emissary-mcp"], "roshi.emissary.local")
        self.assertEqual(roshi_ecosystem._FALLBACK_LOOPBACK_PORTS["roshi.emissary.local"], 8810)

        with patch.object(roshi_ecosystem, "_http_json", return_value=None):
            self.assertFalse(roshi_ecosystem.is_emissary_running())
            res = roshi_ecosystem.register_emissary_cadence_channel(
                channel="recorder",
                label="Google Recorder",
                account="acct_demo",
            )
        self.assertFalse(res["registered"])
        self.assertFalse(res["emissary_online"])
        self.assertTrue(res["opted_out_ok"])

    def test_emissary_registration_mocked_http_success(self) -> None:
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method: str, url: str, payload=None, timeout: float = 0.6):
            calls.append((method, url, payload))
            if url.endswith("/api/v1/health"):
                return {"status": "ok"}
            if url.endswith("/api/v1/cadence/channel"):
                return {
                    "status": "configured",
                    "channel": payload["channel"],
                    "emancipated_agent": True,
                    "polling_allowed": True,
                }
            return None

        with patch.object(roshi_ecosystem, "_http_json", side_effect=fake_http):
            res = watch_delta.maybe_register_emissary_cadence(
                {"baseline_seconds": 1800, "burst_offsets": [60, 120]},
                channel="recorder",
                label="Google Recorder",
                account="acct_demo",
                rule_name="Field Notes",
                default_probe_command=[sys.executable, "-m", "recorder_mcp.cli", "watch", "probe"],
            )

        self.assertTrue(res["requested"])
        self.assertTrue(res["registered"])
        self.assertTrue(res["emissary_online"])
        self.assertEqual(res["channel"], "recorder")
        self.assertEqual(res["baseline_seconds"], 1800)
        self.assertEqual(res["burst_offsets"], [60, 120])
        self.assertEqual(calls[1][0], "POST")
        self.assertTrue(calls[1][1].endswith("/api/v1/cadence/channel"))
        self.assertEqual(calls[1][2]["account"], "acct_demo")
        self.assertIn("watch", calls[1][2]["probe_command"])

    def test_maybe_star_conversation_skips_without_ls_env(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            res = watch_delta.maybe_star_conversation("conv-123", starred=True)
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "no_ls_env")


class TestRecorderDeltaProbeAndAutoStar(unittest.TestCase):
    def _build_engine(self, tmp: Path, recordings: list[dict], *, profile=None):
        prof = profile or _make_profile()
        store = MagicMock()
        store.list_accounts.return_value = [prof]
        store.get_account.return_value = prof
        client = MagicMock()
        client.store = store
        client.list_recordings.return_value = {"recordings": recordings}
        vault = MagicMock()
        policy = PrivacyPolicy(path=tmp / "privacy_policy.json")
        engine = RecorderWatchEngine(client=client, vault=vault, policy=policy, config_dir=tmp / "cfg")
        return engine, client, vault, policy

    def test_delta_probe_seed_unchanged_skip_and_changes_without_transcript_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            recs = [
                {
                    "recording_id": "rec-1",
                    "title": "Demo Note",
                    "duration_seconds": 12.5,
                    "created_at": "2026-12-20T10:00:00Z",
                    "labels": ["field"],
                    "share_state": "private",
                },
                {
                    "recording_id": "rec-2",
                    "title": "Second Note",
                    "duration_seconds": 30.0,
                    "created_at": "2026-12-20T11:00:00Z",
                    "labels": [],
                    "share_state": "private",
                },
            ]
            engine, client, _vault, _policy = self._build_engine(tmp, recs)

            # Seed first snapshot silently
            r_seed = engine.delta_probe(seed_if_empty=True)
            self.assertEqual(r_seed["status"], "ok")
            self.assertEqual(len(r_seed["checked_items"]), 2)
            self.assertEqual(len(r_seed["skipped_items"]), 2)
            self.assertEqual(r_seed["changed_items"], [])
            self.assertFalse(r_seed["any_changed"])
            self.assertFalse(r_seed["new_activity"])
            client.get_transcription.assert_not_called()

            # Second identical run skips all unchanged recordings
            r_same = engine.delta_probe()
            self.assertEqual(r_same["status"], "ok")
            self.assertEqual(len(r_same["skipped_items"]), 2)
            self.assertEqual(r_same["changed_items"], [])
            self.assertFalse(r_same["any_changed"])
            client.get_transcription.assert_not_called()

            # Mutate title on rec-1, add rec-3, remove rec-2
            client.list_recordings.return_value = {
                "recordings": [
                    {**recs[0], "title": "Demo Note Renamed"},
                    {
                        "recording_id": "rec-3",
                        "title": "Third Note",
                        "duration_seconds": 5.0,
                        "created_at": "2026-12-20T12:00:00Z",
                        "labels": ["urgent"],
                        "share_state": "private",
                    },
                ]
            }
            r_chg = engine.delta_probe()
            self.assertEqual(r_chg["status"], "ok")
            self.assertTrue(r_chg["any_changed"])
            self.assertTrue(r_chg["new_activity"])
            self.assertEqual(
                set(r_chg["changed_items"]),
                {"acct_demo:rec-1", "acct_demo:rec-2", "acct_demo:rec-3"},
            )
            self.assertEqual(set(r_chg["unseen_ids"]), {"acct_demo:rec-1", "acct_demo:rec-3"})
            self.assertEqual(len(r_chg["unseen_incoming"]), 2)
            self.assertIn("elapsed_seconds", r_chg)
            self.assertEqual(r_chg["errors"], [])
            client.get_transcription.assert_not_called()

    def test_delta_probe_preserves_prior_snapshot_on_error_and_respects_ignore_list(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            recs = [
                {
                    "recording_id": "rec-ok",
                    "title": "Allowed Note",
                    "duration_seconds": 10.0,
                    "created_at": "2026-12-20T10:00:00Z",
                    "labels": [],
                    "share_state": "private",
                },
                {
                    "recording_id": "rec-secret",
                    "title": "Private Note",
                    "duration_seconds": 20.0,
                    "created_at": "2026-12-20T10:05:00Z",
                    "labels": ["confidential"],
                    "share_state": "private",
                },
            ]
            engine, client, _vault, policy = self._build_engine(tmp, recs)
            policy.add_ignore("labels", "confidential")

            first = engine.delta_probe(seed_if_empty=True)
            self.assertEqual(first["checked_items"], ["acct_demo:rec-ok"])
            snap_path = watch_delta.default_delta_snapshot_path(engine.config_dir, "acct_demo")
            snap_before = snap_path.read_text(encoding="utf-8")

            # Simulate transient cloud error -> snapshot MUST remain untouched
            client.list_recordings.side_effect = RuntimeError("network timeout")
            err = engine.delta_probe()
            self.assertEqual(err["status"], "error")
            self.assertFalse(err["any_changed"])
            self.assertEqual(len(err["errors"]), 1)
            self.assertEqual(snap_path.read_text(encoding="utf-8"), snap_before)

    def test_auto_star_refcount_preserve_existing_and_toggle_repersist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            engine, _client, _vault, _policy = self._build_engine(tmp, [])
            star_state: dict[str, bool] = {"conv-pre": True, "conv-shared": False}
            calls: list[tuple[str, str, bool]] = []

            def fake_call(method: str, payload: dict, *, ls_address: str = "", csrf_token: str = ""):
                cid = payload["conversationId"]
                if method == "GetConversation":
                    return {"annotations": {"starred": star_state.get(cid, False)}}
                if method == "UpdateConversation":
                    val = bool(payload["annotations"]["starred"])
                    star_state[cid] = val
                    calls.append((method, cid, val))
                    return {"annotations": {"starred": val}}
                return None

            with patch.object(watch_delta, "_call_conversation_service", side_effect=fake_call):
                # 1. Pre-existing star must never be removed
                r_pre = engine.add_rule(
                    name="PreStar",
                    action="sync",
                    auto_star=True,
                    conversation_id="conv-pre",
                )
                self.assertTrue(r_pre["autoStar"]["wasAlreadyStarred"])
                self.assertFalse(r_pre["autoStar"]["autoStarred"])
                engine.toggle_rule(r_pre["id"], False)
                self.assertTrue(star_state["conv-pre"])
                engine.delete_rule(r_pre["id"])
                self.assertTrue(star_state["conv-pre"])

                # 2. Shared conversation refcount + toggle re-persist
                r_a = engine.add_rule(
                    name="SharedA",
                    action="sync",
                    auto_star=True,
                    conversation_id="conv-shared",
                )
                self.assertTrue(star_state["conv-shared"])
                self.assertTrue(r_a["autoStar"]["autoStarred"])
                r_b = engine.add_rule(
                    name="SharedB",
                    action="sync",
                    auto_star=True,
                    conversation_id="conv-shared",
                )
                # Disabling SharedB keeps star because SharedA is still enabled
                engine.toggle_rule(r_b["id"], False)
                self.assertTrue(star_state["conv-shared"])
                # Disabling SharedA now unstars and re-persists unstarred state to disk
                toggled_off = engine.toggle_rule(r_a["id"], False)
                self.assertFalse(star_state["conv-shared"])
                self.assertEqual(toggled_off["autoStar"]["status"], "unstarred")
                self.assertFalse(toggled_off["autoStar"]["autoStarred"])
                saved = json.loads(engine.rules_path.read_text(encoding="utf-8"))
                saved_a = next(r for r in saved if r["id"] == r_a["id"])
                self.assertEqual(saved_a["autoStar"]["status"], "unstarred")
                self.assertFalse(saved_a["autoStar"]["autoStarred"])

                # Re-enabling SharedA re-stars and re-persists
                toggled_on = engine.toggle_rule(r_a["id"], True)
                self.assertTrue(star_state["conv-shared"])
                self.assertEqual(toggled_on["autoStar"]["status"], "starred")
                self.assertTrue(toggled_on["autoStar"]["autoStarred"])

                # Deleting SharedA unstars
                del_res = engine.delete_rule(r_a["id"])
                self.assertFalse(star_state["conv-shared"])
                self.assertEqual(del_res["auto_unstar"]["status"], "unstarred")

    def test_cli_watch_probe_parsing_and_exit_codes(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(["watch", "probe", "--account", "acct_demo", "--seed", "--no-save"])
        self.assertEqual(args.cmd, "watch")
        self.assertEqual(args.w_cmd, "probe")
        self.assertEqual(args.account, "acct_demo")
        self.assertTrue(args.seed)
        self.assertTrue(args.no_save)

        with patch.object(cli.srv.watcher, "delta_probe", return_value={"status": "ok", "any_changed": False}):
            rc_ok = cli.main(["watch", "probe", "--seed"])
        self.assertEqual(rc_ok, 0)

        with patch.object(cli.srv.watcher, "delta_probe", return_value={"status": "error", "errors": [{"error": "boom"}]}):
            rc_err = cli.main(["watch", "probe"])
        self.assertEqual(rc_err, 1)


if __name__ == "__main__":
    unittest.main()
