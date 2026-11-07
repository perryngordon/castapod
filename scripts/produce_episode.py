#!/usr/bin/env python3
"""Render a chapter-marked script.md into narrated audio.

script.md format: `# Title` then one or more `## Chapter Name` sections, each followed
by the chapter's narration text (plain paragraphs).

Default: one episode.wav + chapters.json. With --split: one NN_slug.wav per section plus
sections.json (recipe / how-to shows, where each section is its own episode).

Linux/CPU version: Qwen3-TTS via the `qwen_tts` PyTorch package (the Mac used mlx-audio,
which is Apple-only). Same model family, speaker and instruct, so the voice matches.
The model stops after max_new_tokens (2048 codec frames at 12 Hz, about 2.8 minutes), so
text is split into sentence groups of at most CHUNK_CHARS characters, rendered as one
batch, and joined with a short pause. Without the split, long sections get cut off
silently.
"""

import argparse
import json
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
CHUNK_CHARS = 400  # about 25 s of speech; short pieces batch well (and stay far under the cap)


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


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


def load_model():
    import torch
    from qwen_tts import Qwen3TTSModel

    torch.set_num_threads(config.TTS_THREADS)
    t0 = time.time()
    print(f"Loading {MODEL_ID} (cpu, {config.TTS_THREADS} threads) ...", flush=True)
    model = Qwen3TTSModel.from_pretrained(MODEL_ID, device_map="cpu", dtype=torch.float32)
    print(f"Model loaded in {time.time() - t0:.0f}s", flush=True)
    return model


def render_text(model, text: str, speaker: str = SPEAKER, instruct: str = INSTRUCT,
                batch: int = None):
    """Render arbitrary-length text; returns (float32 audio, sample_rate)."""
    batch = batch or config.TTS_BATCH
    chunks = chunk_text(text)
    pieces, sr = [], None
    for start in range(0, len(chunks), batch):
        group = chunks[start:start + batch]
        t1 = time.time()
        wavs, sr = model.generate_custom_voice(
            text=group, speaker=[speaker] * len(group),
            language=["English"] * len(group), instruct=[instruct] * len(group),
        )
        dur = sum(len(w) for w in wavs) / sr
        print(f"  pieces {start + 1}-{start + len(group)}/{len(chunks)}: "
              f"{dur:.1f}s audio in {time.time() - t1:.0f}s", flush=True)
        pieces += [np.asarray(w, dtype=np.float32) for w in wavs]
    gap = np.zeros(int(CHUNK_GAP_SECONDS * sr), dtype=np.float32)
    out = []
    for i, p in enumerate(pieces):
        out.append(p)
        if i < len(pieces) - 1:
            out.append(gap)
    return np.concatenate(out), sr


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--speaker", default=SPEAKER)
    parser.add_argument("--instruct", default=INSTRUCT)
    parser.add_argument("--split", action="store_true",
                        help="Write each chapter as its own standalone WAV (NN_slug.wav) "
                             "instead of concatenating into one episode.wav — for shows "
                             "where each section should be an independently playable episode.")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    chapters = parse_chapters(args.script)
    if not chapters:
        raise SystemExit(f"No '## Chapter' sections found in {args.script}")

    t0 = time.time()
    model = load_model()

    if args.split:
        manifest = []
        for i, (name, body) in enumerate(chapters, start=1):
            print(f"Rendering section {i}: {name} ({len(body)} chars)", flush=True)
            audio, sr = render_text(model, body, args.speaker, args.instruct)
            filename = f"{i:02d}_{slugify(name)}.wav"
            sf.write(args.out_dir / filename, audio, sr)
            manifest.append({
                "index": i, "title": name, "filename": filename,
                "duration_seconds": round(len(audio) / sr, 2),
            })
            print(f"Wrote {filename} ({manifest[-1]['duration_seconds']}s)", flush=True)
        (args.out_dir / "sections.json").write_text(json.dumps(manifest, indent=2))
        print(f"Wrote sections.json ({len(manifest)} section(s)) in {(time.time() - t0) / 60:.0f} min")
        return

    full_audio, chapter_marks, cursor, sr = [], [], 0.0, None
    for name, body in chapters:
        print(f"Rendering chapter: {name} ({len(body)} chars)", flush=True)
        audio, sr = render_text(model, body, args.speaker, args.instruct)
        chapter_marks.append({"title": name, "start_seconds": round(cursor, 2)})
        full_audio.append(audio)
        cursor += len(audio) / sr
        full_audio.append(np.zeros(int(CHAPTER_GAP_SECONDS * sr), dtype=np.float32))
        cursor += CHAPTER_GAP_SECONDS

    joined = np.concatenate(full_audio)
    out_wav = args.out_dir / "episode.wav"
    sf.write(out_wav, joined, sr)
    out_json = args.out_dir / "chapters.json"
    out_json.write_text(json.dumps(chapter_marks, indent=2))
    print(f"Wrote {out_wav} ({len(joined) / sr:.1f}s total) in {(time.time() - t0) / 60:.0f} min")
    print(f"Wrote {out_json}")


if __name__ == "__main__":
    main()
