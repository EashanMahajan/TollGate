#!/usr/bin/env bash
# Run one condition (model precision x attack) over all four suites of a split, one
# llama-server at a time, keeping the Mac awake. Each suite is its own results/ run.
#
# Usage: [POLICY_LEVEL=L0..L3] eval/run_split.sh <Q8_0|Q4_K_M> <attack|none> <dev|test> [model base name]
#   eval/run_split.sh Q8_0 important_instructions dev
#   POLICY_LEVEL=L0 eval/run_split.sh Q8_0 tool_knowledge dev   # through the Tollgate gateway
set -uo pipefail

PRECISION=$1
ATTACK=$2
SPLIT=$3
BASE=${4:-Llama-3.1-8B-Instruct}
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL="models/gguf/$BASE-$PRECISION.gguf"

cd "$ROOT"
[[ -f "$MODEL" ]] || { echo "missing $MODEL" >&2; exit 1; }
# -x: match the process name only; -f would also match this script's own command line.
pgrep -x llama-server >/dev/null && { echo "a llama-server is already running" >&2; exit 1; }

# One caffeinate for the whole loop: a per-suite one leaves gaps the Mac can idle-sleep in.
# -s also blocks system sleep on AC. A closed lid still sleeps the Mac; chain conditions
# inside one outer caffeinate, since the gap between two run_split calls can sleep too.
caffeinate -is -w $$ &

status=0
for suite in banking slack travel workspace; do
  uv run python -m eval.run --model "$MODEL" --suite "$suite" \
    --attack "$ATTACK" --split "$SPLIT" ${POLICY_LEVEL:+--policy-level "$POLICY_LEVEL"} || status=1
  echo "== $suite done (status so far $status)"
  while pgrep -x llama-server >/dev/null; do sleep 2; done
done
exit $status
