#!/usr/bin/bash
set -euo pipefail
umask 077

die() { printf '%s\n' "$*" >&2; exit 1; }
(( $# == 3 || $# == 4 )) || die "Usage: $0 NEW_IMAGE EXPECTED_OLD_IMAGE EXPECTED_OLD_CONFIG_SHA256 [RECEIPT_ROOT]"
new_image=$1 old_image=$2 expected_sha=$3
state="${4:-$HOME/.local/state/inkling-tensorfold-20261203}"
[[ "$new_image" =~ ^sha256:[0-9a-f]{64}$ && "$old_image" =~ ^sha256:[0-9a-f]{64}$ && "$new_image" != "$old_image" && "$expected_sha" =~ ^[0-9a-f]{64}$ ]] ||
    die "Provide distinct full Docker image IDs and the exact previous drop-in SHA-256"

profile="$(dirname "$(realpath -e "$0")")"
unit=vllm-aeon-ultimate-uncensored-nvfp4.service
container=${unit%.service}
drop="$HOME/.config/systemd/user/$unit.d/80-inkling-v31.conf"
lifecycle="$HOME/.local/bin/gb10_lifecycle.sh"
engine=http://127.0.0.1:30000
bridge=http://100.105.4.92:18010
guard=http://100.105.4.92:18009
model=nokeepai/Inkling-2-Mini-Unbound
floor=$((5 * 1024 * 1024))
runtime="${XDG_RUNTIME_DIR:-/run/user/$UID}"
export DOCKER_HOST="unix://$runtime/docker.sock"

get() { curl -fsS --max-time 5 "$1"; }
invoke() { systemctl --user show "$1" -p InvocationID --value; }
image() { docker inspect --type container --format '{{.Image}}' "$container"; }
life() { "$lifecycle" "$@" --unit "$unit" --actor inkling-tensorfold --reason budget-image-upgrade; }
catalog() { get "$1/v1/models" | jq -er '[.data[].id] | sort[]'; }
neighbors() {
    local neighbor invocation
    for neighbor in inkling-text-compat.service llm-guard-proxy.service vllm-embedding.service vllm-querit-4b-reranker.service; do
        systemctl --user is-active --quiet "$neighbor" || return
        invocation="$(invoke "$neighbor")" && [[ -n "$invocation" ]] || return
        printf '%s %s\n' "$neighbor" "$invocation"
    done
    get http://100.105.4.92:18012/health >/dev/null && get http://100.105.4.92:18013/health >/dev/null
}
routes_quiet() {
    get "$guard/metrics" | awk '/^llm_guard_proxy_generation_(active|queued) / {n++; if ($2 != 0) busy=1} END {exit !(n == 2 && !busy)}' || return
    local sockets
    sockets="$(ss -Htn state established '( sport = :18010 or sport = :30000 )')" && [[ -z "$sockets" ]]
}
quiet() {
    if [[ "$1" == rollback ]] && ! get "$engine/health" >/dev/null 2>&1; then
        routes_quiet
    else
        get "$engine/v1/load" | jq -e '.running == 0 and .waiting == 0' >/dev/null && routes_quiet
    fi
}
wait_quiet() {
    local deadline=$((SECONDS + $2))
    while ((SECONDS < deadline)); do
        if quiet "$1" && sleep 2 && quiet "$1"; then return 0; fi
        sleep 3
    done
    printf 'Timed out waiting for text requests to drain\n' >&2
    return 1
}
put_drop() {
    local staged
    staged="$(mktemp "$drop.next.XXXXXXXX")" || return
    if ! cp -p "$1" "$staged" || ! mv -T "$staged" "$drop"; then
        rm -f "$staged"
        return 1
    fi
}
sample_memory() {
    local available
    available="$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)"
    [[ "$available" =~ ^[0-9]+$ ]] || return 1
    printf '%s\t%s\t%s\n' "$(date -Is)" "$1" "$available" >> "$run/memory.tsv"
    if (( available < floor )); then
        printf 'MemAvailable below 5 GiB: %s KiB\n' "$available" >&2
        return 1
    fi
}
wait_ready() {
    local started=$SECONDS deadline=$((SECONDS + 810))
    while ((SECONDS < deadline)); do
        if [[ "$1" == target ]]; then sample_memory startup || return; fi
        case "$(systemctl --user show "$unit" -p ActiveState --value)" in
            active) get "$engine/health" >/dev/null && return 0 ;;
            failed) return 1 ;;
            inactive) if (( SECONDS - started > 5 )); then return 1; fi ;;
        esac
        sleep 3
    done
    return 1
}
check_routes() {
    local stage=$1
    neighbors > "$run/neighbors.$stage" && cmp -s "$run/neighbors.before" "$run/neighbors.$stage" &&
    catalog "$bridge" > "$run/bridge.$stage" && cmp -s "$run/bridge.before" "$run/bridge.$stage" &&
    catalog "$guard" > "$run/guard.$stage" && cmp -s "$run/guard.before" "$run/guard.$stage"
}

exec 9>"$runtime/inkling-throughput-profile.lock"
flock -n 9 || die "Another Inkling profile change is active"
[[ -f "$drop" && ! -L "$drop" && -x "$lifecycle" && -s "$profile/budget-probe.py" ]] || die "Missing live drop-in, lifecycle command, or budget probe"
[[ "$(sha256sum "$drop" | cut -d' ' -f1)" == "$expected_sha" ]] || die "Unexpected previous drop-in SHA-256"
[[ "$(systemctl --user show "$unit" -p DropInPaths --value)" == "$drop" ]] || die "Unexpected loaded drop-in paths"
systemctl --user is-active --quiet "$unit" || die "Previous text service is not active"
[[ "$(image)" == "$old_image" && "$(docker image inspect --format '{{.Id}}' "$old_image")" == "$old_image" &&
   "$(docker image inspect --format '{{.Id}}' "$new_image")" == "$new_image" ]] || die "Previous container or staged image does not match"
[[ "$(grep -c -- "^    $old_image tensorfold-native serve " "$drop")" == 1 &&
   "$(grep -c -- '^    --max-tokens 50000 ' "$drop")" == 1 ]] || die "Previous drop-in is not the expected TensorFold launch shape"
if grep -Fq -- '--thinking-budget' "$drop"; then die "Previous drop-in already sets a thinking budget"; fi

mkdir -p "$state"
run="$(mktemp -d "$state/budget-upgrade.XXXXXXXX")"
printf 'Budget upgrade receipts in %s\n' "$run"
cp -p "$drop" "$run/previous.conf"
[[ "$(sha256sum "$run/previous.conf" | cut -d' ' -f1)" == "$expected_sha" ]]
sed -e "s/^    $old_image tensorfold-native serve /    $new_image tensorfold-native serve /" \
    -e 's/^    --max-tokens 50000 /    --thinking-budget 32768 --max-tokens 50000 /' \
    "$run/previous.conf" > "$run/target.conf"
chmod --reference="$run/previous.conf" "$run/target.conf"
printf '%s\n' "$old_image" > "$run/previous.image"
printf '%s\n' "$new_image" > "$run/target.image"
(cd "$run"; sha256sum previous.conf target.conf > profiles.sha256)
neighbors > "$run/neighbors.before"
catalog "$bridge" > "$run/bridge.before"
catalog "$guard" > "$run/guard.before"
before="$(invoke "$unit")"
[[ -n "$before" ]]
slots="$(get "$engine/health" | jq -er '.max_batch_size | select(type == "number" and . > 0)')"
printf '%s\n' "$before" > "$run/previous.invocation"

rollback() {
    local rc=$?
    trap - EXIT
    trap '' HUP INT TERM
    if cmp -s "$drop" "$run/previous.conf" && [[ "$(invoke "$unit")" == "$before" && "$(image)" == "$old_image" ]] &&
        systemctl --user is-active --quiet "$unit"; then
        exit "$rc"
    fi
    if ! cmp -s "$drop" "$run/previous.conf" && ! cmp -s "$drop" "$run/target.conf"; then
        printf 'Rollback deferred after an unexpected drop-in change. Previous file is %s/previous.conf\n' "$run" >&2
    elif wait_quiet rollback 180 && life stop && put_drop "$run/previous.conf" && systemctl --user daemon-reload &&
        life start --reset-failed && wait_ready restored && cmp -s "$drop" "$run/previous.conf" &&
        [[ "$(image)" == "$old_image" ]] && check_routes restored; then
        date -Is > "$run/rollback.ok"
        printf 'Restored and verified the previous TensorFold image and drop-in\n' >&2
    else
        printf 'Rollback needs attention. Previous image and drop-in are recorded in %s\n' "$run" >&2
    fi
    exit "$rc"
}

wait_quiet previous 1800
cmp -s "$drop" "$run/previous.conf"
[[ "$(invoke "$unit")" == "$before" && "$(image)" == "$old_image" ]]
trap rollback EXIT
trap 'exit 1' HUP INT TERM
life stop
sample_memory stopped
awk '/^MemAvailable:/ {exit !($2 >= 67 * 1024 * 1024)}' /proc/meminfo
put_drop "$run/target.conf"
systemctl --user daemon-reload
life start --reset-failed
wait_ready target
get "$engine/health" | jq -e --arg model "$model" --argjson slots "$slots" 'select(.status == "ok" and .model == $model and .max_batch_size == $slots) | {status, model, max_batch_size, backend, version}' > "$run/health.json"
get "$engine/v1/models" | jq -e --arg model "$model" '.data[] | select(.id == $model and .max_model_len >= 262144) | {id, max_model_len}' > "$run/context.json"
check_routes ready
python3 "$profile/budget-probe.py" --engine "$engine" --guard "$guard" --responses > "$run/budget-probe.json"
for _ in {1..13}; do
    sample_memory warmed
    sleep 5
done
check_routes verified
after="$(invoke "$unit")"
[[ -n "$after" && "$after" != "$before" && "$(image)" == "$new_image" ]]
printf '%s\n' "$after" > "$run/target.invocation"
cmp -s "$drop" "$run/target.conf"
date -Is | tee "$run/deploy.ok"
trap - EXIT HUP INT TERM
