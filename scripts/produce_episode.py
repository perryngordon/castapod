#!/usr/bin/env python3
"""Render a chapter-marked script.md into a single narrated episode WAV + chapters.json.

script.md format: `# Title` then one or more `## Chapter Name` sections, each followed
by the chapter's narration text (plain paragraphs).

Linux/CPU version: Qwen3-TTS via the `qwen_tts` PyTorch package (the Mac used mlx-audio,
which is Apple-only). Same model family, speaker and instruct, so the voice matches.
The model stops after max_new_tokens (2048 codec frames at 12 Hz, about 2.8 minutes), so
each chapter is split into sentence groups of at most CHUNK_CHARS characters and the
pieces are joined with a short pause. Without this, long chapters get cut off silently.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
SPEAKER = "Aiden"
INSTRUCT = (
    "Energetic, natural podcast host voice. Normal conversational speaking pace, "
    "clear and lively, with brief natural pauses only between sentences."
)
CHAPTER_GAP_SECONDS = 0.9
CHUNK_GAP_SECONDS = 0.3
CHUNK_CHARS = 900  # about 60 s of speech; well under the 2.8 min cap


def parse_chapters(script_path: Path):
    text = script_path.read_text(encoding="utf-8")
    parts = re.split(r"^##\s+(.+)$", text, flags=re.MULTILINE)
    # parts[0] is preamble (title etc.), then alternating [name, body, name, body, ...]
    chapters = []
    for i in range(1, len(parts), 2):
        name = parts[i].strip()
        body = " ".join(parts[i + 1].split())
        if body:
            chapters.append((name, body))
    return chapters


def chunk_text(body: str, limit: int = CHUNK_CHARS):
    """Split on sentence ends, packing sentences into chunks of at most `limit` chars."""
    sentences = re.split(r"(?<=[.!?])\s+", body)
    chunks, cur = [], ""
    for s in sentences:
        if not s:
            continue
        if cur and len(cur) + 1 + len(s) > limit:
            chunks.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        chunks.append(cur)
    # A single sentence longer than the limit stays whole; it's still far below the cap.
    return chunks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--speaker", default=SPEAKER)
    parser.add_argument("--instruct", default=INSTRUCT)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    chapters = parse_chapters(args.script)
    if not chapters:
        raise SystemExit(f"No '## Chapter' sections found in {args.script}")

    import torch
    from qwen_tts import Qwen3TTSModel

    torch.set_num_threads(config.TTS_THREADS)
    t0 = time.time()
    print(f"Loading {MODEL_ID} (cpu, {config.TTS_THREADS} threads) ...", flush=True)
    model = Qwen3TTSModel.from_pretrained(MODEL_ID, device_map="cpu", dtype=torch.float32)
    print(f"Model loaded in {time.time() - t0:.0f}s", flush=True)

    sample_rate = None
    full_audio = []
    chapter_marks = []
    cursor = 0.0

    for name, body in chapters:
        chunks = chunk_text(body)
        print(f"Rendering chapter: {name} ({len(body)} chars, {len(chunks)} piece(s))", flush=True)
        chapter_marks.append({"title": name, "start_seconds": round(cursor, 2)})
        for j, piece in enumerate(chunks):
            t1 = time.time()
            wavs, sr = model.generate_custom_voice(
                text=piece, speaker=args.speaker, language="English", instruct=args.instruct,
            )
            sample_rate = sample_rate or sr
            audio = np.asarray(wavs[0], dtype=np.float32)
            dur = len(audio) / sr
            print(f"  piece {j + 1}/{len(chunks)}: {dur:.1f}s audio in {time.time() - t1:.0f}s", flush=True)
            full_audio.append(audio)
            cursor += dur
            if j < len(chunks) - 1:
                full_audio.append(np.zeros(int(CHUNK_GAP_SECONDS * sr), dtype=np.float32))
                cursor += CHUNK_GAP_SECONDS
        full_audio.append(np.zeros(int(CHAPTER_GAP_SECONDS * sample_rate), dtype=np.float32))
        cursor += CHAPTER_GAP_SECONDS

    joined = np.concatenate(full_audio)
    out_wav = args.out_dir / "episode.wav"
    sf.write(out_wav, joined, sample_rate)

    out_json = args.out_dir / "chapters.json"
    out_json.write_text(json.dumps(chapter_marks, indent=2))

    print(f"Wrote {out_wav} ({len(joined) / sample_rate:.1f}s total) in {(time.time() - t0) / 60:.0f} min")
    print(f"Wrote {out_json}")


if __name__ == "__main__":
    main()
