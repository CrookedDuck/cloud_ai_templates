#!/bin/bash
# =============================================================================
#  Idle watchdog for vast.ai instances
#
#  Destroys the instance itself when nothing has used it for IDLE_STOP_MIN
#  minutes, so a forgotten server stops billing even if the app that started
#  it (e.g. launcher/launcher.py) was closed or the computer went to sleep.
#
#  "Used" means: the GPU was busy (utilization above IDLE_GPU_PCT at any
#  5-second sample), or more than IDLE_NET_KB of network traffic came in during
#  the minute (model downloads, uploaded audio, prompts with long context).
#
#  Environment variables:
#    IDLE_STOP_MIN    minutes without use before the instance goes (unset/0: off)
#    IDLE_ACTION      destroy (default; the disk is deleted) or stop (disk kept,
#                     storage still billed)
#    IDLE_GPU_PCT     GPU utilization that counts as use (default 5)
#    IDLE_NET_KB      incoming KB per minute that count as use (default 2048)
#
#  vast.ai gives every instance CONTAINER_ID and CONTAINER_API_KEY, a key that
#  may only manage this instance; the watchdog uses those.
#  Installed by llm-api.sh and music-structure.sh as a supervisor service.
# =============================================================================
set -uo pipefail
source /etc/environment 2>/dev/null || true

IDLE_STOP_MIN=${IDLE_STOP_MIN:-0}
IDLE_ACTION=${IDLE_ACTION:-destroy}
IDLE_GPU_PCT=${IDLE_GPU_PCT:-5}
IDLE_NET_KB=${IDLE_NET_KB:-2048}
API=https://console.vast.ai/api/v0

log() { printf '[idle-watchdog %s] %s\n' "$(date +%H:%M:%S)" "$*"; }

if ! [[ $IDLE_STOP_MIN =~ ^[0-9]+$ ]] || (( IDLE_STOP_MIN == 0 )); then
    log "IDLE_STOP_MIN not set: watchdog off"
    exec sleep infinity  # keeps supervisor from restarting it
fi
if [[ -z ${CONTAINER_ID:-} || -z ${CONTAINER_API_KEY:-} ]]; then
    log "CONTAINER_ID / CONTAINER_API_KEY missing: cannot stop this instance, watchdog off"
    exec sleep infinity
fi

rx_bytes() {
    awk 'NR > 2 { sub(/^ +/, ""); split($0, f, /[: ]+/); if (f[1] != "lo") sum += f[2] } END { printf "%d", sum }' /proc/net/dev
}
gpu_busy() {
    local util
    util=$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | sort -n | tail -1)
    [[ -n $util ]] && (( util > IDLE_GPU_PCT ))
}

finish() {
    log "Idle for ${IDLE_STOP_MIN} min: ${IDLE_ACTION} instance ${CONTAINER_ID}"
    if [[ $IDLE_ACTION == stop ]]; then
        curl -fsS -X PUT "${API}/instances/${CONTAINER_ID}/" -H "Authorization: Bearer ${CONTAINER_API_KEY}" \
             -H 'Content-Type: application/json' -d '{"state": "stopped"}' && return 0
    else
        curl -fsS -X DELETE "${API}/instances/${CONTAINER_ID}/" -H "Authorization: Bearer ${CONTAINER_API_KEY}" && return 0
        log "Destroy refused, stopping instead"
        curl -fsS -X PUT "${API}/instances/${CONTAINER_ID}/" -H "Authorization: Bearer ${CONTAINER_API_KEY}" \
             -H 'Content-Type: application/json' -d '{"state": "stopped"}' && return 0
    fi
    return 1
}

log "Watching: ${IDLE_ACTION} after ${IDLE_STOP_MIN} min without GPU work or traffic"
idle=0
last_rx=$(rx_bytes)
while true; do
    busy=0
    for _ in $(seq 12); do  # one minute in 5-second samples
        sleep 5
        gpu_busy && busy=1
    done
    rx=$(rx_bytes)
    (( (rx - last_rx) / 1024 > IDLE_NET_KB )) && busy=1
    last_rx=$rx
    if (( busy )); then
        idle=0
    else
        idle=$(( idle + 1 ))
        (( idle % 5 == 0 )) && log "Idle for ${idle} of ${IDLE_STOP_MIN} min"
    fi
    if (( idle >= IDLE_STOP_MIN )); then
        finish && exec sleep infinity
        log "Could not ${IDLE_ACTION} the instance; trying again in a minute"
    fi
done
