---
name: morse-train
description: Send Morse code training items (listen-and-learn, no grading) via the Morse trainer.
user-invocable: true
disable-model-invocation: true
command-dispatch: tool
command-tool: castapod_dispatch
command-arg-mode: raw
---

# Morse Train

Deterministic dispatch to `POST http://localhost:8766/morse/train` via the `castapod_dispatch` tool. Usage: `/morse-train [category] [count]` (both optional, count defaults to 5, max 20). The Morse server sends the audio itself.
