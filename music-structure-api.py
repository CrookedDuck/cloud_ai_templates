#!/usr/bin/env python3
"""Music structure API: All-In-One (all-in-one-infer) behind a small HTTP server.

POST /analyze   body = the audio file (WAV or FLAC recommended; MP3 decoders shift
                timing by 20-40 ms). Optional query: ?model=harmonix-all
                Answer: {"bpm", "beats", "downbeats", "beat_positions",
                         "segments": [{"start", "end", "label"}], "duration",
                         "model", "seconds"}
                Labels: start, end, intro, outro, break, bridge, inst, solo, verse, chorus.
GET  /health    {"status": "ok" | "loading" | "error", "device", "model", ...}

Listens on 127.0.0.1 only; the instance's auth proxy publishes it with a
Bearer token. One analysis runs at a time; others wait their turn.

Environment: STRUCTURE_PORT (default 18010), STRUCTURE_MODEL (harmonix-all),
STRUCTURE_DEVICE (cuda if available), STRUCTURE_MAX_MB (300).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PORT = int(os.environ.get("STRUCTURE_PORT", "18010"))
MODEL = os.environ.get("STRUCTURE_MODEL", "harmonix-all")
MAX_BYTES = int(float(os.environ.get("STRUCTURE_MAX_MB", "300")) * 1024 * 1024)
WORK = Path(os.environ.get("STRUCTURE_WORK", "/workspace/music-structure/tmp"))
MODELS = {"harmonix-all", *(f"harmonix-fold{n}" for n in range(8))}
SUFFIXES = {b"RIFF": ".wav", b"fLaC": ".flac", b"OggS": ".ogg", b"ID3": ".mp3"}

state = {"status": "loading", "device": None, "model": MODEL, "error": "", "analyses": 0}
lock = threading.Lock()


def log(message: str) -> None:
    print(f"[music-structure {time.strftime('%H:%M:%S')}] {message}", flush=True)


def device() -> str:
    wanted = os.environ.get("STRUCTURE_DEVICE", "").strip()
    if wanted:
        return wanted
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"


def numbers(values) -> list[float]:
    out = []
    for value in values if values is not None else []:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out.append(round(number, 4))
    return out


def as_json(result, model: str, seconds: float, duration: float | None) -> dict:
    segments = []
    for segment in getattr(result, "segments", None) or []:
        try:
            start, end = float(segment.start), float(segment.end)
        except (AttributeError, TypeError, ValueError):
            continue
        if math.isfinite(start) and math.isfinite(end) and end > start:
            segments.append({"start": round(start, 4), "end": round(end, 4), "label": str(segment.label)})
    bpm = getattr(result, "bpm", None)
    return {"bpm": float(bpm) if isinstance(bpm, (int, float)) and math.isfinite(bpm) else None,
            "beats": numbers(getattr(result, "beats", None)),
            "downbeats": numbers(getattr(result, "downbeats", None)),
            "beat_positions": [int(p) for p in getattr(result, "beat_positions", None) or []],
            "segments": segments, "duration": duration, "model": model, "seconds": round(seconds, 2)}


def analyze_file(path: Path, model: str) -> dict:
    from allin1_infer import analyze
    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=WORK, prefix="run-") as scratch:
        result = analyze(str(path), model=model, device=state["device"],
                         demix_dir=str(Path(scratch) / "demix"), spec_dir=str(Path(scratch) / "spec"),
                         keep_byproducts=False, multiprocess=False)
    if isinstance(result, list):
        result = result[0]
    duration = None
    if path.suffix == ".wav":
        try:
            with wave.open(str(path)) as w:
                duration = round(w.getnframes() / float(w.getframerate()), 3)
        except (wave.Error, OSError, ZeroDivisionError):
            pass
    return as_json(result, model, time.monotonic() - started, duration)


def warm_up() -> None:
    """Load the model once (downloads its weights on first start) with 20 s of test tone."""
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        state["device"] = device()
        log(f"Device: {state['device']}. Loading {MODEL} (first start downloads the weights)")
        rate = 44100
        path = WORK / "warmup.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(rate)
            frames = bytearray()
            for i in range(rate * 20):
                # A click every half second over a quiet tone: something to track.
                value = int(3000 * math.sin(2 * math.pi * 220 * i / rate))
                if i % (rate // 2) < 400:
                    value += 12000
                sample = max(-32768, min(32767, value)).to_bytes(2, "little", signed=True)
                frames += sample + sample
            w.writeframes(bytes(frames))
        with lock:
            analyze_file(path, MODEL)
        path.unlink(missing_ok=True)
        state["status"] = "ok"
        log("Ready")
    except Exception as exc:  # reported by /health
        state["status"], state["error"] = "error", f"{type(exc).__name__}: {exc}"
        log("Warm-up failed: " + state["error"])
        traceback.print_exc()


class Handler(BaseHTTPRequestHandler):
    server_version = "music-structure/1"

    def send(self, code: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if urlsplit(self.path).path in ("/", "/health"):
            return self.send(200, {**state, "models": sorted(MODELS)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path != "/analyze":
            return self.send(404, {"error": "not found"})
        if state["status"] != "ok":
            return self.send(503, {"error": "model " + state["status"], "detail": state["error"]})
        model = parse_qs(url.query).get("model", [MODEL])[0]
        if model not in MODELS:
            return self.send(400, {"error": "unknown model", "models": sorted(MODELS)})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return self.send(400, {"error": "send the audio file as the request body"})
        if length > MAX_BYTES:
            return self.send(413, {"error": f"audio larger than {MAX_BYTES // 1048576} MB"})
        body = self.rfile.read(length)
        suffix = next((s for magic, s in SUFFIXES.items() if body.startswith(magic)), "")
        if not suffix and body[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
            suffix = ".mp3"
        if not suffix:
            return self.send(415, {"error": "unsupported audio: send WAV, FLAC, OGG or MP3"})
        with tempfile.TemporaryDirectory(dir=WORK, prefix="upload-") as folder:
            path = Path(folder) / ("audio" + suffix)
            path.write_bytes(body)
            try:
                with lock:
                    answer = analyze_file(path, model)
                    state["analyses"] += 1
            except Exception as exc:
                traceback.print_exc()
                return self.send(500, {"error": f"{type(exc).__name__}: {exc}"[:600]})
        log(f"Analyzed {length / 1048576:.1f} MB in {answer['seconds']} s: {len(answer['segments'])} segments")
        self.send(200, answer)

    def log_message(self, fmt, *args):
        pass


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=warm_up, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    log(f"Listening on 127.0.0.1:{PORT}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
