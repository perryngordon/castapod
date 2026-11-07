---
name: recipe
description: Produce a one-off recipe podcast episode ("Kitchen Chapter Zero") for a specific dish, right now.
user-invocable: true
disable-model-invocation: true
command-dispatch: tool
command-tool: castapod_dispatch
command-arg-mode: raw
---

# Recipe

Deterministic dispatch to `POST http://localhost:8765/recipes/produce` via the `castapod_dispatch` tool. Usage: `/recipe <dish name>`. Takes 10-20 minutes; posts to this room itself when done or if it needs review.
