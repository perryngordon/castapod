---
name: morse-quiz
description: Send a Morse code quiz item (audio only, no answer revealed) via the Morse trainer.
user-invocable: true
disable-model-invocation: true
command-dispatch: tool
command-tool: castapod_dispatch
command-arg-mode: raw
---

# Morse Quiz

Deterministic dispatch to `POST http://localhost:8766/morse/quiz` via the `castapod_dispatch` tool. Usage: `/morse-quiz [letter|abbreviation|word|sentence]` (category optional, omit to auto-pick). The Morse server sends the audio itself; don't reveal what it is.
