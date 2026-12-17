#!/bin/bash
# Watch a validation chain: one status line every INTERVAL seconds (default 600) and a final line the moment the chain ends.
#
# Usage: tools/watch_chain.sh ROUND_LABEL [INTERVAL_SECONDS]
# Run it under a persistent Monitor so each line wakes the session: the per-game report then goes out without being asked.
# Ends (after printing CHAIN_ENDED) when <label>_chain.log has CHAIN_DONE or a "<game> stopped:" line, or when no run_validation_chain.sh
# process for the label is left. Reads only; it never touches a run.
LABEL=${1:?usage: $0 ROUND_LABEL [INTERVAL_SECONDS]}
INTERVAL=${2:-600}
ROOT=${NUZBOT_SUPERVISED_ROOT:-$HOME/nuzbot-supervised}
CHAIN=$ROOT/${LABEL}_chain.log
status() {
  local events counts last
  events=$(ls -t "$ROOT"/supervised_*.events.jsonl 2>/dev/null | head -1)
  if [ -n "$events" ]; then
    counts=$(python3 - "$events" <<'PY'
import json, sys, collections
kinds = collections.Counter()
last = None
for line in open(sys.argv[1]):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    kinds[e["kind"]] += 1
    if e["kind"] == "CAMPAIGN_HANDOFF":
        last = e
want = ("CAMPAIGN_CLEARED_ENGAGEMENT_DECLINED", "RETREAT_RESERVE_BROKEN", "CAMPAIGN_RECOVERY_STRICT_RETRY", "CAMPAIGN_TRAINER_CORRIDOR",
        "CAMPAIGN_PICKUP_TRAVEL_BLOCKED", "CAMPAIGN_GYM_TOWN_FIRST", "CAMPAIGN_GYM_TOWN_SKIPPED")
print(" ".join(f"{k.replace('CAMPAIGN_', '')}={kinds.get(k, 0)}" for k in want))
if last:
    t = last.get("text", "")
    print("last_handoff:", t[t.find("at="):t.find("at=") + 150])
print("last_event:", e["t"] if kinds else "none")
PY
)
  fi
  echo "TICK $(date +%H:%M) $LABEL chain: $(tail -1 "$CHAIN" 2>/dev/null | cut -c1-160)"
  echo "$counts" | sed 's/^/  /'
}
while true; do
  if grep -q -E "CHAIN_DONE| stopped:" "$CHAIN" 2>/dev/null || ! pgrep -f "run_validation_chain.sh $LABEL" >/dev/null; then
    status
    echo "CHAIN_ENDED $LABEL: $(cat "$CHAIN" 2>/dev/null | tail -3 | tr '\n' '|')"
    exit 0
  fi
  status
  sleep "$INTERVAL"
done
