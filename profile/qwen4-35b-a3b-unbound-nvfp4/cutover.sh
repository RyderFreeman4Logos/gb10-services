#!/usr/bin/env bash
# Run from the verified staging directory on the target as the existing service owner.
set -Eeuo pipefail
umask 077
state="$HOME/.local/state/gb10-qwen4-20261213"
profile="$(cd "$(dirname "$0")" && pwd)"
cd "$profile"
unit=vllm-aeon-ultimate-uncensored-nvfp4.service
proxy=inkling-text-compat.service
engine=http://127.0.0.1:30001
guard=http://100.105.4.92:18009
bridge=http://100.105.4.92:18010
runtime="${XDG_RUNTIME_DIR:-/run/user/$UID}"
export DOCKER_HOST="unix://$runtime/docker.sock"
base="$HOME/.config/systemd/user"
prev="$base/$unit.d/80-inkling-v31.conf"
oldbridge="$base/$proxy.d/80-tensorfold-bridge.conf"
target="$base/$unit.d/90-qwen4.conf"
proxyfile="$base/$proxy.d/90-qwen4.conf"
trial="$runtime/systemd/user/$unit.d/90-qwen4-trial.conf"
gate="$runtime/systemd/user/$proxy.d/95-qwen4-maintenance.conf"
lib="$HOME/.local/lib/qwen4-unbound"
get() { curl -fsS --noproxy '*' --max-time 6 "$1"; }
models() { get "$1/v1/models" | jq -er '.data[].id' | LC_ALL=C sort; }
sys() { systemctl --user "$@"; }
inv() { sys show "$1" -p InvocationID --value; }
life() { "$HOME/.local/bin/gb10_lifecycle.sh" "$@" --unit "$unit" --actor qwen4-rollout --reason nvfp4-cutover; }
put() {
    local stage
    stage=$(mktemp "$2.XXXXXXXX") || return 1
    install -m600 "$1" "$stage" && mv -T "$stage" "$2"
}
neighbors() {
    local u
    for u in llm-guard-proxy.service vllm-embedding.service vllm-querit-4b-reranker.service; do
        sys is-active --quiet "$u" || return 1
        printf '%s %s\n' "$u" "$(inv "$u")"
    done
    get http://100.105.4.92:18012/health >/dev/null && get http://100.105.4.92:18013/health >/dev/null
}
quiet() {
    local sockets
    get "$guard/metrics" | awk '/^llm_guard_proxy_generation_(active|queued) / {n++; if ($2!=0) busy=1} END {exit !(n==2 && !busy)}' || return 1
    if [[ $1 == old ]]; then
        get http://127.0.0.1:30000/v1/load | jq -e '.running==0 and .waiting==0' >/dev/null || return 1
    else
        python3 -B -c 'import qualify; raise SystemExit(not qualify.drained())' || return 1
    fi
    sockets="$(ss -Htn state established '( sport = :18010 or sport = :30000 or sport = :30001 )')" || return 1
    [[ -z "$sockets" ]]
}
drain() {
    local deadline=$((SECONDS + 3600))
    while ((SECONDS < deadline)); do
        if quiet "$1" && sleep 3 && quiet "$1"; then return 0; fi
        sleep 10
    done
    return 1
}
released() {
    local required=$1
    for _ in {1..60}; do
        if awk -v gib="$required" '/^MemAvailable:/ {ok=($2 >= gib * 1024 * 1024)} END {exit !ok}' /proc/meminfo; then
            return 0
        fi
        sleep 1
    done
    return 1
}
ready() {
    local started=$SECONDS until_time=$((SECONDS + 3900)) phase
    while ((SECONDS < until_time)); do
        phase="$(sys show "$unit" -p ActiveState --value)" || return 1
        case "$phase" in
            active) get "$1/health" >/dev/null && return 0 ;;
            failed|deactivating) return 1 ;;
            inactive) if ((SECONDS - started > 5)); then return 1; fi ;;
        esac
        if [[ $1 == "$engine" ]]; then
            python3 -B -c 'from pathlib import Path; import qualify,sys; qualify.sample(Path(sys.argv[1]),"startup")' "$attempt" || return 1
        fi
        sleep 3
    done
    return 1
}
render() {
    sed -e "s/@KV_BYTES@/$1/g" -e "s/@RESTART@/$2/g" 90-qwen4.conf.in
}
verify_source() {
    sha256sum --check --strict --quiet release.sha256
    printf '%s  %s\n' 134b206cd2af8db6e00b7be4ee212e4f2d47c0423a56832e81edc698d20615cb "$prev" \
        e213cd173cbb6c4e56eb642d96036dd3f0f0cf293a20efd26d593d6e6b9a92fe "$oldbridge" | sha256sum --check --quiet
    [[ ! -e "$gate" && ! -L "$gate" && ! -e "$trial" && ! -e "$target" && ! -e "$proxyfile" && ! -L "$trial" && ! -L "$target" && ! -L "$proxyfile" ]]
    sys is-active --quiet "$unit"
    sys is-active --quiet "$proxy"
    sys is-active --quiet gb10-thermal.service
    [[ -z "$(ss -Hlt 'sport = :30001')" ]]
}
exec 9>"$runtime/inkling-throughput-profile.lock"
flock -n 9
verify_source
if [[ ${1:-} == --preflight ]]; then
    neighbors
    models "$guard" | grep -Fx abliterated-qwen-latest-27b-medium
    python3 -I "$HOME/.local/bin/gb10_thermal.py" --check
    exit
fi
[[ ${1:-} == --deploy && $# == 1 ]]
python3 -I verify_artifacts.py --state "$state"
jq -e '.ok==true' "$state/artifacts-ok.json" >/dev/null
run=$(mktemp -d "$state/cutover.XXXXXXXX")
echo "$run" | tee "$state/latest-cutover"
cp "$state/artifacts-ok.json" "$run/"
neighbors >"$run/neighbors.before"
models "$guard" >"$run/guard.before"
models "$bridge" >"$run/bridge.before"
python3 -I qualify.py neighbors "$run"
before=$(inv "$unit")
test -n "$before"
mkdir -p "$runtime/systemd/user/$unit.d" "$runtime/systemd/user/$proxy.d" "$lib"
get "$bridge/v1/models" | jq -e '{object:"list",data:.data} | select(.data|length>0)' >"$run/maintenance.json"
sed "/^ExecStart=./s|$| --guard-maintenance-lock --maintenance-file $run/maintenance.json|" 90-qwen4-bridge.conf >"$run/gate.conf"
open_bridge() {
    rm -f -- "$gate" && sys daemon-reload && sys restart "$proxy" || return 1
    for _ in {1..30}; do
        if get "$bridge/health" >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    return 1
}
maintenance() {
    put "$run/gate.conf" "$gate" && sys daemon-reload && sys restart "$proxy" || return 1
    local code
    for _ in {1..30}; do
        code=$(curl -sS --noproxy '*' --max-time 4 -o /dev/null -w '%{http_code}' \
            -H 'Content-Type: application/json' --data '{}' "$bridge/v1/chat/completions") || code=000
        if [[ "$code" == 423 ]]; then
            models "$bridge" >"$run/gate.models" && cmp "$run/bridge.before" "$run/gate.models"
            return $?
        fi
        sleep 1
    done
    return 1
}
put inkling_bridge.py "$lib/inkling_bridge.py"
put verify_scope.py "$lib/verify_scope.py"
public=0
rollback() {
    local rc=$?
    trap - EXIT INT TERM HUP
    set +e
    if [[ $(inv "$unit") == "$before" ]] && sys is-active --quiet "$unit"; then
        open_bridge || date -Is >"$run/rollback.failed"
        exit "$rc"
    fi
    if [[ "$public" == 1 ]]; then
        # A slow health check cannot establish that all requests have finished.
        # Account for arrivals between the first drain and closing admission.
        if ! drain new || ! maintenance || ! drain new; then
            echo "Unable to prove safe handover. Defer restoration." >&2
            date -Is >"$run/recovery-deferred"
            exit 1
        fi
    fi
    if life stop && rm -f -- "$trial" "$target" "$proxyfile" &&
       sys daemon-reload &&
       released 74 && life start --reset-failed && ready http://127.0.0.1:30000 && open_bridge &&
       models "$bridge" >"$run/bridge.restored" && cmp "$run/bridge.before" "$run/bridge.restored" &&
       models "$guard" >"$run/guard.restored" && cmp "$run/guard.before" "$run/guard.restored" &&
       neighbors >"$run/neighbors.restored" && cmp "$run/neighbors.before" "$run/neighbors.restored"; then
        date -Is >"$run/rollback.ok"
    else
        date -Is >"$run/rollback.failed"
    fi
    exit "$rc"
}
drain old
verify_source
[[ $(inv "$unit") == "$before" ]]
trap rollback EXIT
trap 'exit 1' INT TERM HUP
maintenance
drain old
[[ $(inv "$unit") == "$before" ]]
neighbors >"$run/neighbors.drained"
cmp "$run/neighbors.before" "$run/neighbors.drained"
life stop
kv=$((32 * 1024 * 1024 * 1024))
stage=short
for pass in 1 2 3 4; do
    attempt="$run/probe-$pass"
    mkdir "$attempt"
    echo "$(date -Is) $stage kv_bytes=$kv" | tee -a "$run/progress"
    render "$kv" no >"$attempt/candidate.conf"
    put "$attempt/candidate.conf" "$trial"
    sys daemon-reload
    sys show "$unit" -p DropInPaths --value | grep -F "$trial" >/dev/null
    released 67
    life start --reset-failed
    ready "$engine"
    inv "$unit" >"$attempt/invocation"
    grep -Eq '^[0-9a-f]{32}$' "$attempt/invocation"
    python3 -I "$HOME/.local/bin/gb10_thermal.py" --check
    python3 -I "$lib/verify_scope.py" --check >"$attempt/scope"
    neighbors >"$attempt/neighbors"
    cmp "$run/neighbors.before" "$attempt/neighbors"
    python3 -I qualify.py "$stage" "$attempt"
    [[ $(inv "$unit") == "$(cat "$attempt/invocation")" ]]
    neighbors >"$attempt/neighbors.after"
    cmp "$run/neighbors.before" "$attempt/neighbors.after"
    cat "$attempt/plateau.json"
    if jq -e '.accepted==true' "$attempt/plateau.json" >/dev/null; then break; fi
    [[ $pass -lt 4 ]]
    kv=$(python3 -I tune.py "$attempt/plateau.json" "$kv")
    stage=long
    life stop
done
jq -e '.accepted and .long' "$attempt/plateau.json" >/dev/null
render "$kv" on-failure >"$run/accepted.conf"
put "$run/accepted.conf" "$target"
rm "$trial"
put 90-qwen4-bridge.conf "$proxyfile"
sys daemon-reload
cmp "$target" "$run/accepted.conf"
[[ $(inv "$unit") == "$(cat "$attempt/invocation")" ]]
sys show "$unit" -p DropInPaths --value | grep -F "$target" >/dev/null
public=1
open_bridge
python3 -I qualify.py live "$run"
python3 -I "$lib/verify_scope.py" --check >"$run/scope.after"
python3 -I "$HOME/.local/bin/gb10_thermal.py" --check
neighbors >"$run/neighbors.after"
cmp "$run/neighbors.before" "$run/neighbors.after"
[[ $(inv "$unit") == "$(cat "$attempt/invocation")" ]]
date -Is | tee "$run/deploy.ok"
trap - EXIT INT TERM HUP
