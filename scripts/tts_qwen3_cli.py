#!/usr/bin/env python3
"""Render one piece of text to a WAV (used to re-render a single recipe/how-to section
after it fails QA). Same model, voice and chunking as produce_episode.py."""

import argparse
import sys
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from produce_episode import INSTRUCT, SPEAKER, load_model, render_text  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--speaker", default=SPEAKER)
    parser.add_argument("--instruct", default=INSTRUCT)
    args = parser.parse_args()

    model = load_model()
    audio, sr = render_text(model, args.text, args.speaker, args.instruct)
    sf.write(args.output, audio, sr)


if __name__ == "__main__":
    main()
