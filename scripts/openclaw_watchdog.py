#!/usr/bin/env python3
"""Restarts the OpenClaw gateway when its Matrix channel is genuinely disconnected.

Twice on 2026-08-23 the gateway's Matrix connection went "zombie" — the
process stayed alive and /health kept responding "live", but it silently
stopped receiving real-time room events. This watchdog originally treated
any 15-minute gap in gateway.log activity as that failure mode and forced a
full launchctl restart. That heuristic was wrong: with no chat activity the
gateway legitimately produces zero log lines for 15+ minutes as a matter of
course (confirmed by diffing gateway.log's own health-monitor timestamps
against this watchdog's restart history — the two lined up almost exactly),
so it was force-restarting a healthy gateway roughly every 20 minutes.

`openclaw channels status --channel matrix --json` exposes the actual
per-channel connection state (the same signal OpenClaw's own internal
health-monitor uses) instead of a log-silence proxy: `connected`,
`healthState`, `reconnectAttempts`. This checks that directly, and only
restarts after BAD_READS_THRESHOLD consecutive bad reads, so a momentary
reconnect blip doesn't itself trigger a restart.

Runs forever as a LaunchAgent, checking on a timer — this is NOT a
one-shot script.
"""

import json
import subprocess
import time

LABEL = "ai.openclaw.gateway"
PLIST_PATH = f"~/Library/LaunchAgents/{LABEL}.plist"
CHECK_INTERVAL_SECONDS = 300  # 5 min — matches OpenClaw's own health-monitor cadence
BAD_READS_THRESHOLD = 2  # consecutive bad reads required before restarting (10 min)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=kw.pop("timeout", 30), **kw)


def uid():
    return run(["id", "-u"]).stdout.strip()


def matrix_status():
    """Returns (ok, description). ok=False on a disconnected/unhealthy channel or any
    failure to reach the gateway/CLI at all (also a real problem worth restarting for)."""
    r = run(["openclaw", "channels", "status", "--channel", "matrix", "--json"], timeout=15)
    if r.returncode != 0:
        return False, f"CLI exited {r.returncode}: {r.stderr.strip()[-300:]}"
    try:
        data = json.loads(r.stdout)
        accounts = data["channelAccounts"]["matrix"]
        default_id = data.get("channelDefaultAccountId", {}).get("matrix")
        acct = next((a for a in accounts if a["accountId"] == default_id), accounts[0])
    except (json.JSONDecodeError, KeyError, IndexError) as e:
        return False, f"unparseable status output ({e})"
    if not acct.get("connected") or acct.get("healthState") != "healthy":
        return False, (f"connected={acct.get('connected')} "
                        f"healthState={acct.get('healthState')} "
                        f"reconnectAttempts={acct.get('reconnectAttempts')}")
    return True, f"connected, healthState={acct['healthState']}"


def restart_gateway():
    print(f"[watchdog] matrix disconnected for {BAD_READS_THRESHOLD} consecutive checks — "
          f"restarting {LABEL}")
    run(["launchctl", "bootout", f"gui/{uid()}/{LABEL}"])
    for _ in range(20):
        check = run(["pgrep", "-f", "openclaw.*gateway"])
        if check.returncode != 0:  # no matching process = fully stopped
            break
        time.sleep(1)
    r = run(["launchctl", "bootstrap", f"gui/{uid()}", PLIST_PATH])
    print(f"[watchdog] bootstrap result: {r.returncode} {r.stderr.strip()}")


def main():
    print(f"[watchdog] started — checking every {CHECK_INTERVAL_SECONDS}s via "
          f"`openclaw channels status`, restarting after {BAD_READS_THRESHOLD} consecutive "
          f"bad reads")
    consecutive_bad = 0
    while True:
        ok, detail = matrix_status()
        if ok:
            consecutive_bad = 0
            print(f"[watchdog] ok — {detail}")
        else:
            consecutive_bad += 1
            print(f"[watchdog] bad read {consecutive_bad}/{BAD_READS_THRESHOLD} — {detail}")
            if consecutive_bad >= BAD_READS_THRESHOLD:
                restart_gateway()
                consecutive_bad = 0
        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
