---
name: episode-now
description: Kick off producing the next curriculum podcast episode immediately, instead of waiting for the 6h cron.
user-invocable: true
disable-model-invocation: true
command-dispatch: tool
command-tool: castapod_dispatch
command-arg-mode: raw
---

# Episode Now

Deterministic dispatch to `GET http://localhost:5678/webhook/produce-next-episode` via the `castapod_dispatch` tool. No arguments. Takes 10-20 minutes; the production pipeline posts to this room itself when done or if it needs review.
