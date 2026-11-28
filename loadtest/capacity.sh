#!/usr/bin/env bash
# Stepped capacity search (DESIGN.md §8 step 6): for each concurrency, start a FRESH L3 gateway
# (so one step's heap can't skew the next) with eviction effectively off, warm up 10 s,
# measure 30 s, stop it. Capacity = the highest step with check p99 < 50 ms and 0 failures.
#
# Usage: loadtest/capacity.sh [steps...]   (default 50 100 150 200 300 400)
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
JAR="$ROOT/gateway/target/gateway-0.0.1-SNAPSHOT.jar"
PORT=18081
OUT="$ROOT/results/loadtest_capacity_L3.json"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [[ $# -gt 0 ]]; then STEPS=("$@"); else STEPS=(50 100 150 200 300 400); fi

[[ -f "$JAR" ]] || { echo "missing $JAR (run ./mvnw package)" >&2; exit 1; }
lsof -i :$PORT -sTCP:LISTEN >/dev/null && { echo "port $PORT is busy" >&2; exit 1; }

for vus in "${STEPS[@]}"; do
  # The audit log is real gateway work, so it is written (to a temp file), not disabled.
  TOLLGATE_POLICY_LEVEL=L3 java -jar "$JAR" --server.port=$PORT --tollgate.max-sessions=100000 \
    > "$TMP/gateway_$vus.log" 2>&1 &
  gw=$!
  for _ in $(seq 1 60); do curl -s "localhost:$PORT/actuator/health" | grep -q UP && break; sleep 1; done
  (cd "$ROOT/loadtest" && k6 run -q -e STEP_VUS="$vus" -e GATEWAY="http://localhost:$PORT" \
    -e OUT="$TMP/step_$vus.json" gateway.js | grep -E "^target|^threshold")
  kill "$gw"
  for _ in $(seq 1 10); do kill -0 "$gw" 2>/dev/null || break; sleep 1; done
  kill -9 "$gw" 2>/dev/null
  wait "$gw" 2>/dev/null
  echo "== $vus sessions done"
done

python3 - "$TMP" "$OUT" "${STEPS[@]}" <<'EOF'
import json, sys
tmp, out, steps = sys.argv[1], sys.argv[2], [int(s) for s in sys.argv[3:]]
rows = []
for vus in steps:
    m = json.load(open(f"{tmp}/step_{vus}.json"))["metrics"]
    c, f = m["check_ms_target"]["values"], m["failed_target"]["values"]
    rows.append({"sessions": vus, "check_ms_p50": c["p(50)"], "check_ms_p99": c["p(99)"],
                 "check_ms_max": c["max"], "failed_rate": f["rate"],
                 "pass": c["p(99)"] < 50 and f["rate"] == 0})
ok = [r["sessions"] for r in rows if r["pass"]]
report = {"criterion": "check p99 < 50 ms and 0 failures", "policy_level": "L3",
          "steps": rows, "capacity_sessions": max(ok) if ok else None,
          "note": "k6 and the gateway share one laptop CPU; relative, not production capacity"}
json.dump(report, open(out, "w"), indent=1)
for r in rows:
    print(f"{r['sessions']:>4} sessions  p50 {r['check_ms_p50']:7.1f} ms  p99 {r['check_ms_p99']:8.1f} ms  "
          f"failed {100 * r['failed_rate']:5.2f}%  {'PASS' if r['pass'] else 'FAIL'}")
print("capacity (highest passing step):", report["capacity_sessions"])
EOF
