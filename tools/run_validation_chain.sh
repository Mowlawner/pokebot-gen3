#!/bin/bash
# Five-game first-badge validation, one game at a time (never two emulators at once).
#
# Usage: tools/run_validation_chain.sh ROUND_LABEL FREEZE_COMMIT [START_GAME]
#   START_GAME (firered|leafgreen|emerald|ruby|sapphire) skips the games before it, e.g. to rerun from the first failure.
#   ONLY_START_GAME=1 stops after START_GAME (a one-game diagnostic run).
#   e.g. nohup tools/run_validation_chain.sh r8 bbe3641c &
#
# FireRed, LeafGreen stop after defeat_brock; Emerald, Ruby, Sapphire after defeat_roxanne (150 minutes each). BADGE=2 runs the second badge instead: defeat_misty
# (FireRed, LeafGreen) and defeat_brawly (Emerald, Ruby, Sapphire), 240 minutes each; MINUTES overrides the limit. The chain stops at the first game
# that does not complete. Output goes to ${NUZBOT_SUPERVISED_ROOT:-$HOME/nuzbot-supervised}: per-game <label>_<game>.out, one summary line per
# game in <label>_chain.log (CHAIN_DONE at the end), and the supervised run events/stdout/profile logs. Refuses to run unless HEAD descends from FREEZE_COMMIT with modules/ unchanged.
set -u
if [ $# -lt 2 ] || [ $# -gt 3 ]; then
  echo "usage: $0 ROUND_LABEL FREEZE_COMMIT [firered|leafgreen|emerald|ruby|sapphire]" >&2
  exit 2
fi
LABEL=$1
FREEZE=$2
START=${3:-firered}
case $START in firered|leafgreen|emerald|ruby|sapphire) ;; *) echo "unknown start game $START" >&2; exit 2 ;; esac
STARTED=0
REPO=$(cd "$(dirname "$0")/.." && pwd)
export NUZBOT_SUPERVISED_ROOT=${NUZBOT_SUPERVISED_ROOT:-$HOME/nuzbot-supervised}
OUT=$NUZBOT_SUPERVISED_ROOT
PYTHON=${PYTHON:-python}
if [ "${BADGE:-1}" = 2 ]; then STOP_KANTO=defeat_misty; STOP_HOENN=defeat_brawly; MINUTES=${MINUTES:-240}; else STOP_KANTO=defeat_brock; STOP_HOENN=defeat_roxanne; MINUTES=${MINUTES:-150}; fi
mkdir -p "$OUT"
cd "$REPO" || exit 2
HEAD_SHA=$(git rev-parse HEAD)
if ! git merge-base --is-ancestor "$FREEZE" HEAD || ! git diff --quiet "$FREEZE" HEAD -- modules; then
  echo "HEAD $HEAD_SHA differs from freeze commit $FREEZE under modules/ (or is not a descendant); refusing to validate a different bot" >&2
  exit 2
fi
LOG="$OUT/${LABEL}_chain.log"
echo "round $LABEL freeze $HEAD_SHA started $(date)" >> "$LOG"
rm -f "$OUT/stall_watch.fired"
"$PYTHON" tools/stall_watch.py "$OUT" >/dev/null 2>&1 &
WATCH=$!
trap 'kill $WATCH 2>/dev/null' EXIT
run() { # name profile stop-objective
  if [ "$STARTED" = 0 ] && [ "$1" != "$START" ]; then return 0; fi
  STARTED=1
  "$PYTHON" tools/supervised_run.py --profile "$2" --speed 0 --minutes "$MINUTES" --stop-after "$3" --frame-time-log > "$OUT/${LABEL}_$1.out" 2>&1
  echo "$1 $(grep '^stopped' "$OUT/${LABEL}_$1.out")" >> "$LOG"
  grep -q "^stopped: objective $3 completed" "$OUT/${LABEL}_$1.out" || return 1
  if [ "${ONLY_START_GAME:-0}" = 1 ]; then echo CHAIN_DONE >> "$LOG"; exit 0; fi
}
run firered diag_firered_random "$STOP_KANTO" || exit 1
run leafgreen diag_leafgreen_boot "$STOP_KANTO" || exit 1
run emerald diag_emerald_boot "$STOP_HOENN" || exit 1
run ruby diag_ruby_boot "$STOP_HOENN" || exit 1
run sapphire diag_sapphire_boot "$STOP_HOENN" || exit 1
echo CHAIN_DONE >> "$LOG"
