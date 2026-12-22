#!/usr/bin/env bash
# provision_sandbox.sh RUN_ID IMAGE WORKSPACE_TAR
set -euo pipefail
RUN_ID="$1"; IMAGE="$2"; WS="$3"

# 1. Fresh workspace volume, sized, owned by an unprivileged uid.
vol=$(create_volume --size 4G --label "run=${RUN_ID}")
extract_into "$vol" "$WS" --owner 10001:10001

# 2. Start the sandbox: microVM runtime, read-only root, one writable mount.
start_sandbox \
  --runtime microvm \
  --image "$IMAGE" --read-only-root \
  --mount "type=volume,src=${vol},dst=/workspace,rw" \
  --user 10001:10001 --no-new-privileges \
  --cap-drop ALL \
  --network "sandbox-net-${RUN_ID}" \
  --cpus 2 --memory 4g --pids-limit 256 \
  --label "run=${RUN_ID}" \
  --env-file /dev/null                        # no inherited environment

# 3. The only route out is the egress proxy.
attach_network "sandbox-net-${RUN_ID}" --route-only egress-proxy
