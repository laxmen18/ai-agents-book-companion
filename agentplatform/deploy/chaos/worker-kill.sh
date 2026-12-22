#!/usr/bin/env bash
# chaos/worker-kill.sh: kill a fraction of kernel workers, then verify invariants.
set -euo pipefail
FRACTION=${1:-0.3}
NS=platform
run_id_file=$(mktemp)

./chaos/start-synthetic-load.sh --rate 10 --duration 600 --record "$run_id_file" &
LOAD=$!
sleep 120                                        # let runs reach mid-flight

mapfile -t pods < <(kubectl -n "$NS" get pods -l plane=kernel -o name | shuf)
n=$(python3 -c "import math,sys; print(math.ceil(${#pods[@]} * $FRACTION))")
echo "killing $n of ${#pods[@]} kernel workers"
for p in "${pods[@]:0:$n}"; do
  kubectl -n "$NS" delete "$p" --grace-period=0 --force --wait=false
done

wait "$LOAD"
./chaos/wait-for-terminal.sh "$run_id_file" --timeout 900
python3 -m agentplatform.deploy.verify "$run_id_file" \
  --no-lost-steps --no-duplicate-effects --all-terminal --max-resume-p99 30
