#!/usr/bin/env python3
"""Transcribe a WAV to text with Whisper (Hugging Face transformers, CPU) for the QA step.

Replaces whisper.cpp from the Mac build: same Whisper "small.en" model, run through the
transformers library that the TTS environment already has.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", required=True, type=Path, help="16 kHz mono WAV")
    parser.add_argument("--out", required=True, type=Path, help="transcript .txt")
    args = parser.parse_args()

    import soundfile as sf
    import torch
    from transformers import pipeline

    torch.set_num_threads(config.TTS_THREADS)
    t0 = time.time()
    asr = pipeline("automatic-speech-recognition", model=config.WHISPER_MODEL, device="cpu")
    audio, sr = sf.read(str(args.audio), dtype="float32")
    result = asr({"raw": audio, "sampling_rate": sr}, chunk_length_s=30, batch_size=8)
    args.out.write_text(result["text"].strip() + "\n", encoding="utf-8")
    print(f"transcribed {len(audio) / sr:.0f}s of audio in {time.time() - t0:.0f}s -> {args.out}")


if __name__ == "__main__":
    main()
