"""Tests for long-form (18+ hour) real-time safe-vault streaming transcription & SHA-256 chain."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

from recorder_mcp import cli, server as srv
from recorder_mcp.audio import find_ffmpeg
from recorder_mcp.content_tags import read_transcribing_marker, write_transcribing_marker
from recorder_mcp.longform_transcribe import (
    UNOFFICIAL_TRANSCRIPT_DISCLOSURE,
    get_longform_checkpoint_status,
    plan_audio_chunks,
    verify_longform_chain,
)
from recorder_mcp.policy import PrivacyPolicy
from recorder_mcp.sync import transcribe_vault_recording
from recorder_mcp.vault import RecordingsVault


def _make_wav(path: Path, duration_sec: float = 6.0, rate: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(rate * duration_sec)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return path


class TestLongformSafeVaultStreaming(unittest.TestCase):
    def test_plan_audio_chunks_supports_18_hours_plus(self) -> None:
        # 18 hours = 64,800s -> 72 chunks of 900s
        plan_18h = plan_audio_chunks(18 * 3600.0, chunk_seconds=900.0, overlap_seconds=0.0)
        self.assertEqual(len(plan_18h), 72)
        self.assertEqual(plan_18h[0]["nominal_start_ms"], 0)
        self.assertEqual(plan_18h[-1]["nominal_end_ms"], 18 * 3600 * 1000)
        for i in range(1, len(plan_18h)):
            self.assertEqual(plan_18h[i]["nominal_start_ms"], plan_18h[i - 1]["nominal_end_ms"])

        # 20 hours with 5s overlap
        plan_20h = plan_audio_chunks(20 * 3600.0, chunk_seconds=900.0, overlap_seconds=5.0)
        self.assertEqual(len(plan_20h), 80)
        self.assertEqual(plan_20h[1]["extract_start_seconds"], 895.0)
        self.assertEqual(plan_20h[1]["nominal_start_ms"], 900_000)

    def test_streaming_chunks_realtime_vault_sha256_resume_and_tamper_gate(self) -> None:
        if not find_ffmpeg():
            self.skipTest("FFmpeg / imageio-ffmpeg required for chunk slicing test")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pol = PrivacyPolicy(path=base / "policy.json")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)
            wav_src = _make_wav(base / "hearing_long.wav", duration_sec=6.0)
            rec = vault.import_local_audio(
                wav_src,
                title="Long Hearing",
                transcript_text="Initial Google draft before safe-vault streaming.",
            )
            rid = rec["recording_id"]

            chunk_payloads = {
                0: [
                    {"turn_id": "T1", "start": 0.2, "end": 1.4, "cluster_id": "D1", "text": "Court is now in session for chunk zero.", "word_count": 8},
                    {"turn_id": "T2", "start": 1.6, "end": 1.9, "cluster_id": "D2", "text": "Good morning Your Honor.", "word_count": 4},
                ],
                # Chunk 1 extracts from t=1.5s..4.0s (overlap 0.5s). Turn at local 0.1..0.3 (global 1.6..1.8) should be trimmed!
                1: [
                    {"turn_id": "T1", "start": 0.1, "end": 0.3, "cluster_id": "D2", "text": "Duplicate overlap turn that must be trimmed.", "word_count": 7},
                    {"turn_id": "T2", "start": 0.8, "end": 2.2, "cluster_id": "D1", "text": "Witness testified at chunk one.", "word_count": 5},
                ],
                # Chunk 2 extracts from t=3.5s..6.0s (overlap 0.5s).
                2: [
                    {"turn_id": "T1", "start": 0.7, "end": 2.1, "cluster_id": "D2", "text": "Closing remarks in chunk two.", "word_count": 5},
                ],
            }

            calls: list[dict[str, object]] = []
            progress_events: list[dict[str, object]] = []
            real_run = subprocess.run

            def _fake_subproc_crash_on_chunk2(cmd, **kwargs):
                if not cmd or cmd[0] != "roshi-transcription-cli":
                    return real_run(cmd, **kwargs)
                wav_arg = Path(cmd[2])
                idx = len(calls)
                calls.append({"idx": idx, "wav": wav_arg.name, "env": dict(kwargs.get("env") or {})})
                # Crash on chunk index 2 (3rd chunk)
                if "chunk_0002" in wav_arg.name:
                    m = MagicMock()
                    m.returncode = 1
                    m.stdout = ""
                    m.stderr = "Simulated GPU power loss on chunk 2"
                    return m
                chunk_num = int(wav_arg.stem.split("_")[1])
                job_dir = base / f"job_{chunk_num}"
                job_dir.mkdir(exist_ok=True)
                (job_dir / "turns.json").write_text(json.dumps(chunk_payloads[chunk_num]), encoding="utf-8")
                (job_dir / "speaker_map.json").write_text(
                    json.dumps(
                        {
                            "D1": {"cluster_id": "D1", "name": "Judge Sillman"},
                            "D2": {"cluster_id": "D2", "name": "Counsel"},
                        }
                    ),
                    encoding="utf-8",
                )
                m = MagicMock()
                m.returncode = 0
                m.stdout = json.dumps({"job_dir": str(job_dir)})
                m.stderr = ""
                return m

            with (
                patch("recorder_mcp.sync.detect_transcription_mcp", return_value={"installed": True, "command": ["roshi-transcription-cli"]}),
                patch("recorder_mcp.longform_transcribe.subprocess.run", side_effect=_fake_subproc_crash_on_chunk2),
            ):
                with self.assertRaises(RuntimeError):
                    transcribe_vault_recording(
                        vault,
                        rid,
                        stream_chunks=True,
                        chunk_seconds=2.0,
                        overlap_seconds=0.5,
                        resource_profile="balanced",
                        progress_callback=progress_events.append,
                    )

            # Assert thread limits were applied to worker subprocesses
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[0]["env"]["OMP_NUM_THREADS"], "2")
            self.assertEqual(calls[0]["env"]["OMP_WAIT_POLICY"], "PASSIVE")
            # Real-time commits persisted chunk 0 & chunk 1 BEFORE the crash on chunk 2!
            self.assertEqual(len(progress_events), 2)
            hits_partial = vault.search_vault("Witness testified")
            self.assertEqual(len(hits_partial), 1)
            self.assertFalse(vault.search_vault("Duplicate overlap turn"))

            ckpt = get_longform_checkpoint_status(vault, rid, verify_chain=True)
            self.assertTrue(ckpt["has_checkpoint"])
            self.assertEqual(ckpt["status"], "failed")
            self.assertEqual(ckpt["completed_chunks"], 2)
            self.assertEqual(ckpt["total_chunks"], 3)
            self.assertTrue(ckpt["resumable"])
            self.assertTrue(ckpt["chain_verification"]["valid"])
            self.assertEqual(ckpt["chain_verification"]["verified_chunks"], 2)
            self.assertEqual(ckpt["chain_verification"]["jsonl_verified_chunks"], 2)

            # Original Google transcript preserved
            t_dir = Path(hits_partial[0]["transcript_dir"])
            self.assertTrue((t_dir / "google_transcript.json").is_file())
            self.assertFalse(list(t_dir.glob("roshi-longform-*")), "Temporary chunk work dirs must be cleaned up")

            # Resume cleanly: only chunk 2 should run!
            resumed_calls: list[str] = []

            def _fake_subproc_resume_ok(cmd, **kwargs):
                if not cmd or cmd[0] != "roshi-transcription-cli":
                    return real_run(cmd, **kwargs)
                wav_arg = Path(cmd[2])
                resumed_calls.append(wav_arg.name)
                chunk_num = int(wav_arg.stem.split("_")[1])
                job_dir = base / f"job_resumed_{chunk_num}"
                job_dir.mkdir(exist_ok=True)
                (job_dir / "turns.json").write_text(json.dumps(chunk_payloads[chunk_num]), encoding="utf-8")
                (job_dir / "speaker_map.json").write_text(
                    json.dumps(
                        {
                            "D1": {"cluster_id": "D1", "name": "Judge Sillman"},
                            "D2": {"cluster_id": "D2", "name": "Counsel"},
                        }
                    ),
                    encoding="utf-8",
                )
                m = MagicMock()
                m.returncode = 0
                m.stdout = json.dumps({"job_dir": str(job_dir)})
                m.stderr = ""
                return m

            with (
                patch("recorder_mcp.sync.detect_transcription_mcp", return_value={"installed": True, "command": ["roshi-transcription-cli"]}),
                patch("recorder_mcp.longform_transcribe.subprocess.run", side_effect=_fake_subproc_resume_ok),
            ):
                res = transcribe_vault_recording(
                    vault,
                    rid,
                    stream_chunks=True,
                    chunk_seconds=2.0,
                    overlap_seconds=0.5,
                    resume=True,
                )

            self.assertEqual(resumed_calls, ["chunk_0002.wav"])
            self.assertEqual(res["status"], "transcribed")
            self.assertEqual(res["resumed_from_chunk"], 2)
            self.assertEqual(res["newly_transcribed_chunks"], 1)
            self.assertEqual(res["completed_chunks"], 3)
            self.assertEqual(res["disclosure"], UNOFFICIAL_TRANSCRIPT_DISCLOSURE)
            self.assertTrue(res["checkpoint"]["chain_verification"]["valid"])
            self.assertEqual(len(vault.search_vault("Closing remarks in chunk two")), 1)

            # Re-calling with resume=True after completion skips work cleanly
            with (
                patch("recorder_mcp.sync.detect_transcription_mcp", return_value={"installed": True, "command": ["roshi-transcription-cli"]}),
                patch("recorder_mcp.longform_transcribe.subprocess.run") as mock_should_not_run,
            ):
                again = transcribe_vault_recording(
                    vault,
                    rid,
                    stream_chunks=True,
                    chunk_seconds=2.0,
                    overlap_seconds=0.5,
                    resume=True,
                )
                mock_should_not_run.assert_not_called()
                self.assertTrue(again["resumed_already_completed"])

            # Tamper detection: corrupt SQLite chunk turns_json and verify chain fails closed!
            t_conn = sqlite3.connect(str(vault.db_path))
            try:
                t_conn.execute(
                    "UPDATE longform_transcription_chunks SET turns_json = ? WHERE recording_id = ? AND chunk_index = 1",
                    ('[{"start_ms":2000,"end_ms":3000,"text":"TAMPERED","speaker":"Evil"}]', rid),
                )
                t_conn.commit()
            finally:
                t_conn.close()
            tampered_check = verify_longform_chain(vault, rid)
            self.assertFalse(tampered_check["valid"])
            self.assertTrue(any("tamper" in err.lower() for err in tampered_check["errors"]))

            with (
                patch("recorder_mcp.sync.detect_transcription_mcp", return_value={"installed": True, "command": ["roshi-transcription-cli"]}),
                self.assertRaises(RuntimeError),
            ):
                transcribe_vault_recording(
                    vault,
                    rid,
                    stream_chunks=True,
                    chunk_seconds=2.0,
                    overlap_seconds=0.5,
                    resume=True,
                )

    def test_midstream_privacy_ignore_and_long_running_heartbeat(self) -> None:
        if not find_ffmpeg():
            self.skipTest("FFmpeg / imageio-ffmpeg required")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pol = PrivacyPolicy(path=base / "policy.json")
            pol.add_ignore("keywords", "sealed-grand-jury")
            vault = RecordingsVault(vault_dir=base / "vault", policy=pol)
            wav_src = _make_wav(base / "secret.wav", duration_sec=4.0)
            rec = vault.import_local_audio(wav_src, title="Normal Title")
            rid = rec["recording_id"]

            real_run = subprocess.run

            def _fake_blocked(cmd, **kwargs):
                if not cmd or cmd[0] != "roshi-transcription-cli":
                    return real_run(cmd, **kwargs)
                job_dir = base / "job_priv"
                job_dir.mkdir(exist_ok=True)
                (job_dir / "turns.json").write_text(
                    json.dumps([{"start": 0.1, "end": 1.0, "cluster_id": "D1", "text": "Discussing sealed-grand-jury exhibits."}]),
                    encoding="utf-8",
                )
                (job_dir / "speaker_map.json").write_text(json.dumps({"D1": {"name": "Speaker 1"}}), encoding="utf-8")
                m = MagicMock()
                m.returncode = 0
                m.stdout = json.dumps({"job_dir": str(job_dir)})
                m.stderr = ""
                return m

            with (
                patch("recorder_mcp.sync.detect_transcription_mcp", return_value={"installed": True, "command": ["roshi-transcription-cli"]}),
                patch("recorder_mcp.longform_transcribe.subprocess.run", side_effect=_fake_blocked),
                self.assertRaises(PermissionError),
            ):
                transcribe_vault_recording(vault, rid, stream_chunks=True, chunk_seconds=2.0)

            # Long-running 18-hour .transcribing.json heartbeat must remain alive when updated_epoch is recent
            t_dir = Path(rec["transcript_dir"])
            marker = write_transcribing_marker(
                t_dir,
                recording_id=rid,
                title="Long",
                profile="dual",
                stage="Streaming chunk 45/72",
                completed_chunks=45,
                total_chunks=72,
                covered_display="11:15:00",
            )
            self.assertIsNotNone(marker)
            payload = json.loads(marker.read_text(encoding="utf-8"))
            payload["started_epoch"] = time.time() - (11 * 3600)
            payload["updated_epoch"] = time.time() - 5
            marker.write_text(json.dumps(payload), encoding="utf-8")
            live = read_transcribing_marker(t_dir)
            self.assertIsNotNone(live)
            self.assertGreaterEqual(live["elapsed_seconds"], 10 * 3600)

    def test_mcp_tool_and_cli_checkpoint_registered(self) -> None:
        tools = list(srv.mcp._tool_manager._tools.keys())
        self.assertIn("get_transcription_checkpoint", tools)
        parser = cli.build_parser()
        args = parser.parse_args(["checkpoint", "rec-123", "--no-verify"])
        self.assertEqual(args.cmd, "checkpoint")
        self.assertEqual(args.recording_id, "rec-123")
        self.assertTrue(args.no_verify)


if __name__ == "__main__":
    unittest.main()
