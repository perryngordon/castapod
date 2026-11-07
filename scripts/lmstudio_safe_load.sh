#!/bin/bash
# Forces llama-3.2-3b-instruct to load with bounded context length and
# parallel=1. LM Studio's own JIT-load defaults for this model (parallel=4,
# 60-75k context) reserve enough wired GPU memory on this 24GB Mac mini to
# contribute to kernel panics (watchdog timeout, wired-memory exhaustion) --
# this happened repeatedly (2026-09-12/13). Any unload of the model
# (crash+reboot, LM Studio restart, manual unload) reverts to those bad
# defaults on the next request, so this must re-run at every boot.
#
# gemma-4-12b-qat is deliberately NOT loaded here. It used to be kept
# resident alongside llama, but the two loaded simultaneously -- even with
# bounded context/parallel on both -- still repeatedly hit the wired-memory
# crash ceiling (6 kernel panics across 2026-09-12/13 despite several rounds
# of config tuning). gemma is only ever used by production_server.py's
# lm_studio_complete(), which now loads it fresh before each call and
# unloads it right after (see that file) -- so it and llama are never both
# resident at once. Do not add gemma back here without addressing that.
set -euo pipefail

LMS=/Users/perryngordon/.lmstudio/bin/lms
LOG=/Users/perryngordon/Library/Logs/lmstudio-safe-load.log
GATEWAY_LABEL=ai.openclaw.gateway
GATEWAY_PLIST=/Users/perryngordon/Library/LaunchAgents/ai.openclaw.gateway.plist
UID_GUI="gui/$(id -u)"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG"; }

log "starting, waiting for LM Studio API..."

for i in $(seq 1 60); do
  if "$LMS" ps >/dev/null 2>&1; then
    log "LM Studio API is up after ${i}0s"
    break
  fi
  if [ "$i" -eq 60 ]; then
    log "LM Studio API never came up after 10 minutes, giving up"
    exit 1
  fi
  sleep 10
done

# The gateway (chat + heartbeat) immediately re-triggers a JIT auto-load
# (LM Studio's own bad defaults: parallel=4) the instant a model it wants
# becomes unavailable, racing our own reload below. Stop it for the swap.
log "stopping ${GATEWAY_LABEL} to avoid a reload race"
launchctl bootout "${UID_GUI}/${GATEWAY_LABEL}" >> "$LOG" 2>&1 || true
sleep 2

log "unloading any existing models"
"$LMS" unload --all >> "$LOG" 2>&1 || true

log "loading llama-3.2-3b-instruct (context=58000, parallel=1)"
"$LMS" load llama-3.2-3b-instruct -c 58000 --parallel 1 -y >> "$LOG" 2>&1

log "restarting ${GATEWAY_LABEL}"
launchctl bootstrap "$UID_GUI" "$GATEWAY_PLIST" >> "$LOG" 2>&1 || true

log "done"
"$LMS" ps >> "$LOG" 2>&1
