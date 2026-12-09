#!/usr/bin/env bash
# Run the game once per diagnostic configuration and report the flip count at
# 22 s (the freeze leaves it at 8). Results: $LBPK_BUILD_DIR/knob_matrix.txt
# LBPK_BUILD_DIR defaults to a folder named LBPKBuild next to this repository.
here="$(cd "$(dirname "$0")" && pwd)"
build="${LBPK_BUILD_DIR:-$(cd "$here/../.." && pwd)/LBPKBuild}"
cd "$build" || exit 1
out="$build/knob_matrix.txt"
: > "$out"
run() {
    label="$1"; shift
    env "$@" PS3_DUMP_AT=22 powershell -NoProfile -ExecutionPolicy Bypass \
        -File "$(cygpath -w "$here/run_and_shoot.ps1" 2>/dev/null || echo "$here/run_and_shoot.ps1")" \
        -Seconds 24 -Shots 1 -OutDir "$build/shots_exp/$label" > /dev/null 2>&1
    cp run.err.log "knob_$label.err.log"
    flips=$(grep -o "\[dump\] t=22s flips=[0-9]*" run.err.log | grep -o "[0-9]*$")
    rets=$(grep -c "RETURNED rc=0" run.err.log)
    last=$(grep "\[fs\] open" run.err.log | tail -1 | sed "s/.*SHADERS\///; s/'.*//")
    echo "$label: flips=$flips task-returns=$rets last-file=$last" | tee -a "$out"
}
run base         X=1
run sync_ack     LBP_SYNC_ACK=1
run ws_drain     LBP_WS_DRAIN=2
run jobdone      LBP_HLE_JOBDONE=1
run persist      LBP_PERSIST_LS=1
run real_policy  LBP_REAL_POLICY=1
run combo        LBP_SYNC_ACK=1 LBP_WS_DRAIN=2 LBP_HLE_JOBDONE=1
echo done >> "$out"
