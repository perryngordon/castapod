---
name: howto
description: Produce a one-off non-food how-to podcast episode ("How-To Chapter Zero") for a specific topic, right now.
user-invocable: true
disable-model-invocation: true
command-dispatch: tool
command-tool: castapod_dispatch
command-arg-mode: raw
---

# How-To

Deterministic dispatch to `POST http://localhost:8765/howto/produce` via the `castapod_dispatch` tool. Usage: `/howto <topic>`. Takes 10-20 minutes; posts to this room itself when done or if it needs review.
