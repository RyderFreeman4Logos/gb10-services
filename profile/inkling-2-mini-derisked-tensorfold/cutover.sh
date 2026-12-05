#!/usr/bin/bash
set -euo pipefail
umask 077

state="$HOME/.local/state/inkling-tensorfold-20261203"
profile="$(dirname "$(realpath -e "$0")")"
unit=vllm-aeon-ultimate-uncensored-nvfp4.service
bridge_unit=inkling-text-compat.service
drop="$HOME/.config/systemd/user/$unit.d/80-inkling-v31.conf"
bridge_drop="$HOME/.config/systemd/user/$bridge_unit.d/80-tensorfold-bridge.conf"
bridge_source="$HOME/.local/lib/inkling-tensorfold/inkling_bridge.py"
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
life() { "$lifecycle" "$@" --unit "$unit" --actor inkling-tensorfold --reason derisked-cutover; }
neighbors() {
    for neighbor in llm-guard-proxy.service vllm-embedding.service vllm-querit-4b-reranker.service; do
        systemctl --user is-active --quiet "$neighbor" || return
        printf '%s %s\n' "$neighbor" "$(invoke "$neighbor")"
    done
    get http://100.105.4.92:18012/health >/dev/null &&
    get http://100.105.4.92:18013/health >/dev/null
}
catalog() { get "$1/v1/models" | jq -er '[.data[].id] | sort[]'; }
quiet() {
    if [[ "$1" == sglang ]]; then
        get "$engine/metrics" | awk '/^sglang:num_(running|queue)_reqs[{ ]/ {n++; if ($2 != 0) busy=1} END {exit !(n >= 2 && !busy)}' || return
    else
        get "$engine/v1/load" | jq -e '.running == 0 and .waiting == 0' >/dev/null || return
    fi
    get "$guard/metrics" | awk '/^llm_guard_proxy_generation_(active|queued) / {n++; if ($2 != 0) busy=1} END {exit !(n == 2 && !busy)}' || return
    local sockets
    sockets="$(ss -Htn state established '( sport = :18010 or sport = :30000 )')" &&
        [[ -z "$sockets" ]]
}
wait_quiet() {
    local deadline=$((SECONDS + $2))
    while ((SECONDS < deadline)); do
        if quiet "$1" && sleep 2 && quiet "$1"; then return 0; fi
        sleep 3
    done
    echo "Timed out waiting for $1 requests to drain" >&2
    return 1
}
put() {
    local staged
    staged="$(mktemp "$2.next.XXXXXXXX")" || return
    if ! install -m 600 "$1" "$staged" || ! mv -T "$staged" "$2"; then
        rm -f "$staged"
        return 1
    fi
}
sample_memory() {
    local available
    available="$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)"
    printf '%s\t%s\n' "$(date -Is)" "$available" >> "$run/memory.tsv"
    if [[ ! "$available" =~ ^[0-9]+$ ]] || (( available < floor )); then
        echo "MemAvailable below 5 GiB: $available KiB" >&2
        return 1
    fi
}
wait_ready() {
    local started=$SECONDS deadline=$((SECONDS + 810))
    while ((SECONDS < deadline)); do
        if [[ "$1" == tensorfold ]]; then sample_memory || return; fi
        case "$(systemctl --user show "$unit" -p ActiveState --value)" in
            active) get "$engine/health" >/dev/null && return 0 ;;
            failed) return 1 ;;
            inactive) if (( SECONDS - started > 5 )); then return 1; fi ;;
        esac
        sleep 3
    done
    return 1
}

exec 9>"$runtime/inkling-throughput-profile.lock"
flock -n 9
[[ ! -e "$bridge_drop" && ! -L "$bridge_drop" ]]
[[ -f "$drop" && ! -L "$drop" ]]
live_sha="$(sha256sum "$drop")"
[[ "${live_sha%% *}" == 4ad7b366f334576e8a14594335d90ef7b7a04b137f1d386c214a3fe266ab196d ]]
systemctl --user is-active --quiet "$unit"

run="$(mktemp -d "$state/cutover.XXXXXXXX")"
echo "Cutover receipt directory $run"
cp -p "$drop" "$run/previous.conf"
read -r image < "$state/image-id.txt"
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
[[ "$(docker image inspect "$image" --format '{{.Id}}')" == "$image" ]]
[[ -s "$state/cuda-probe.txt" && "$(wc -l < "$state/weights-verified.txt")" == 2 ]]
(cd "$profile"; sha256sum --check source.sha256)
sed "s/@TENSORFOLD_IMAGE@/$image/" "$profile/80-inkling-v31.conf.in" > "$run/target.conf"
sha256sum "$run"/{target,previous}.conf > "$run/profiles.sha256"

# Validate the exact launch arguments without allocating a second model.
read -ra launch <<< "$(sed -n '/    @TENSORFOLD_IMAGE@ /,$p' "$profile/80-inkling-v31.conf.in" |
    sed '/^ExecStartPost/,$d; s/\\$//' | tr '\n' ' ')"
[[ "${launch[1]}" == tensorfold-native && "${launch[2]}" == serve ]]
docker run --rm --network none --entrypoint tensorfold-native "$image" \
    serve /nonexistent/argument-check "${launch[@]:4}" >"$run/argument-check.log" 2>&1 && exit 1
rg -q 'neither a directory' "$run/argument-check.log"

neighbors > "$run/neighbors.before"
catalog "$bridge" > "$run/bridge.before"
catalog "$guard" > "$run/guard.before"
before="$(invoke "$unit")"
[[ -n "$before" ]]
install -d -m 700 "$(dirname "$bridge_drop")" "$(dirname "$bridge_source")"
put "$profile/inkling_bridge.py" "$bridge_source"
put "$profile/gb10_service_ready.sh" "$(dirname "$bridge_source")/gb10_service_ready.sh"
put "$profile/evict-pooling-weight-cache.py" "$(dirname "$bridge_source")/evict-pooling-weight-cache.py"

rollback() {
    local rc=$?
    trap - EXIT HUP INT TERM
    if cmp -s "$drop" "$run/previous.conf" && [[ "$(invoke "$unit")" == "$before" ]] &&
        systemctl --user is-active --quiet "$unit"; then
        exit "$rc"
    fi
    echo "Verifying whether the text seat can be restored" >&2
    if get "$engine/health" >/dev/null 2>&1 && ! wait_quiet tensorfold 180; then
        echo "Restoration deferred while replacement requests are in progress" >&2
        exit 1
    fi
    if life stop && put "$run/previous.conf" "$drop" && rm -f "$bridge_drop" &&
        systemctl --user daemon-reload && systemctl --user restart "$bridge_unit" &&
        life start --reset-failed && wait_ready sglang &&
        catalog "$guard" > "$run/guard.restored" && cmp -s "$run/guard.before" "$run/guard.restored" &&
        neighbors > "$run/neighbors.restored" && cmp -s "$run/neighbors.before" "$run/neighbors.restored"; then
        date -Is > "$run/rollback.ok"
        echo "Previous profile, Guard aliases and neighboring services verified" >&2
    else
        echo "Restoration needs attention. Previous profile is $run/previous.conf" >&2
    fi
    exit "$rc"
}

wait_quiet sglang 1800
cmp -s "$drop" "$run/previous.conf"
[[ "$(invoke "$unit")" == "$before" ]]
trap rollback EXIT
trap 'exit 1' HUP INT TERM
life stop
sample_memory
# Allow for the private windows and the still-running pooling models.
awk '/^MemAvailable:/ {exit !($2 >= 67 * 1024 * 1024)}' /proc/meminfo
put "$run/target.conf" "$drop"
put "$profile/80-tensorfold-bridge.conf" "$bridge_drop"
systemctl --user daemon-reload
systemctl --user restart "$bridge_unit"
life start --reset-failed
wait_ready tensorfold
get "$engine/health" | jq -e --arg model "$model" \
    'select(.status == "ok" and .model == $model and .max_batch_size == 8) | {status,model,max_batch_size,backend,version,memory}' > "$run/health.json"
get "$engine/v1/models" | jq -e --arg model "$model" \
    '.data[] | select(.id == $model and .max_model_len == 299008) | {id,max_model_len}' > "$run/context.json"
catalog "$bridge" > "$run/bridge.after"
catalog "$guard" > "$run/guard.after"
cmp -s "$run/bridge.before" "$run/bridge.after"
cmp -s "$run/guard.before" "$run/guard.after"
curl -fsS --max-time 30 -H 'Content-Type: application/json' \
    --data '{"model":"nokeepai/Inkling-2-Mini-Unbound-none","messages":[{"role":"user","content":"OK"}],"max_tokens":64,"temperature":0,"stream":false,"chat_template_kwargs":{"enable_thinking":false}}' \
    "$guard/v1/chat/completions" | jq -e '
        {
            object,
            choices: (.choices | length),
            finish_reason: .choices[0].finish_reason,
            completion_tokens: .usage.completion_tokens,
            text_present: (.choices[0].message | [.content, .reasoning_content, .reasoning] |
                any(type == "string" and test("\\S")))
        }
    ' > "$run/guard-smoke.json"
jq -e '.object == "chat.completion" and .choices > 0 and .text_present' "$run/guard-smoke.json" > "$run/guard-smoke.ok"
for _ in {1..13}; do
    sample_memory
    neighbors > "$run/neighbors.after"
    cmp -s "$run/neighbors.before" "$run/neighbors.after"
    sleep 5
done
test "$(invoke "$unit")" != "$before"
live_image="$(docker inspect --format '{{.Image}}' "${unit%.service}")"
[[ "$live_image" == "$image" ]]
cmp -s "$drop" "$run/target.conf"
date -Is | tee "$run/deploy.ok"
trap - EXIT HUP INT TERM
