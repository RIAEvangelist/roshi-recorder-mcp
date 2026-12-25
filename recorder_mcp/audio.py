"""Audio utilities: FFmpeg discovery, ffprobe metadata, SHA-256 hashing, clip cutting & playback."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .jspb import format_timestamp_ms, parse_timecode_to_seconds


def find_ffmpeg() -> str | None:
    """Locate system FFmpeg or fall back to zero-admin bundled `imageio-ffmpeg`."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return str(exe)
    except Exception:
        pass
    return None


def find_ffprobe() -> str | None:
    found = shutil.which("ffprobe")
    if found:
        return found
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        sibling = Path(ffmpeg).with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if sibling.exists():
            return str(sibling)
    return None


def compute_sha256(path: Path | str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_audio(path: Path | str) -> dict[str, Any]:
    """Inspect duration, creation_time, codec, sample rate, channels, and size."""
    p = Path(path)
    info: dict[str, Any] = {
        "path": str(p),
        "exists": p.exists(),
        "size_bytes": p.stat().st_size if p.exists() else 0,
        "duration_seconds": 0.0,
        "creation_time": "",
        "codec": "",
        "sample_rate": 0,
        "channels": 0,
    }
    if not p.exists():
        return info

    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(p),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                fmt = data.get("format", {})
                tags = fmt.get("tags", {}) if isinstance(fmt.get("tags"), dict) else {}
                if fmt.get("duration"):
                    info["duration_seconds"] = round(float(fmt["duration"]), 3)
                info["creation_time"] = str(
                    tags.get("creation_time") or tags.get("CREATION_TIME") or ""
                )
                for st in data.get("streams", []):
                    if st.get("codec_type") == "audio":
                        info["codec"] = str(st.get("codec_name", ""))
                        if st.get("sample_rate"):
                            info["sample_rate"] = int(st["sample_rate"])
                        if st.get("channels"):
                            info["channels"] = int(st["channels"])
                        if not info["creation_time"]:
                            st_tags = st.get("tags", {}) if isinstance(st.get("tags"), dict) else {}
                            info["creation_time"] = str(st_tags.get("creation_time", ""))
                        break
                return info
        except Exception:
            pass

    # Fallback: parse duration from `ffmpeg -i` stderr when only bundled imageio-ffmpeg exists
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        try:
            proc = subprocess.run(
                [ffmpeg, "-hide_banner", "-i", str(p)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            stderr = proc.stderr or ""
            m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
            if m_dur:
                h, m, s = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
                info["duration_seconds"] = round(h * 3600 + m * 60 + s, 3)
            m_ct = re.search(r"creation_time\s*:\s*([^\r\n]+)", stderr)
            if m_ct:
                info["creation_time"] = m_ct.group(1).strip()
        except Exception:
            pass
    return info


def extract_clip(
    source_audio: Path | str,
    output_path: Path | str,
    *,
    start_seconds: float,
    end_seconds: float | None = None,
    duration_seconds: float | None = None,
    output_format: str = "mp3",
    normalize: bool = False,
) -> dict[str, Any]:
    """Cut a timestamped clip from `source_audio` using FFmpeg."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg is not installed. Install `imageio-ffmpeg` (`pip install imageio-ffmpeg`) "
            "or system FFmpeg to extract audio clips."
        )
    src = Path(source_audio)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    start = max(0.0, float(start_seconds))
    if end_seconds is not None:
        dur = max(0.25, float(end_seconds) - start)
    elif duration_seconds is not None:
        dur = max(0.25, float(duration_seconds))
    else:
        dur = 15.0

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(f".part.{output_format.lstrip('.')}")

    fmt = output_format.strip().lower().lstrip(".")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{dur:.3f}"]
    if normalize:
        cmd.extend(["-af", "dynaudnorm"])
    if fmt == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
    elif fmt == "wav":
        cmd.extend(["-c:a", "pcm_s16le", "-ar", "16000", "-ac", "1"])
    elif fmt == "m4a":
        if normalize:
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.extend(["-c:a", "copy"])
    else:
        cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
    cmd.append(str(tmp))

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg clip extraction failed: {proc.stderr.strip()}")
    os.replace(tmp, out)

    return {
        "clip_path": str(out),
        "format": fmt,
        "start_seconds": round(start, 3),
        "end_seconds": round(start + dur, 3),
        "duration_seconds": round(dur, 3),
        "start_display": format_timestamp_ms(start * 1000),
        "end_display": format_timestamp_ms((start + dur) * 1000),
        "size_bytes": out.stat().st_size,
    }


def extract_wav_chunk(
    source_audio: Path | str,
    output_path: Path | str,
    *,
    start_seconds: float,
    duration_seconds: float,
    threads: int = 2,
    sample_rate: int = 16000,
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    """Stream-extract one bounded 16 kHz mono PCM WAV window via FFmpeg without loading full audio into RAM."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg is not installed. Install `imageio-ffmpeg` (`pip install imageio-ffmpeg`) "
            "or system FFmpeg to extract long-form transcription chunks."
        )
    src = Path(source_audio)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    start = max(0.0, float(start_seconds))
    dur = max(0.25, float(duration_seconds))
    worker_threads = max(1, min(8, int(threads)))

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part.wav")

    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(worker_threads),
        "-ss",
        f"{start:.3f}",
        "-i",
        str(src),
        "-t",
        f"{dur:.3f}",
        "-vn",
        "-sn",
        "-dn",
        "-c:a",
        "pcm_s16le",
        "-ar",
        str(int(sample_rate)),
        "-ac",
        "1",
        str(tmp),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds, check=False)
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg long-form chunk extraction failed: {proc.stderr.strip()}")
    os.replace(tmp, out)
    return {
        "chunk_path": str(out),
        "start_seconds": round(start, 3),
        "duration_seconds": round(dur, 3),
        "size_bytes": out.stat().st_size,
        "sha256": compute_sha256(out),
    }


def open_in_player(audio_path: Path | str) -> dict[str, Any]:
    """Launch the OS default audio player for `audio_path`."""
    target = Path(audio_path)
    if not target.exists():
        raise FileNotFoundError(f"Audio file not found: {target}")
    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return {"opened": True, "path": str(target)}
    except Exception as exc:
        return {"opened": False, "path": str(target), "error": str(exc)}


def resolve_section_window(
    *,
    turns: list[dict[str, Any]],
    start_time: str | int | float | None = None,
    end_time: str | int | float | None = None,
    start_turn_index: int | None = None,
    end_turn_index: int | None = None,
    query: str | None = None,
    pad_seconds: float = 2.0,
) -> dict[str, Any]:
    """Resolve a listen/clip time window from timestamps, turn indices, or transcript query."""
    matched_turns: list[dict[str, Any]] = []
    start_sec: float | None = None
    end_sec: float | None = None

    if start_time is not None:
        start_sec = parse_timecode_to_seconds(start_time)
        if end_time is not None:
            end_sec = parse_timecode_to_seconds(end_time)
        else:
            end_sec = start_sec + 20.0
    elif start_turn_index is not None:
        lo = max(0, int(start_turn_index))
        hi = int(end_turn_index) if end_turn_index is not None else lo
        selected = [t for t in turns if lo <= int(t.get("turn_index", -1)) <= hi]
        if not selected:
            raise LookupError(f"No turns found in index range [{lo}, {hi}].")
        matched_turns = selected
        start_sec = max(0.0, selected[0]["start_ms"] / 1000.0 - pad_seconds)
        end_sec = selected[-1]["end_ms"] / 1000.0 + pad_seconds
    elif query:
        q_low = query.strip().lower()
        hits = [t for t in turns if q_low in str(t.get("text", "")).lower()]
        if not hits:
            raise LookupError(f"No transcript turn matched query {query!r}.")
        first = hits[0]
        matched_turns = hits[:5]
        start_sec = max(0.0, first["start_ms"] / 1000.0 - pad_seconds)
        end_sec = max(first["end_ms"] / 1000.0, start_sec + 3.0) + pad_seconds
    else:
        raise ValueError("Specify start_time, start_turn_index, or query to select a section.")

    if not matched_turns and turns and start_sec is not None and end_sec is not None:
        s_ms = int(start_sec * 1000)
        e_ms = int(end_sec * 1000)
        matched_turns = [
            t for t in turns if int(t.get("end_ms", 0)) >= s_ms and int(t.get("start_ms", 0)) <= e_ms
        ]

    return {
        "start_seconds": round(max(0.0, start_sec or 0.0), 3),
        "end_seconds": round(max((start_sec or 0.0) + 0.5, end_sec or 15.0), 3),
        "matched_turns": matched_turns,
    }
