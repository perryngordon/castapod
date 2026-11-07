#!/usr/bin/env python3
"""Render a chapter-marked script.md into a single narrated episode WAV + chapters.json.

script.md format: `# Title` then one or more `## Chapter Name` sections, each followed
by the chapter's narration text (plain paragraphs).
"""

import argparse
import json
import re
from pathlib import Path

import numpy as np
import soundfile as sf
from mlx_audio.tts.utils import load

MODEL_ID = "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"
SPEAKER = "Aiden"
INSTRUCT = (
    "Energetic, natural podcast host voice. Normal conversational speaking pace, "
    "clear and lively, with brief natural pauses only between sentences."
)
SAMPLE_RATE = 24000
CHAPTER_GAP_SECONDS = 0.9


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


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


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

    print(f"Loading {MODEL_ID} ...")
    model = load(MODEL_ID)

    if args.split:
        manifest = []
        for i, (name, body) in enumerate(chapters, start=1):
            print(f"Rendering section {i}: {name} ({len(body)} chars)")
            results = list(
                model.generate_custom_voice(
                    text=body,
                    speaker=args.speaker,
                    language="English",
                    instruct=args.instruct,
                )
            )
            audio = np.array(results[0].audio, dtype=np.float32)
            filename = f"{i:02d}_{slugify(name)}.wav"
            sf.write(args.out_dir / filename, audio, SAMPLE_RATE)
            manifest.append({
                "index": i, "title": name, "filename": filename,
                "duration_seconds": round(len(audio) / SAMPLE_RATE, 2),
            })
            print(f"Wrote {filename} ({manifest[-1]['duration_seconds']}s)")
        (args.out_dir / "sections.json").write_text(json.dumps(manifest, indent=2))
        print(f"Wrote sections.json ({len(manifest)} section(s))")
        return

    gap = np.zeros(int(CHAPTER_GAP_SECONDS * SAMPLE_RATE), dtype=np.float32)
    full_audio = []
    chapter_marks = []
    cursor = 0.0

    for name, body in chapters:
        print(f"Rendering chapter: {name} ({len(body)} chars)")
        results = list(
            model.generate_custom_voice(
                text=body,
                speaker=args.speaker,
                language="English",
                instruct=args.instruct,
            )
        )
        audio = np.array(results[0].audio, dtype=np.float32)
        chapter_marks.append({"title": name, "start_seconds": round(cursor, 2)})
        full_audio.append(audio)
        cursor += len(audio) / SAMPLE_RATE
        full_audio.append(gap)
        cursor += CHAPTER_GAP_SECONDS

    joined = np.concatenate(full_audio)
    out_wav = args.out_dir / "episode.wav"
    sf.write(out_wav, joined, SAMPLE_RATE)

    out_json = args.out_dir / "chapters.json"
    out_json.write_text(json.dumps(chapter_marks, indent=2))

    print(f"Wrote {out_wav} ({len(joined)/SAMPLE_RATE:.1f}s total)")
    print(f"Wrote {out_json}")


if __name__ == "__main__":
    main()
