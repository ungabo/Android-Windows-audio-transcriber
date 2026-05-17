#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable


APP_ROOT = Path(__file__).resolve().parent
ADCUTFORGE_ROOT = Path(
    os.getenv("ADCUTFORGE_ROOT", r"C:\Users\Gabe\Documents\Codex\2026-05-08\podcast ad remover")
)
DEFAULT_FFMPEG = ADCUTFORGE_ROOT / "tools" / "ffmpeg.exe"
DEFAULT_WHISPER_CLI = ADCUTFORGE_ROOT / "tools" / "whisper-cli.exe"
DEFAULT_WHISPER_MODEL = ADCUTFORGE_ROOT / "tools" / "models" / "ggml-base.bin"
DEFAULT_PARAKEET_PYTHON = ADCUTFORGE_ROOT / "parakeet-runtime" / "Scripts" / "python.exe"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PARAKEET_LOCK = threading.Lock()


@dataclass(frozen=True)
class Segment:
    index: int
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int
    ffmpeg: str
    whisper_cli: str
    whisper_model: str
    whisper_threads: int
    parakeet_python: str
    parakeet_model: str
    max_upload_mb: int


class RequestError(RuntimeError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def create_job(server: ThreadingHTTPServer, filename: str, requested_engine: str, uploaded_bytes: int) -> str:
    job_id = uuid.uuid4().hex
    job = {
        "ok": True,
        "job_id": job_id,
        "status": "queued",
        "progress": 0.0,
        "stage": "Queued",
        "filename": filename,
        "uploaded_bytes": uploaded_bytes,
        "requested_engine": requested_engine,
        "selected_engine": "",
        "text": "",
        "timestamped_text": "",
        "word_count": 0,
        "results": {},
        "error": "",
        "created_at": utc_now(),
        "updated_at": utc_now(),
    }
    with server.jobs_lock:  # type: ignore[attr-defined]
        server.jobs[job_id] = job  # type: ignore[attr-defined]
    return job_id


def update_job(server: ThreadingHTTPServer, job_id: str, **updates: Any) -> None:
    with server.jobs_lock:  # type: ignore[attr-defined]
        job = server.jobs.get(job_id)  # type: ignore[attr-defined]
        if not job:
            return
        job.update(updates)
        job["updated_at"] = utc_now()


def job_payload(server: ThreadingHTTPServer, job_id: str) -> dict[str, Any] | None:
    with server.jobs_lock:  # type: ignore[attr-defined]
        job = server.jobs.get(job_id)  # type: ignore[attr-defined]
        return dict(job) if job else None


def path_text(path: Path) -> str:
    return str(path.resolve())


def resolve_command(value: str) -> str:
    candidate = Path(value)
    if candidate.exists():
        return str(candidate)
    found = shutil.which(value)
    return found or value


def run_process(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    on_line: Callable[[str], None] | None = None,
) -> str:
    started = time.perf_counter()
    process = subprocess.Popen(
        command,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        env=env,
    )
    output_lines: list[str] = []
    assert process.stdout is not None
    for line in process.stdout:
        cleaned = line.rstrip("\r\n")
        if cleaned:
            output_lines.append(cleaned)
            print(cleaned, flush=True)
            if on_line:
                on_line(cleaned)
    code = process.wait()
    output = "\n".join(output_lines)
    if code != 0:
        tail = "\n".join(output_lines[-18:])
        elapsed = time.perf_counter() - started
        raise RuntimeError(tail or f"Command failed with exit code {code} after {elapsed:.1f}s.")
    return output


def sanitize_filename(value: str) -> str:
    decoded = urllib.parse.unquote(value or "")
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", decoded)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:140] or "audio"


def input_extension(filename: str, content_type: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix and re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        return suffix
    lower = content_type.lower()
    if "wav" in lower:
        return ".wav"
    if "mp4" in lower or "m4a" in lower or "aac" in lower:
        return ".m4a"
    if "ogg" in lower:
        return ".ogg"
    if "webm" in lower:
        return ".webm"
    return ".mp3"


def copy_chunked_body(handler: BaseHTTPRequestHandler, target: Path, limit_bytes: int) -> int:
    total = 0
    with target.open("wb") as handle:
        while True:
            line = handler.rfile.readline()
            if not line:
                break
            size_text = line.split(b";", 1)[0].strip()
            if not size_text:
                continue
            size = int(size_text, 16)
            if size == 0:
                while True:
                    trailer = handler.rfile.readline()
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                break
            remaining = size
            while remaining > 0:
                chunk = handler.rfile.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise RequestError("Upload ended unexpectedly.", 400)
                handle.write(chunk)
                total += len(chunk)
                remaining -= len(chunk)
                if total > limit_bytes:
                    raise RequestError("Upload is larger than the configured limit.", 413)
            handler.rfile.read(2)
    return total


def copy_request_body(handler: BaseHTTPRequestHandler, target: Path, limit_bytes: int) -> int:
    transfer = (handler.headers.get("Transfer-Encoding") or "").lower()
    if "chunked" in transfer:
        return copy_chunked_body(handler, target, limit_bytes)

    length_text = handler.headers.get("Content-Length")
    if not length_text:
        raise RequestError("Missing Content-Length. Try selecting the file from Android file picker again.", 411)
    try:
        remaining = int(length_text)
    except ValueError as exc:
        raise RequestError("Invalid Content-Length.", 400) from exc
    if remaining > limit_bytes:
        raise RequestError("Upload is larger than the configured limit.", 413)

    total = 0
    with target.open("wb") as handle:
        while remaining > 0:
            chunk = handler.rfile.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise RequestError("Upload ended unexpectedly.", 400)
            handle.write(chunk)
            total += len(chunk)
            remaining -= len(chunk)
    return total


def convert_to_wav(config: ServerConfig, source: Path, wav_path: Path) -> None:
    ffmpeg = resolve_command(config.ffmpeg)
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "wav",
        str(wav_path),
    ]
    run_process(command)
    if not wav_path.exists() or wav_path.stat().st_size == 0:
        raise RuntimeError("FFmpeg did not create a WAV file.")


def clean_segment_text(text: str) -> str:
    text = text.replace("\ufeff", " ")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\[(?:BLANK_AUDIO|MUSIC|SILENCE|NOISE|APPLAUSE)\]", "", text, flags=re.I)
    text = re.sub(r"\((?:music|silence|noise|applause)\)", "", text, flags=re.I)
    return text.strip()


def parse_timestamp(value: str) -> float | None:
    match = re.search(r"(?P<h>\d+):(?P<m>\d{2}):(?P<s>\d{2}(?:\.\d+)?)", value)
    if not match:
        return None
    return int(match.group("h")) * 3600 + int(match.group("m")) * 60 + float(match.group("s"))


def offset_value_to_seconds(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) / 1000.0 if float(value) > 1000 else float(value)
    if isinstance(value, str):
        parsed = parse_timestamp(value)
        if parsed is not None:
            return parsed
        try:
            return float(value)
        except ValueError:
            return None
    return None


def offsets_to_seconds(segment: dict[str, Any], key: str) -> float | None:
    offsets = segment.get("offsets") or {}
    value = offsets.get(key) if isinstance(offsets, dict) else None
    parsed = offset_value_to_seconds(value)
    if parsed is not None:
        return parsed
    for fallback in (key, "start" if key == "from" else "end"):
        parsed = offset_value_to_seconds(segment.get(fallback))
        if parsed is not None:
            return parsed
    timestamps = segment.get("timestamps") or segment.get("timestamp") or {}
    if isinstance(timestamps, dict):
        parsed = offset_value_to_seconds(timestamps.get(key))
        if parsed is not None:
            return parsed
    return None


def load_segments(json_path: Path) -> list[Segment]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    if data.get("backend") == "parakeet":
        raw_segments = data.get("segments") or []
        out: list[Segment] = []
        for fallback_index, raw in enumerate(raw_segments):
            if not isinstance(raw, dict):
                continue
            text = clean_segment_text(str(raw.get("text", "")))
            start = raw.get("start")
            end = raw.get("end")
            if text and isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
                out.append(Segment(int(raw.get("index", fallback_index)), float(start), float(end), text))
        return out

    raw_segments = data.get("transcription") or data.get("segments") or []
    if not isinstance(raw_segments, list):
        return []
    out: list[Segment] = []
    for fallback_index, raw in enumerate(raw_segments):
        if not isinstance(raw, dict):
            continue
        text = clean_segment_text(str(raw.get("text", "")))
        start = offsets_to_seconds(raw, "from")
        end = offsets_to_seconds(raw, "to")
        if text and start is not None and end is not None and end >= start:
            out.append(Segment(int(raw.get("id", fallback_index)), start, end, text))
    return out


def format_seconds(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    millis = int(round((seconds - total) * 1000))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}.{millis:03d}"
    return f"{minutes:02d}:{secs:02d}.{millis:03d}"


def format_clean_transcript(segments: list[Segment]) -> str:
    paragraph_chunks: list[list[str]] = [[]]
    previous_end: float | None = None
    for segment in segments:
        current = " ".join(paragraph_chunks[-1])
        gap = segment.start - previous_end if previous_end is not None else 0.0
        sentence_boundary = bool(re.search(r'[.!?]"?$', current))
        should_break = paragraph_chunks[-1] and (gap >= 1.35 or (len(current) >= 650 and sentence_boundary))
        if should_break:
            paragraph_chunks.append([])
        paragraph_chunks[-1].append(segment.text)
        previous_end = segment.end
    paragraphs = [clean_segment_text(" ".join(chunk)) for chunk in paragraph_chunks]
    return "\n\n".join(part for part in paragraphs if part).strip()


def format_timestamped_transcript(segments: list[Segment]) -> str:
    return "\n".join(
        f"[{format_seconds(segment.start)} --> {format_seconds(segment.end)}] {segment.text}"
        for segment in segments
    ).strip()


def transcribe_whisper(
    config: ServerConfig,
    wav_path: Path,
    work_dir: Path,
    progress_cb: Callable[[float, str, str], None] | None = None,
) -> dict[str, Any]:
    whisper = Path(config.whisper_cli)
    model = Path(config.whisper_model)
    if not whisper.is_file():
        raise RuntimeError(f"Whisper CLI not found: {whisper}")
    if not model.is_file():
        raise RuntimeError(f"Whisper model not found: {model}")

    output_base = work_dir / "whisper-output"
    command = [
        str(whisper),
        "-m",
        str(model),
        "-f",
        str(wav_path),
        "-l",
        "auto",
        "-t",
        str(config.whisper_threads),
        "-otxt",
        "-oj",
        "-of",
        str(output_base),
        "-nt",
        "-pp",
        "-np",
    ]
    if progress_cb:
        progress_cb(0.0, "Starting Whisper", "")

    def handle_line(line: str) -> None:
        match = re.search(r"progress\s*=\s*(\d+(?:\.\d+)?)%", line)
        if match and progress_cb:
            whisper_percent = max(0.0, min(100.0, float(match.group(1))))
            progress_cb(whisper_percent, "Whisper transcribing", "")

    logs = run_process(command, on_line=handle_line)
    json_path = output_base.with_suffix(".json")
    if not json_path.exists():
        raise RuntimeError("Whisper completed but did not create JSON output.")
    segments = load_segments(json_path)
    if not segments:
        raise RuntimeError("Whisper returned no transcript segments.")
    text = format_clean_transcript(segments)
    if progress_cb:
        progress_cb(100.0, "Whisper complete", text)
    return {
        "text": text,
        "timestamped_text": format_timestamped_transcript(segments),
        "segments": [segment.__dict__ for segment in segments],
        "logs": logs,
    }


PARAKEET_SCRIPT = r'''
import json
import math
import os
import sys
import tempfile
import wave
import audioop

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

audio_path, output_path, model_name = sys.argv[1], sys.argv[2], sys.argv[3]
chunk_seconds = max(15.0, float(os.environ.get("PARAKEET_CHUNK_SECONDS", "30")))

try:
    import torch
    import nemo.collections.asr as nemo_asr
except Exception as exc:
    raise SystemExit(
        "Parakeet backend needs PyTorch and NVIDIA NeMo in this Python environment. "
        "Install with: pip install -U torch torchaudio nemo_toolkit[asr]\n"
        f"Import error: {exc}"
    )


def pick(mapping, *names):
    for name in names:
        if isinstance(mapping, dict) and name in mapping:
            return mapping[name]
        if hasattr(mapping, name):
            return getattr(mapping, name)
    return None


def format_seconds(seconds):
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def item_text(item):
    text = getattr(item, "text", None)
    if text is None and isinstance(item, dict):
        text = item.get("text")
    return "" if text is None else str(text)


def item_timestamps(item):
    timestamps = getattr(item, "timestamp", None)
    if timestamps is None and isinstance(item, dict):
        timestamps = item.get("timestamp")
    if timestamps is None:
        timestep = getattr(item, "timestep", None)
        if timestep is not None:
            timestamps = timestep
    return timestamps or {}


def segments_from_item(item, offset, fallback_end):
    text = item_text(item).strip()
    timestamps = item_timestamps(item)
    raw_segments = timestamps.get("segment") or timestamps.get("segments") or []
    raw_words = timestamps.get("word") or timestamps.get("words") or []

    out = []
    for seg in raw_segments:
        start = pick(seg, "start", "start_time", "start_offset")
        end = pick(seg, "end", "end_time", "end_offset")
        seg_text = pick(seg, "segment", "text", "word")
        if start is None or end is None:
            continue
        out.append({"start": offset + float(start), "end": offset + float(end), "text": str(seg_text or "").strip()})

    if not out and raw_words:
        current = []
        start = None
        end = None
        for word in raw_words:
            word_start = pick(word, "start", "start_time", "start_offset")
            word_end = pick(word, "end", "end_time", "end_offset")
            word_text = pick(word, "word", "text")
            if word_start is None or word_end is None:
                continue
            if start is None:
                start = offset + float(word_start)
            end = offset + float(word_end)
            current.append(str(word_text or "").strip())
            joined = " ".join(part for part in current if part)
            if len(joined) >= 220 or joined.endswith((".", "?", "!")):
                out.append({"start": start, "end": end, "text": joined})
                current = []
                start = None
                end = None
        if current and start is not None and end is not None:
            out.append({"start": start, "end": end, "text": " ".join(current)})

    if not out and text:
        out.append({"start": offset, "end": fallback_end, "text": text})
    return out, text


def write_chunk(source, target, start_frame, frame_count):
    with wave.open(source, "rb") as reader:
        params = reader.getparams()
        reader.setpos(start_frame)
        frames = reader.readframes(frame_count)
    with wave.open(target, "wb") as writer:
        writer.setparams(params)
        writer.writeframes(frames)
    return audioop.rms(frames, params.sampwidth) if frames else 0


model = nemo_asr.models.ASRModel.from_pretrained(model_name=model_name)
if torch.cuda.is_available():
    model = model.to("cuda")
model.eval()

with wave.open(audio_path, "rb") as wav:
    frame_rate = wav.getframerate()
    frame_count = wav.getnframes()
duration = frame_count / frame_rate if frame_rate else 0.0
chunk_frames = max(1, int(frame_rate * chunk_seconds))
chunk_ranges = []
cursor = 0
while cursor < frame_count:
    end = min(cursor + chunk_frames, frame_count)
    chunk_ranges.append((cursor, end))
    cursor = end
min_tail_frames = int(frame_rate * 15)
if len(chunk_ranges) > 1 and (chunk_ranges[-1][1] - chunk_ranges[-1][0]) < min_tail_frames:
    previous_start, _previous_end = chunk_ranges[-2]
    chunk_ranges[-2] = (previous_start, frame_count)
    chunk_ranges.pop()
chunk_count = max(1, len(chunk_ranges))

segments = []
texts = []


def write_output(partial):
    for index, segment in enumerate(segments):
        segment["index"] = index
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "backend": "parakeet",
                "model": model_name,
                "chunk_seconds": chunk_seconds,
                "duration": duration,
                "partial": bool(partial),
                "text": " ".join(texts),
                "segments": segments,
            },
            handle,
            indent=2,
        )


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
    for chunk_index, (start_frame, end_frame) in enumerate(chunk_ranges):
        frames_this_chunk = end_frame - start_frame
        start_seconds = start_frame / frame_rate
        end_seconds = (start_frame + frames_this_chunk) / frame_rate
        chunk_path = os.path.join(temp_dir, f"chunk-{chunk_index:04d}.wav")
        rms = write_chunk(audio_path, chunk_path, start_frame, frames_this_chunk)
        print(
            f"Parakeet chunk {chunk_index + 1}/{chunk_count}: "
            f"{format_seconds(start_seconds)}-{format_seconds(end_seconds)}",
            flush=True,
        )
        if rms < 20:
            print(f"Skipping near-silent chunk {chunk_index + 1}/{chunk_count}", flush=True)
            try:
                os.remove(chunk_path)
            except OSError:
                pass
            continue
        try:
            outputs = model.transcribe([chunk_path], timestamps=True)
            if not outputs:
                continue
            item = outputs[0]
            chunk_segments, chunk_text = segments_from_item(item, start_seconds, end_seconds)
        except torch.OutOfMemoryError as exc:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            raise SystemExit(
                "Parakeet ran out of GPU memory while processing a chunk. "
                "Close other GPU-heavy apps or lower PARAKEET_CHUNK_SECONDS. "
                f"Original error: {exc}"
            )
        segments.extend(chunk_segments)
        if chunk_text.strip():
            texts.append(chunk_text.strip())
        write_output(True)
        print(f"Parakeet partial {chunk_index + 1}/{chunk_count}", flush=True)
        try:
            os.remove(chunk_path)
        except OSError:
            pass
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

write_output(False)
'''


def transcribe_parakeet(
    config: ServerConfig,
    wav_path: Path,
    work_dir: Path,
    progress_cb: Callable[[float, str, str], None] | None = None,
) -> dict[str, Any]:
    python = Path(config.parakeet_python)
    if not python.is_file():
        raise RuntimeError(f"Parakeet Python not found: {python}")
    runner = work_dir / "parakeet_runner.py"
    output_json = work_dir / "parakeet-output.json"
    runner.write_text(PARAKEET_SCRIPT, encoding="utf-8")
    command = [str(python), str(runner), str(wav_path), str(output_json), config.parakeet_model]
    env = os.environ.copy()
    cache_root = python.parents[1] / "model-cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    env.setdefault("HF_HOME", str(cache_root / "huggingface"))
    env.setdefault("NEMO_HOME", str(cache_root / "nemo"))
    env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    env.setdefault("PARAKEET_CHUNK_SECONDS", "30")
    if (cache_root / "huggingface").exists():
        env.setdefault("HF_HUB_OFFLINE", "1")

    if progress_cb:
        progress_cb(0.0, "Starting Parakeet", "")

    def handle_line(line: str) -> None:
        if not progress_cb:
            return
        if "successfully restored" in line or "Tokenizer" in line:
            progress_cb(25.0, "Loading Parakeet model", "")
            return
        chunk_match = re.search(r"Parakeet chunk\s+(\d+)/(\d+)", line)
        if chunk_match:
            current = int(chunk_match.group(1))
            total = max(1, int(chunk_match.group(2)))
            progress_cb(35.0 + ((current - 1) / total) * 55.0, f"Parakeet chunk {current}/{total}", "")
            return
        partial_match = re.search(r"Parakeet partial\s+(\d+)/(\d+)", line)
        if partial_match:
            current = int(partial_match.group(1))
            total = max(1, int(partial_match.group(2)))
            partial_text = ""
            try:
                segments = load_segments(output_json)
                partial_text = format_clean_transcript(segments)
            except Exception:
                partial_text = ""
            progress_cb(35.0 + (current / total) * 55.0, f"Parakeet partial {current}/{total}", partial_text)

    with PARAKEET_LOCK:
        logs = run_process(command, env=env, on_line=handle_line)
    if not output_json.exists():
        raise RuntimeError("Parakeet completed but did not create JSON output.")
    segments = load_segments(output_json)
    if not segments:
        raise RuntimeError("Parakeet returned no transcript segments.")
    text = format_clean_transcript(segments)
    if progress_cb:
        progress_cb(100.0, "Parakeet complete", text)
    return {
        "text": text,
        "timestamped_text": format_timestamped_transcript(segments),
        "segments": [segment.__dict__ for segment in segments],
        "logs": logs,
    }


def engine_available(config: ServerConfig, engine: str) -> bool:
    if engine == "whisper":
        return Path(config.whisper_cli).is_file() and Path(config.whisper_model).is_file()
    if engine == "parakeet":
        return Path(config.parakeet_python).is_file()
    return False


def run_engine(
    config: ServerConfig,
    engine: str,
    wav_path: Path,
    parent_dir: Path,
    progress_cb: Callable[[float, str, str], None] | None = None,
) -> dict[str, Any]:
    work_dir = parent_dir / engine
    work_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    try:
        if engine == "whisper":
            payload = transcribe_whisper(config, wav_path, work_dir, progress_cb)
        elif engine == "parakeet":
            payload = transcribe_parakeet(config, wav_path, work_dir, progress_cb)
        else:
            raise RuntimeError(f"Unknown engine: {engine}")
        elapsed = time.perf_counter() - started
        text = payload["text"]
        return {
            "ok": True,
            "engine": engine,
            "elapsed_seconds": round(elapsed, 3),
            "text": text,
            "timestamped_text": payload.get("timestamped_text", ""),
            "word_count": len(text.split()),
            "segments": payload.get("segments", []),
        }
    except Exception as exc:
        elapsed = time.perf_counter() - started
        return {
            "ok": False,
            "engine": engine,
            "elapsed_seconds": round(elapsed, 3),
            "error": str(exc),
        }


def candidate_engines(config: ServerConfig, requested: str) -> list[str]:
    requested = (requested or "auto").strip().lower()
    if requested == "compare":
        return ["whisper", "parakeet"]
    if requested == "auto":
        return ["parakeet", "whisper"] if engine_available(config, "parakeet") else ["whisper"]
    if requested in ("whisper", "parakeet"):
        return [requested]
    raise RequestError("engine must be whisper, parakeet, compare, or auto.", 400)


def transcribe_upload(
    config: ServerConfig,
    source_path: Path,
    requested_engine: str,
    temp_root: Path,
    progress_cb: Callable[[float, str, str], None] | None = None,
) -> dict[str, Any]:
    wav_path = temp_root / "audio.wav"
    conversion_start = time.perf_counter()
    if progress_cb:
        progress_cb(2.0, "Converting audio", "")
    convert_to_wav(config, source_path, wav_path)
    conversion_seconds = time.perf_counter() - conversion_start
    if progress_cb:
        progress_cb(10.0, "Audio converted", "")

    results: dict[str, Any] = {}
    successful: list[dict[str, Any]] = []
    engines = candidate_engines(config, requested_engine)
    engine_count = max(1, len(engines))
    for engine_index, engine in enumerate(engines):
        if not engine_available(config, engine):
            results[engine] = {"ok": False, "engine": engine, "error": f"{engine} is not available."}
            continue

        def engine_progress(engine_percent: float, stage: str, text: str, *, index: int = engine_index, name: str = engine) -> None:
            if not progress_cb:
                return
            span = 85.0 / engine_count
            overall = 10.0 + index * span + max(0.0, min(100.0, engine_percent)) / 100.0 * span
            label = stage if engine_count == 1 else f"{name}: {stage}"
            progress_cb(overall, label, text)

        result = run_engine(config, engine, wav_path, temp_root, engine_progress)
        results[engine] = result
        if result.get("ok"):
            successful.append(result)
            if requested_engine == "auto":
                break

    if not successful:
        errors = "; ".join(f"{name}: {item.get('error', 'failed')}" for name, item in results.items())
        raise RuntimeError(errors or "No transcription engine succeeded.")

    selected = min(successful, key=lambda item: float(item.get("elapsed_seconds", 999999)))
    if progress_cb:
        progress_cb(100.0, "Complete", selected.get("text", ""))
    return {
        "ok": True,
        "requested_engine": requested_engine,
        "selected_engine": selected["engine"],
        "elapsed_seconds": selected["elapsed_seconds"],
        "conversion_seconds": round(conversion_seconds, 3),
        "text": selected["text"],
        "timestamped_text": selected.get("timestamped_text", ""),
        "word_count": selected.get("word_count", 0),
        "results": results,
    }


def process_job(
    server: ThreadingHTTPServer,
    config: ServerConfig,
    job_id: str,
    source_path: Path,
    requested_engine: str,
    temp_root: Path,
    started: float,
) -> None:
    def progress(percent: float, stage: str, text: str) -> None:
        updates: dict[str, Any] = {
            "status": "running",
            "progress": round(max(0.0, min(100.0, percent)), 1),
            "stage": stage,
        }
        if text:
            updates["text"] = text
            updates["word_count"] = len(text.split())
        update_job(server, job_id, **updates)

    try:
        update_job(server, job_id, status="running", progress=1.0, stage="Starting")
        result = transcribe_upload(config, source_path, requested_engine, temp_root, progress)
        result["status"] = "completed"
        result["progress"] = 100.0
        result["stage"] = "Complete"
        result["total_request_seconds"] = round(time.perf_counter() - started, 3)
        update_job(server, job_id, **result)
    except Exception as exc:
        update_job(
            server,
            job_id,
            status="failed",
            progress=100.0,
            stage="Failed",
            error=str(exc),
            total_request_seconds=round(time.perf_counter() - started, 3),
        )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
        update_job(server, job_id, temp_deleted=True)


def local_ipv4_addresses() -> list[str]:
    addresses: set[str] = {"127.0.0.1"}
    try:
        for address in socket.gethostbyname_ex(socket.gethostname())[2]:
            if "." in address and not address.startswith("127."):
                addresses.add(address)
    except Exception:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        address = probe.getsockname()[0]
        if address:
            addresses.add(address)
        probe.close()
    except Exception:
        pass
    return sorted(addresses)


class Handler(BaseHTTPRequestHandler):
    server_version = "AudioTranscriberService/0.1"

    @property
    def config(self) -> ServerConfig:
        return self.server.config  # type: ignore[attr-defined]

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/health":
            engines = [engine for engine in ("whisper", "parakeet") if engine_available(self.config, engine)]
            self.send_json(200, {
                "ok": True,
                "service": "audio-transcriber-windows",
                "engines": engines,
                "whisper_available": engine_available(self.config, "whisper"),
                "parakeet_available": engine_available(self.config, "parakeet"),
                "ffmpeg": self.config.ffmpeg,
                "whisper_cli": self.config.whisper_cli,
                "whisper_model": self.config.whisper_model,
                "parakeet_python": self.config.parakeet_python,
                "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })
            return
        if parsed.path == "/":
            self.send_json(200, {"ok": True, "message": "Audio Transcriber service is running."})
            return
        if parsed.path.startswith("/api/jobs/"):
            job_id = parsed.path.rsplit("/", 1)[-1]
            payload = job_payload(self.server, job_id)
            if payload is None:
                self.send_json(404, {"ok": False, "error": "Job not found"})
                return
            self.send_json(200, payload)
            return
        self.send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in ("/api/transcribe", "/api/jobs"):
            self.send_json(404, {"ok": False, "error": "Not found"})
            return

        query = urllib.parse.parse_qs(parsed.query)
        requested_engine = (query.get("engine") or ["auto"])[0].lower()
        filename = sanitize_filename(self.headers.get("X-File-Name") or "audio")
        ext = input_extension(filename, self.headers.get("Content-Type") or "")
        limit_bytes = max(1, self.config.max_upload_mb) * 1024 * 1024
        started = time.perf_counter()
        try:
            if parsed.path == "/api/jobs":
                temp_dir = Path(tempfile.mkdtemp(prefix="audio-transcriber-job-"))
                source_path = temp_dir / f"upload{ext}"
                try:
                    uploaded_bytes = copy_request_body(self, source_path, limit_bytes)
                    if uploaded_bytes <= 0:
                        raise RequestError("Upload was empty.", 400)
                    job_id = create_job(self.server, filename, requested_engine, uploaded_bytes)
                    print(f"Queued job {job_id} from {self.client_address[0]} as {filename}", flush=True)
                    worker = threading.Thread(
                        target=process_job,
                        args=(self.server, self.config, job_id, source_path, requested_engine, temp_dir, started),
                        daemon=True,
                    )
                    worker.start()
                    self.send_json(202, {
                        "ok": True,
                        "job_id": job_id,
                        "status": "queued",
                        "status_url": f"/api/jobs/{job_id}",
                        "uploaded_bytes": uploaded_bytes,
                        "filename": filename,
                    })
                except Exception:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    raise
                return

            with tempfile.TemporaryDirectory(prefix="audio-transcriber-") as temp_dir_text:
                temp_dir = Path(temp_dir_text)
                source_path = temp_dir / f"upload{ext}"
                uploaded_bytes = copy_request_body(self, source_path, limit_bytes)
                if uploaded_bytes <= 0:
                    raise RequestError("Upload was empty.", 400)
                print(f"Received {uploaded_bytes} bytes from {self.client_address[0]} as {filename}", flush=True)
                result = transcribe_upload(self.config, source_path, requested_engine, temp_dir)
                result["uploaded_bytes"] = uploaded_bytes
                result["filename"] = filename
                result["total_request_seconds"] = round(time.perf_counter() - started, 3)
                self.send_json(200, result)
        except RequestError as exc:
            self.send_json(exc.status, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self.send_json(500, {"ok": False, "error": str(exc)})

    def send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-File-Name, X-Transcriber-Token")
        self.send_header("Cache-Control", "no-store")

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_text: str, *args: Any) -> None:
        sys.stdout.write("%s - %s\n" % (self.address_string(), format_text % args))
        sys.stdout.flush()


class AudioTranscriberHTTPServer(ThreadingHTTPServer):
    config: ServerConfig
    jobs: dict[str, dict[str, Any]]
    jobs_lock: threading.Lock


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local Windows audio transcription service for the Android app.")
    parser.add_argument("--host", default=os.getenv("TRANSCRIBER_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("TRANSCRIBER_PORT", "8765")))
    parser.add_argument("--ffmpeg", default=os.getenv("FFMPEG_BIN", path_text(DEFAULT_FFMPEG) if DEFAULT_FFMPEG.exists() else "ffmpeg"))
    parser.add_argument("--whisper-cli", default=os.getenv("WHISPER_CLI", path_text(DEFAULT_WHISPER_CLI)))
    parser.add_argument("--whisper-model", default=os.getenv("WHISPER_MODEL", path_text(DEFAULT_WHISPER_MODEL)))
    parser.add_argument("--whisper-threads", type=int, default=max(2, min(8, (os.cpu_count() or 4) - 1)))
    parser.add_argument("--parakeet-python", default=os.getenv("PARAKEET_PYTHON", path_text(DEFAULT_PARAKEET_PYTHON)))
    parser.add_argument("--parakeet-model", default=os.getenv("PARAKEET_MODEL", "nvidia/parakeet-tdt-0.6b-v3"))
    parser.add_argument("--max-upload-mb", type=int, default=int(os.getenv("TRANSCRIBER_MAX_UPLOAD_MB", "2048")))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config = ServerConfig(
        host=args.host,
        port=args.port,
        ffmpeg=args.ffmpeg,
        whisper_cli=args.whisper_cli,
        whisper_model=args.whisper_model,
        whisper_threads=args.whisper_threads,
        parakeet_python=args.parakeet_python,
        parakeet_model=args.parakeet_model,
        max_upload_mb=args.max_upload_mb,
    )

    server = AudioTranscriberHTTPServer((config.host, config.port), Handler)
    server.config = config
    server.jobs = {}
    server.jobs_lock = threading.Lock()
    print("Audio Transcriber Windows service", flush=True)
    print(f"FFmpeg: {config.ffmpeg}", flush=True)
    print(f"Whisper: {config.whisper_cli}", flush=True)
    print(f"Parakeet Python: {config.parakeet_python}", flush=True)
    print("Available engines: " + ", ".join(
        engine for engine in ("whisper", "parakeet") if engine_available(config, engine)
    ), flush=True)
    print("Use one of these URLs in the Android app:", flush=True)
    for address in local_ipv4_addresses():
        print(f"  http://{address}:{config.port}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping service.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
