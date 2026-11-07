---
name: morse-answer
description: Submit a guess for the outstanding Morse quiz item.
user-invocable: true
disable-model-invocation: true
command-dispatch: tool
command-tool: castapod_dispatch
command-arg-mode: raw
---

# Morse Answer

Deterministic dispatch to `POST http://localhost:8766/morse/quiz/grade` via the `castapod_dispatch` tool. Usage: `/morse-answer <your guess>`. Grades the oldest outstanding quiz item.
