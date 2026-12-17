#!/usr/bin/env bash
# Run from the verified staging directory on the target as the existing service owner.
set -Eeuo pipefail
umask 077
state="$HOME/.local/state/gb10-aeon4-20261214"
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
prev="$base/$unit.d/90-qwen4.conf"
oldbridge="$base/$proxy.d/90-qwen4.conf"
target="$base/$unit.d/95-aeon4.conf"
proxyfile="$base/$proxy.d/95-aeon4.conf"
trial="$runtime/systemd/user/$unit.d/96-aeon4-trial.conf"
trialproxy="$runtime/systemd/user/$proxy.d/96-aeon4-trial.conf"
gate="$runtime/systemd/user/$proxy.d/97-aeon4-maintenance.conf"
lib="$HOME/.local/lib/aeon4-liberated"
upgrade=0
shared=0
full=0
reserve4=0
previous_context=1048576
context=1048576
accept_args=()
template=95-aeon4.conf.in
oldcheck=(python3 -I "$HOME/.local/lib/qwen4-unbound/verify_scope.py" --check)
if [[ ${1:-} == --upgrade-035 || ${1:-} == --shared || ${1:-} == --shared-1m || ${1:-} == --shared-4g ]]; then
    if [[ $1 != --upgrade-035 ]]; then shared=1; fi
    if [[ $1 == --shared-1m || $1 == --shared-4g ]]; then full=1; fi
    if [[ $1 == --shared-4g ]]; then reserve4=1; fi
    shift
    upgrade=1
    state="$HOME/.local/state/gb10-aeon4-upgrade-20261216"
    prev=$target
    oldbridge=$proxyfile
    previous_lib=$lib
    oldcheck=(python3 -I "$previous_lib/verify_scope.py" --aeon4 --check)
    lib="$HOME/.local/lib/aeon4-v035"
    template=96-aeon4-v035.conf.in
    target="$base/$unit.d/96-aeon4-v035.conf"
    proxyfile="$base/$proxy.d/96-aeon4-v035.conf"
    trial="$runtime/systemd/user/$unit.d/98-aeon4-v035-trial.conf"
    trialproxy="$runtime/systemd/user/$proxy.d/98-aeon4-v035-trial.conf"
    gate="$runtime/systemd/user/$proxy.d/99-aeon4-v035-maintenance.conf"
fi
if ((shared)); then
    state="$HOME/.local/state/gb10-aeon4-shared-20261216"
    mtp_text=$target
    mtp_bridge=$proxyfile
    prev=$target
    oldbridge=$proxyfile
    previous_lib=$lib
    oldcheck=(python3 -I "$previous_lib/verify_scope.py" --aeon4 --check)
    lib="$HOME/.local/lib/aeon4-shared"
    template=97-aeon4-shared.conf.in
    target="$base/$unit.d/97-aeon4-shared.conf"
    proxyfile="$base/$proxy.d/97-aeon4-shared.conf"
    draft="$HOME/models/hf/Qwen4-35B-A3B-DFlash2-c5a9152602aa"
    context=524288
    accept_args=(--shared)
    if ((full)); then
        previous_state=$state
        state="$HOME/.local/state/gb10-aeon4-shared-1m-20261216"
        prev=$target
        oldbridge=$proxyfile
        previous_lib=$lib
        oldcheck=(python3 -I "$previous_lib/verify_scope.py" --aeon4 --check)
        lib="$HOME/.local/lib/aeon4-shared-1m"
        target="$base/$unit.d/98-aeon4-shared-1m.conf"
        proxyfile="$base/$proxy.d/98-aeon4-shared-1m.conf"
        previous_context=524288
        context=1048576
        accept_args=(--shared-1m)
        if ((reserve4)); then
            previous_state=$state
            state="$HOME/.local/state/gb10-aeon4-shared-4g-20261216"
            prev=$target
            oldbridge=$proxyfile
            previous_lib=$lib
            oldcheck=(python3 -I "$previous_lib/verify_scope.py" --aeon4 --check)
            lib="$HOME/.local/lib/aeon4-shared-4g"
            target="$base/$unit.d/99-aeon4-shared-4g.conf"
            proxyfile="$base/$proxy.d/99-aeon4-shared-4g.conf"
            previous_context=1048576
            # Maintenance must sort after both the private and permanent pairs.
            trial="$runtime/systemd/user/$unit.d/99-trial.conf"
            trialproxy="$runtime/systemd/user/$proxy.d/99-trial.conf"
            gate="$runtime/systemd/user/$proxy.d/99-z-maintenance.conf"
        fi
    fi
fi
get() { curl -fsS --noproxy '*' --max-time 6 "$1"; }
models() { get "$1/v1/models" | jq -er '.data[].id' | LC_ALL=C sort; }
sys() { systemctl --user "$@"; }
inv() { sys show "$1" -p InvocationID --value; }
life() { "$HOME/.local/bin/gb10_lifecycle.sh" "$@" --unit "$unit" --actor qwen4-rollout --reason aeon4-qualification; }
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
# A missing HTTP response alone is never proof that a request has stopped.
failed_engine_gone() {
    local id mode listener containers scope
    [[ ${restoring:-0} == 1 && ${public:-0} == 1 ]] || return 1
    mode=$(sys show "$unit" -p ActiveState --value) || return 1
    [[ "$mode" == inactive || "$mode" == failed ]] || return 1
    id=$(cat "$attempt/cid") || return 1
    [[ $id =~ ^[a-f0-9]{64}$ ]] || return 1
    scope=$(sys show "docker-$id.scope" -p ActiveState --value) || return 1
    [[ $scope == inactive || $scope == failed ]] || return 1
    listener=$(ss -Hltn 'sport = :30001') || return 1
    containers=$(docker ps --no-trunc --filter "name=^/vllm-aeon-ultimate-uncensored-nvfp4$" -q) || return 1
    [[ -z $listener && -z $containers && ! -e "$cidfile" && ! -L "$cidfile" ]]
}
quiet() {
    local sockets
    get "$guard/metrics" | awk '
        /^llm_guard_proxy_generation_(active|queued) / {n++}
        /^llm_guard_proxy_(generation_(profile_)?(active|queued)|restart_queue_depth|stuck_watchdog_restart_queue_depth)[{ ]/ && $NF != 0 {busy=1}
        END {exit !(n==2 && !busy)}' || return 1
    python3 -B -c 'import qualify; raise SystemExit(not qualify.drained())' || failed_engine_gone || return 1
    sockets="$(ss -Htn state established '( sport = :18010 or sport = :30000 or sport = :30001 )')" || return 1
    [[ -z "$sockets" ]]
}
drain() {
    local deadline=$((SECONDS + 3600))
    while ((SECONDS < deadline)); do
        if quiet && sleep 5 && quiet; then return 0; fi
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
        if [[ $1 == "$engine" && $restoring == 0 ]]; then
            python3 -B -c 'from pathlib import Path
import contextlib, qualify, sys
with qualify.shared_4g_reserve() if sys.argv[2] == "1" else contextlib.nullcontext():
    qualify.sample(Path(sys.argv[1]), "startup")' "$attempt" "$reserve4" || return 1
        fi
        sleep 3
    done
    return 1
}
render() {
    local overlay=97
    if ((reserve4)); then overlay=99; elif ((full)); then overlay=98; fi
    sed -e "1s/only the 97 pair/only the $overlay pair/" -e "s/--max-model-len 524288 /--max-model-len $context /" -e "s|/aeon4-shared/verify_scope.py|/${lib##*/}/verify_scope.py|g" -e "s/@UTIL@/$1/g" -e "s/@KV_BYTES@/$1/g" -e "s/@RESTART@/$2/g" "$template"
}
image=ghcr.io/aeon-7/aeon-vllm-ultimate@sha256:f743480083e38451fa7e8c4601436142e65bc402bd5e5cd8f6481f8163b415b1
model="$HOME/models/hf/AEON4-35B-A3B-LIBERATED-NVFP4-143463c67b3b"
therm="$HOME/.local/bin/gb10_thermal.py"
cidfile="$HOME/.local/state/gb10-vllm-cids/vllm-aeon-ultimate-uncensored-nvfp4.cid"
prior="$HOME/models/hf/Qwen4-35B-A3B-Unbound-NVFP4-2925ce097da1"
old_id=sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286
image_id=sha256:8b8903bce6ce324a2031c9d8d6b7feb66f5acea10c6e0ce8e5b46fdec44a2344
if ((upgrade)); then
    rollback_image=$image
    rollback_image_id=$image_id
    image=ghcr.io/aeon-7/aeon-vllm-ultimate@sha256:b6fefb133ea668ced7fdd276c5950cb0da07722870d95e53a2941d1540a9b95e
    image_id=sha256:d3ea3824e6c9cb9dcf12d30bf10da8fc698f4ec904c16548c4c9a1dc62e4a7d7
fi
if ((shared)); then
    # Same immutable image, different draft, cache geometry and scope verifier path.
    rollback_image=$image
    rollback_image_id=$image_id
fi
restored_context() {
    if ((shared)); then
        get "$1/v1/models" | jq -e --argjson n "$previous_context" '
            [.data[] | select(.id == "qwen-27b-latest" or .id == "qwen-27b-latest-raw")]
            | length == 2 and all(.max_model_len == $n and .context_length == $n)' >/dev/null
    fi
}
# Require an intact local fallback and its measured capacity before each extension.
verify_shared_base() {
    local source probe pool util
    source=$(cat "$previous_state/latest-cutover")
    [[ ! -L $source && ${source%/*} == "$previous_state" && ${source##*/} =~ ^cutover\.[A-Za-z0-9]{8}$ ]]
    [[ -s $source/deploy.ok && ! -e $source/rollback.start ]]
    [[ ! -L $prev && ! -L $oldbridge && $source/accepted.conf -ef $prev && $source/bridge.conf -ef $oldbridge ]]
    for probe in "$source"/probe-{3,2,1}; do [[ ! -d $probe ]] || break; done
    jq -e --argjson n "$previous_context" '.accepted and .tested_context == $n' "$probe/plateau.json" >/dev/null
    pool=$(jq -er --argjson n "$previous_context" 'select(.ok and .block_size == 2304 and .context == $n) | .pool_tokens' "$probe/pool.json")
    [[ $pool =~ ^[0-9]+$ && $pool -ge 1057536 ]]
    util=$(sed -nE 's/.*--gpu-memory-utilization ([0-9.]+) .*/\1/p' "$prev")
    [[ $util =~ ^0\.5(0[0-9]?|[12][0-9]?|3[0-5]?)$ ]]
    # The initial 98 deployment inherited the 97 header. Verify all
    # other bytes unchanged and accept only these two exact variants.
    local header=97
    if ((reserve4)) && grep -Fqx '# AEON Spark Shared, upstream revision 2d05853d7c50. Roll back by removing only the 98 pair.' "$prev"; then header=98; fi
    sed -e "1s/only the 97 pair/only the $header pair/" -e "s/@UTIL@/$util/g" -e 's/@RESTART@/on-failure/g' \
        -e "s/--max-model-len 524288 /--max-model-len $previous_context /" \
        -e "s|/aeon4-shared/verify_scope.py|/${previous_lib##*/}/verify_scope.py|g" "$template" | cmp - "$prev"
    sed -e "s/@POOL@/$pool/g" -e 's/@BLOCK@/2304/g' -e "s/1048576/$previous_context/" \
        -e "s|/aeon4-liberated/|/${previous_lib##*/}/|" 95-aeon4-bridge.conf.in | cmp - "$oldbridge"
    initial_kv=$util
    if ((reserve4)); then
        # The extra 0.016 on this GB10 uses about 1.9 GiB. Never raise
        # the fraction further on a failed private trial.
        [[ $util == 0.521 && $pool == 1320192 ]]
        python3 -I shared_guard.py check
        initial_kv=0.537
    fi
}
verify_shared() {
    [[ -d $draft && ! -L $draft && -f $draft/model.safetensors && ! -L $draft/model.safetensors ]]
    [[ -f $draft/config.json && ! -L $draft/config.json ]]
    [[ $(find "$draft" -mindepth 1 -maxdepth 1 ! -name LICENSE ! -name config.json ! -name model.safetensors -print -quit) == "" ]]
    printf '%s  %s\n' f82cce39618e509d69ae51a3ed56c774d552b504951c0f9dc138862194f2203c "$mtp_text" \
        d5db15b7087dd0141016fb9f9004988f332952c3f65d30a3e305bb32a4bb92e7 "$mtp_bridge" \
        62812584d0cb5a1824a8141d7996cd546a97df952fe785a8e6e0c07e96a0801f "$draft/config.json" \
        9b707b7f542bedc150929ccaa303f1d9a86214d9ea8dabdb24f09189373881a1 "$draft/model.safetensors" |
        sha256sum --check --strict --quiet
    cmp verify_scope_035.py "$previous_lib/verify_scope.py"
    if ! cmp -s inkling_bridge.py "$previous_lib/inkling_bridge.py"; then
        # 96–98 before the opt-in admission setting used this exact version.
        printf '%s  %s\n' 5298612935fcfada0e1dce98c2dfd63b1768ef295c26991bd4e0ccb2cfcdf1b0 "$previous_lib/inkling_bridge.py" | sha256sum --check --strict --quiet
    fi
    restored_context "$guard"
    restored_context "$bridge"
    get "$engine/version" | jq -e '.version == "0.35.0+aeon.sm121a"' >/dev/null
    local old_block=1088
    if ((full)); then verify_shared_base; old_block=2304; fi
    get "$engine/metrics" | grep '^vllm:cache_config_info{' | grep -F "block_size=\"$old_block\"" >/dev/null
    [[ $(sys show "$unit" -p DropInPaths --value) == *"$prev"* ]]
    [[ $(sys show "$proxy" -p DropInPaths --value) == *"$oldbridge"* ]]
}
verify_upgrade() {
    local f
    sha256sum --check --strict --quiet release.sha256
    for f in "$target" "$proxyfile" "$trial" "$trialproxy" "$gate" \
        "$runtime/systemd/user/"{"$unit","$proxy"}.d/{96-aeon4-trial,97-aeon4-maintenance,98-aeon4-v035-trial,99-aeon4-v035-maintenance}.conf; do
        [[ ! -e $f && ! -L $f ]]
    done
    for f in "$unit" "$proxy" gb10-thermal.service; do sys is-active --quiet "$f"; done
    docker image inspect --platform linux/arm64 "$rollback_image" --format '{{.Id}} {{.Os}} {{.Architecture}}' |
        grep -Fx "$rollback_image_id linux arm64" >/dev/null
    grep -Fqx "AEON_IMAGE = \"$image\"" verify_scope_035.py
    grep -Fq -- "--entrypoint vllm $image " "$template"
    if ((shared)); then
        verify_shared
    else
        printf '%s  %s\n' c0a236afdb9f14141074ce37e159417a04ff689b8c613c84abb2d39f66eb073c "$prev" \
            4bfb5e92cd6142378013cf0aca47464cfc1939629381d6adfe4b3307bf5693ab "$oldbridge" \
            9c4566063013d615f93dd6731a543dd41f53919487634a755ffe0c7acc25d680 "$previous_lib/responses.py" |
            sha256sum --check --quiet
        cmp verify_scope.py "$previous_lib/verify_scope.py"
        printf '%s  %s\n' f0fcd1e2c4628314ea940421324ad2087927f66a655bde5a9568a25a447c3d87 "$previous_lib/inkling_bridge.py" | sha256sum --check --quiet
    fi
    cmp gb10_thermal.py "$therm"
    [[ -d "$HOME/.cache/gb10-aeon4-ple-143463c67b3b" && ! -L "$lib" ]]
    [[ -x "$HOME/.local/bin/gb10_lifecycle.sh" && -x "$HOME/.local/bin/llm_guard_proxy_publish_cgroup_registration.sh" ]]
    [[ -r "$HOME/.local/lib/inkling-tensorfold/gb10_service_ready.sh" ]]
    [[ -z "$(ss -Hlt 'sport = :38010')" && $(uname -m) == aarch64 ]]
    [[ $(df -B1 --output=avail "$HOME" | tail -1) -ge $((50 * 1024**3)) ]]
    "${oldcheck[@]}"
    python3 -I "$therm" --check
    models "$engine" | grep -Fx AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4 >/dev/null
    models "$guard" | grep -Fx qwen-27b-latest-raw >/dev/null
}
rollback_assets() {
    local f
    docker image inspect "vllm/vllm-openai@$old_id" --format '{{.Id}} {{.Os}} {{.Architecture}}' |
        grep -Fx "$old_id linux arm64" >/dev/null
    [[ -d $prior && ! -L $prior ]]
    local core=301835cd8b46acc4a51c50ed604af9142065758292e49ba4851460a3cc3b1d48
    grep -Fx "EXPECTED_CORE_SHA256=$core" "$HOME/.local/bin/gb10_verify_vllm_no_swap.sh" >/dev/null
    printf '%s  %s\n' "$core" "$HOME/.local/bin/gb10_verify_vllm_no_swap_core.py" | sha256sum --quiet -c
    [[ -x "$HOME/.local/bin/gb10_lifecycle.sh" && -x "$HOME/.local/bin/llm_guard_proxy_publish_cgroup_registration.sh" ]]
    printf '%s  %s\n' 9d06fb1d095fc946a443458e1bcd57634e3a6b46efb508f38fd4a3b3c875b69c "$prior/SHA256SUMS.txt" | sha256sum -c --quiet
    for f in "$prior"/model-{00001..00011}-of-00011.safetensors "$prior"/{config.json,tokenization_qwen4.py,tiktoken.model,encoding_qwen4.py,configuration.json,model.safetensors.index.json,tokenizer_config.json} \
      "$HOME/.local/lib/inkling-tensorfold/gb10_service_ready.sh" "$HOME/.local/bin/"{gb10_verify_vllm_no_swap.sh,gb10_lifecycle.sh,llm_guard_proxy_publish_cgroup_registration.sh}; do
        [[ -r $f && -s $f && -f $f && ! -L $f ]]
    done
}
verify_source() {
    local investigation="$HOME/.local/state/gb10-lifecycle/investigation.lock"
    [[ ! -e $investigation && ! -L $investigation ]]
    if ((upgrade)); then verify_upgrade; return; fi
    rollback_assets
    [[ ! -L "$therm" ]]
    if ! cmp -s gb10_thermal.py "$therm"; then
        printf '%s  %s\n' 7c8181de9f748948ef2cf3a676730558480f1b2ee18fd303e97217b26f6f6fb0 "$therm" | sha256sum -c --quiet
    fi
    sha256sum --check --strict --quiet release.sha256
    printf '%s  %s\n' 11aa26b753e79d0adddc2cef3cb1a1ab0f8bd5ddaec1d4e7faa18b1c8d0cb248 "$prev" \
        b97bf910a2efa55a81f8cd1f232351e7053cd93dd345c61077d11f1f7a42dc38 "$oldbridge" \
        bcea66a71edf721475ee1dfcd4a61554748fb835518082ce2b1e9c800acbbbda "$HOME/.local/lib/qwen4-unbound/inkling_bridge.py" \
        10e6f818296d26a31a49ebb08d28e0434f92010c2b52d936755d63397e7a23b5 "$HOME/.local/lib/qwen4-unbound/verify_scope.py" | sha256sum --check --quiet
    local f
    for f in "$gate" "$trial" "$trialproxy" "$target" "$proxyfile"; do [[ ! -e "$f" && ! -L "$f" ]]; done
    sys is-active --quiet "$unit"
    sys is-active --quiet "$proxy"
    sys is-active --quiet gb10-thermal.service
    python3 -I "$HOME/.local/lib/qwen4-unbound/verify_scope.py" --check
    python3 -I gb10_thermal.py --check
    python3 -I "$HOME/.local/bin/gb10_thermal.py" --check
    [[ -z "$(ss -Hlt 'sport = :38010')" ]]
    [[ $(uname -m) == aarch64 ]]
    [[ $(df -B1 --output=avail "$HOME" | tail -1) -ge $((50 * 1024**3)) ]]
    models "$engine" | grep -Fx nokeepai/Qwen4-35B-A3B-Unbound >/dev/null
    models "$guard" | grep -Fx qwen-27b-latest-raw >/dev/null
}
exec 9>"$runtime/inkling-throughput-profile.lock"
flock -n 9
initial_kv=$((34 * 1024**3))
tune_args=()
if ((shared)); then
    # In shared mode the allocation is the automatic UMA fraction, never a fixed byte count.
    initial_kv=0.50
    allocation_label=utilization
else
    allocation_label=kv_bytes
fi
if ((upgrade && !shared)) && [[ ${1:-} == --resume-from-38 ]]; then
    # Resume only from this host's successfully rolled back, excess-free-RAM
    # trial. Never skip verification, drain or the next functional probe.
    shift
    resume=$(cat "$state/latest-cutover")
    [[ ! -L $resume && ${resume%/*} == "$state" && ${resume##*/} =~ ^cutover\.[A-Za-z0-9]{8}$ &&
       -s $resume/rollback.ok && ! -e $resume/deploy.ok && ! -e $resume/probe-3 ]]
    previous_attempt="$resume/probe-2"
    grep -Fq -- "--entrypoint vllm $image " "$previous_attempt/candidate.conf"
    grep -Fq -- '--kv-cache-memory-bytes 40802189312 ' "$previous_attempt/candidate.conf"
    jq -e '.ok and .context == 1048576 and .prefix_caching' "$previous_attempt/post.json" >/dev/null
    jq -e '.accepted == false and .tested_context == 262144 and .long == false and .min_kib > 7340032' \
        "$previous_attempt/plateau.json" >/dev/null
    cmp "$prev" "$resume/text.before"
    cmp "$oldbridge" "$resume/bridge.before.conf"
    (
        cd "$HOME/.cache/gb10-aeon4-jit-035-b6fefb13"
        seed_id=$(cat cid)
        [[ $seed_id =~ ^[a-f0-9]{64}$ && $seed_id == "$(cat "$resume/probe-1/cid")" ]]
        sha256sum --check --strict --quiet files.sha256
    )
    tune_args=(--seeded)
    initial_kv=$(python3 -I tune.py "$previous_attempt/plateau.json" 40802189312 "${tune_args[@]}")
    [[ $initial_kv =~ ^[0-9]+$ ]]
    ((initial_kv > 40802189312 && initial_kv <= 319 * 1024**3 / 8))
    # Preserve at least 5.5 GiB even at the preceding 38 GiB startup low.
    awk -v delta="$((initial_kv - 40802189312))" '
        $2 == "startup" { seen++; if ($3 * 1024 < 5905580032 + delta) bad=1 }
        END { exit (!seen || bad) }' "$previous_attempt/memory.tsv"
fi
verify_source
neighbors
docker image inspect --platform linux/arm64 "$image" --format '{{.Id}} {{.Os}} {{.Architecture}}' |
    grep -Fx "$image_id linux arm64" >/dev/null
[[ $# == 1 && ( "$1" == --preflight || "$1" == --deploy ) ]]
# The image is never run for this step. Use the two pinned hashes to make
# sure the one-module backport cannot be applied to a different release.
[[ ! -L "$state" ]]
mkdir -p "$state"
[[ -d "$state" && -O "$state" ]]
check=$(mktemp -d "$state/protocol.XXXXXXXX")
(
    cid=$(docker create --pull=never --network none --read-only --entrypoint vllm "$image" --version)
    [[ $cid =~ ^[a-f0-9]{64}$ ]]
    trap 'docker rm -v "$cid" >/dev/null' EXIT
    docker cp "$cid:/opt/venv/lib/python3.12/site-packages/vllm/entrypoints/openai/responses/protocol.py" "$check/original.py"
    if ((upgrade)); then
        # 0.35 has its own Responses sampler bindings. Never mount the 0.33 backport.
        grep -Eq '^RESPONSES_TOOL_ADAPTER' "$check/original.py"
        grep -Eq 'thinking_token_budget: ThinkingTokenBudget' "$check/original.py"
        grep -Eq 'thinking_token_budget=self.thinking_token_budget' "$check/original.py"
    else
        python3 -I patch_responses.py "$check/original.py" "$check/responses.py"
    fi
)
if [[ $1 == --preflight ]]; then exit 0; fi
run=$(mktemp -d "$state/cutover.XXXXXXXX")
echo "$run" | tee "$state/latest-cutover"
if ((upgrade)); then
    cp -p "$prev" "$run/text.before"
    cp -p "$oldbridge" "$run/bridge.before.conf"
else
    (cd "$prior" && sha256sum --strict --quiet -c SHA256SUMS.txt)
    date -Is >"$run/prior.sha256.ok"
fi
python3 -I verify_artifacts.py "$model" > "$run/verified.json"
jq -e '.ok == true and .files == 34 and .shards == 15' "$run/verified.json" >/dev/null
neighbors >"$run/neighbors.before"
models "$guard" >"$run/guard.before"
models "$bridge" >"$run/bridge.before"
before=$(inv "$unit")
[[ "$before" =~ ^[a-f0-9]{32}$ ]]
mkdir -p "$runtime/systemd/user/$unit.d" "$runtime/systemd/user/$proxy.d" "$lib"
get "$bridge/v1/models" | jq -e '{object:"list",data:.data} | select(.data|length>0)' >"$run/maintenance.json"
# Always use this bundle's maintenance handler, even when rolling back.
sed -E -e "s@%h/.local/lib/[^/]+/inkling_bridge.py@%h/.local/lib/${lib##*/}/inkling_bridge.py@" \
    -e "/^ExecStart=./s|$| --guard-maintenance-lock --maintenance-file $run/maintenance.json|" "$oldbridge" >"$run/gate.conf"
open_bridge() {
    rm -f -- "$gate" && sys daemon-reload && sys restart "$proxy" || return 1
    for _ in {1..30}; do
        if get "$bridge/health" >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    return 1
}
restarted=0
gate_inv=""
maintenance() {
    put "$run/gate.conf" "$gate" && sys daemon-reload || return 1
    # Re-check after source verification and daemon-reload, immediately before
    # the legacy process without a live maintenance marker is exchanged.
    drain || return 1
    if (( restoring )); then ours_or_down || return 1; fi
    restarted=1
    sys restart "$proxy" || return 1
    gate_inv=$(inv "$proxy") || gate_inv=""
    local code
    for _ in {1..30}; do
        code=$(curl -sS --noproxy '*' --max-time 4 -o "$run/gate.reply" -w '%{http_code}' \
            -H 'Content-Type: application/json' --data '{}' "$bridge/v1/chat/completions") || code=000
        if [[ "$code" == 423 ]] && jq -e '.error.code == "maintenance"' "$run/gate.reply" >/dev/null; then
            models "$bridge" >"$run/gate.models" && cmp "$run/bridge.before" "$run/gate.models"
            return $?
        fi
        sleep 1
    done
    return 1
}
put inkling_bridge.py "$lib/inkling_bridge.py"
cmp inkling_bridge.py "$lib/inkling_bridge.py"
if ((upgrade)); then
    put verify_scope_035.py "$lib/verify_scope.py"
    cmp verify_scope_035.py "$lib/verify_scope.py"
else
    put verify_scope.py "$lib/verify_scope.py"
    put "$check/responses.py" "$lib/responses.py"
    cmp "$check/responses.py" "$lib/responses.py"
fi
cp -p "$therm" "$run/thermal.before"
thermal_changed=0
set_thermal() {
    local staged
    staged=$(mktemp "$therm.XXXXXXXX") && install -m700 "$1" "$staged" &&
        mv -T "$staged" "$therm" && sys restart gb10-thermal.service &&
        sys is-active --quiet gb10-thermal.service
}
restore_thermal() {
    if ((thermal_changed)); then set_thermal "$run/thermal.before"; fi
}
restoring=0
public=0
replacing=0
candidate=""
start_pending=0
new_invocation() {
    local current
    for _ in {1..300}; do
        if current=$(inv "$unit") && [[ $current =~ ^[0-9a-f]{32}$ && $current != "$before" && $current != "$previous" ]]; then
            candidate=$current
            return 0
        fi
        sleep 0.1
    done
    return 1
}
claim_pending_start() {
    # A submitted job may outlive a failed lifecycle receipt. Never stop an
    # unknown instance on that evidence alone.
    if [[ -z $candidate ]]; then new_invocation || return 1; fi
    cmp -s "$trial" "$attempt/candidate.conf" &&
        sys show "$unit" -p DropInPaths --value | grep -F "$trial" >/dev/null &&
        python3 -I "$lib/verify_scope.py" --aeon4 --await-container &&
        [[ $(inv "$unit") == "$candidate" ]]
}
owns_gate() {
    local pid
    if [[ -n $gate_inv && $(inv "$proxy") == "$gate_inv" ]]; then return 0; fi
    # Check the actual command on reload. The manager's ExecStart may no
    # longer describe the old process, which still reads the unique marker.
    pid=$(sys show "$proxy" -p MainPID --value) || return 1
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] &&
        grep -zFxq -- '--maintenance-file' "/proc/$pid/cmdline" &&
        grep -zFxq -- "$run/maintenance.json" "/proc/$pid/cmdline" &&
        [[ $(sys show "$proxy" -p MainPID --value) == "$pid" ]]
}
ours_or_down() {
    local mode current
    mode=$(sys show "$unit" -p ActiveState --value) || return 1
    current=$(inv "$unit") || return 1
    [[ "$mode" == failed || "$mode" == inactive || ( -n "$candidate" && "$current" == "$candidate" ) ]]
}
defer() {
    # Leave an external bridge alone. Undo our own temporary maintenance
    # overlay when a public generation changes during rollback.
    if (( public )) && [[ -f "$gate" ]] && cmp -s "$gate" "$run/gate.conf"; then
        if owns_gate; then
            open_bridge || date -Is >"$run/reopen.failed"
        else
            rm -f -- "$gate" && sys daemon-reload
        fi
    fi
    date -Is >"$run/rollback.deferred"
}
guard_restored() {
    local deadline=$((SECONDS + 75))
    while ((SECONDS < deadline)); do
        if models "$guard" >"$run/guard.restored" && cmp -s "$run/guard.before" "$run/guard.restored" &&
           restored_context "$guard" && restored_context "$bridge"; then return 0; fi
        sleep 3
    done
    return 1
}
# A new file supplied by an operator is never ours, even with identical bytes.
# Use same-filesystem links for no-clobber publication and durable inode identity.
own_or_absent() {
    [[ ( ! -e "$2" && ! -L "$2" ) || ( ! -L "$2" && "$1" -ef "$2" ) ]]
}
promotion_owned() {
    own_or_absent "$run/accepted.conf" "$target" && own_or_absent "$run/bridge.conf" "$proxyfile"
}
rollback() {
    local rc=$? restore_gib=67
    if ((full)); then restore_gib=74; fi
    trap - EXIT INT TERM HUP
    set +e
    restoring=1
    date -Is >"$run/rollback.start"
    if (( ! replacing )) || { [[ $(inv "$unit") == "$before" ]] && sys is-active --quiet "$unit"; }; then
        if ! rm -f -- "$gate" || ! sys daemon-reload; then
            date -Is >"$run/rollback.failed"
        elif (( ! restarted )); then
            date -Is >"$run/unchanged"
        elif "${oldcheck[@]}" &&
             get "$engine/health" >/dev/null && open_bridge; then
            date -Is >"$run/unchanged"
        else
            date -Is >"$run/rollback.deferred"
        fi
        exit "$rc"
    fi
    if (( start_pending )) && ! claim_pending_start; then
        candidate=""
    fi
    if ! ours_or_down || ! promotion_owned; then
        defer
        exit "$rc"
    fi
    if (( public )); then
        gate_inv=""
        if ! { drain && ours_or_down && maintenance && drain; }; then
            defer
            exit "$rc"
        fi
    fi
    if ! ours_or_down || ! promotion_owned; then
        defer
        exit "$rc"
    fi
    if life stop && promotion_owned && rm -f -- "$trial" "$trialproxy" "$target" "$proxyfile" &&
       restore_thermal && sys daemon-reload && released "$restore_gib" && life start --reset-failed && ready "$engine" &&
       "${oldcheck[@]}" &&
       open_bridge && models "$bridge" >"$run/bridge.restored" && cmp "$run/bridge.before" "$run/bridge.restored" &&
       guard_restored &&
       neighbors >"$run/neighbors.restored" && cmp "$run/neighbors.before" "$run/neighbors.restored"; then
        date -Is >"$run/rollback.ok"
    else
        date -Is >"$run/rollback.failed"
    fi
    exit "$rc"
}
drain
verify_source
[[ $(inv "$unit") == "$before" ]]
trap rollback EXIT
trap 'exit 1' INT TERM HUP
maintenance
drain
[[ $(inv "$unit") == "$before" ]]
neighbors >"$run/neighbors.drained"
cmp "$run/neighbors.before" "$run/neighbors.drained"
[[ $(inv "$unit") == "$before" ]]
replacing=1
life stop
previous=$before
# The heat controller changes only while the text container is absent.
kv=$initial_kv
trial_args=()
if ((upgrade)); then
    # The first cold 0.35 compilation exhausted headroom at 39.5 GiB.
    trial_args=(--engine-upgrade)
    if ((shared)); then trial_args=("${accept_args[@]}"); fi
    if ((reserve4)); then trial_args=(--shared-4g); fi
else
    thermal_changed=1
    set_thermal "$profile/gb10_thermal.py"
fi
for pass in 1 2 3; do
    attempt="$run/probe-$pass"
    mkdir "$attempt"
    echo "$(date -Is) pass=$pass $allocation_label=$kv" | tee -a "$run/progress"
    render "$kv" no >"$attempt/candidate.conf"
    put "$attempt/candidate.conf" "$trial"
    sys daemon-reload
    sys show "$unit" -p DropInPaths --value | grep -F "$trial" >/dev/null
    if ((reserve4)); then released 75; elif ((shared)); then released 74; else released 67; fi
    sys is-active --quiet gb10-thermal.service
    start_pending=1
    life start --reset-failed
    new_invocation
    start_pending=0
    ready "$engine"
    [[ $(inv "$unit") == "$candidate" ]]
    cp "$cidfile" "$attempt/cid"
    grep -Eq '^[0-9a-f]{64}$' "$attempt/cid"
    inv "$unit" >"$attempt/invocation"
    grep -Eq '^[0-9a-f]{32}$' "$attempt/invocation"
    python3 -I "$HOME/.local/bin/gb10_thermal.py" --check
    python3 -I "$lib/verify_scope.py" --aeon4 --check >"$attempt/scope"
    neighbors >"$attempt/neighbors"
    cmp "$run/neighbors.before" "$attempt/neighbors"
    (
        cd "$attempt"
        python3 -I "$profile/accept.py" "${accept_args[@]}" pool >pool.json
        python3 -I "$profile/accept.py" "${accept_args[@]}" sample >sample.json
        python3 -B "$profile/trial.py" "${trial_args[@]}"
        python3 -I "$profile/accept.py" "${accept_args[@]}" post >post.json
    )
    [[ $(inv "$unit") == "$(cat "$attempt/invocation")" ]]
    neighbors >"$attempt/neighbors.after"
    cmp "$run/neighbors.before" "$attempt/neighbors.after"
    cat "$attempt/plateau.json"
    if jq -e '.accepted==true' "$attempt/plateau.json" >/dev/null; then break; fi
    [[ $pass -lt 3 ]]
    if ((shared)); then
        (( !full )) || break
        kv=$(python3 -I shared_util.py "$attempt" "$kv")
    else
        kv=$(python3 -I tune.py "$attempt/plateau.json" "$kv" "${tune_args[@]}")
    fi
    drain
    [[ $(inv "$unit") == "$candidate" ]]
    life stop
    previous=$candidate
    candidate=""
done
if ((shared)); then
    jq -e --argjson n "$context" '.accepted and .tested_context == $n' "$attempt/plateau.json" >/dev/null
    jq -es --argjson n "$context" 'any(.[]; .input == ($n - 256) and .recall == true)' "$attempt/checks.jsonl" >/dev/null
elif ((upgrade)); then
    jq -e '.accepted and .tested_context == 262144 and .long == false' "$attempt/plateau.json" >/dev/null
else
    jq -e '.accepted and .long' "$attempt/plateau.json" >/dev/null
fi
pool=$(jq -er '.pool_tokens' "$attempt/pool.json")
block=$(jq -er '.block_size' "$attempt/pool.json")
[[ $pool =~ ^[0-9]+$ && $block =~ ^[0-9]+$ ]]
sed -e "s/--context-length 1048576/--context-length $context/" -e "s/@POOL@/$pool/g" -e "s/@BLOCK@/$block/g" \
    -e "s@/aeon4-liberated/inkling_bridge.py@/${lib##*/}/inkling_bridge.py@" 95-aeon4-bridge.conf.in >"$run/bridge.conf"
if ((reserve4)); then
    [[ $pool -ge 1359360 && $block == 2304 ]]
    sed -i '/^ExecStart=./s/$/ --decode-reserve 16384/' "$run/bridge.conf"
    python3 -I shared_guard.py check
fi
render "$kv" on-failure >"$run/accepted.conf"
# Keep Restart=no and both overlays volatile throughout public validation.
put "$run/bridge.conf" "$trialproxy"
sys daemon-reload
[[ $(inv "$unit") == "$candidate" && $(sys show "$unit" -p Restart --value) == no ]]
public=1
open_bridge
python3 -I accept.py "${accept_args[@]}" public >"$run/public.json"
if ((upgrade)); then
    models "$guard" >"$run/guard.after"
    models "$bridge" >"$run/bridge.after"
    cmp "$run/bridge.before" "$run/bridge.after"
    cmp "$run/guard.before" "$run/guard.after"
    python3 -I check-quality.py "$guard" "$context" --timeout 300 --tests models chat raw responses-tiny >"$run/guard.jsonl"
    [[ ! -e "$target" && ! -L "$target" && ! -e "$proxyfile" && ! -L "$proxyfile" ]]
    cmp "$prev" "$run/text.before"
    cmp "$oldbridge" "$run/bridge.before.conf"
else
    python3 -I check-quality.py "$guard" 1048576 --timeout 300 >"$run/guard.jsonl"
fi
python3 -I "$lib/verify_scope.py" --aeon4 --check >"$run/scope.after"
python3 -I "$HOME/.local/bin/gb10_thermal.py" --check
if ((reserve4)); then python3 -I shared_guard.py check; fi
neighbors >"$run/neighbors.after"
cmp "$run/neighbors.before" "$run/neighbors.after"
[[ $(inv "$unit") == "$(cat "$attempt/invocation")" ]]
ln -T "$run/accepted.conf" "$target"
ln -T "$run/bridge.conf" "$proxyfile"
promotion_owned
cmp "$target" "$run/accepted.conf"
cmp "$proxyfile" "$run/bridge.conf"
rm -- "$trial" "$trialproxy"
sys daemon-reload
sys show "$unit" -p DropInPaths --value | grep -F "$target" >/dev/null
sys show "$proxy" -p DropInPaths --value | grep -F "$proxyfile" >/dev/null
[[ $(sys show "$unit" -p Restart --value) == on-failure ]]
[[ $(inv "$unit") == "$candidate" ]]
sys is-active --quiet "$unit"
date -Is | tee "$run/deploy.ok"
trap - EXIT INT TERM HUP
