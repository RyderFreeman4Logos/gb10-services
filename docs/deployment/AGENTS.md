# AGENTS.md — Automated Playbook for gb10 Services

## Active text service on GB10

The [AEON4 profile](../../profile/aeon4-35b-a3b-liberated-nvfp4/README.md) is active.
Use Guard on port 18009 with `qwen-27b-latest` for the enforced xhigh
preset or `qwen-27b-latest-raw` for custom sampling. Both use the bridge on
18010 and the same AEON4 engine on loopback port 30001. The extended
request deadline is keyed to the compatibility aliases. The checkpoint
name has a shorter deadline at Guard.

Keep eight active slots in the shared bridge. On AEON4, count the measured
input and up to 65,536 initial output tokens plus block padding. Validate
queueing with synthetic clients and preserve the full generation limits.
Use the profile's paged admission probe only on a drained staging service.

For the 0.33 to 0.35 AEON4 engine update use the profile's
`cutover.sh --upgrade-035` mode. Keep both 95 drop-ins and the old verifier
for rollback. Verify the loaded image, native Responses budget, measured
KV pool and 96 drop-ins before reporting promotion. The original migration
mode starts from Qwen4.

Before a change, inspect the last cutover receipt, active engine identity,
KV pool, thermal controller and both pooling services. Keep the Qwen4
artifacts available for rollback. A completed promotion needs no restart.
Use synthetic requests for verification. The older profile descriptions
below apply to earlier deployments.

## Qwen4 rollback profile

For the Qwen4 seat follow the [profile](../../profile/qwen4-35b-a3b-unbound-nvfp4/README.md) and its Guard
configuration. The AEON instructions below describe earlier deployments.
Keep the Qwen4 tokenizer and the single 30001 engine behind the 18010 bridge.
Verify all public aliases through Guard, including `qwen-27b-latest` and
`qwen-27b-latest-raw`. Keep regular and experimental requests under one KV
limit. Check live request drain, thermal telemetry, the text-only rollback
pair and both pooling services before changing any unit. Verify with synthetic
input only. Never run the TensorFold migration script against a live Qwen4
seat.


> This file contains actionable deployment instructions, runtime facts, and troubleshooting commands for AI agents operating on `gb10` machines.

Goal: an agent with GB10 operator access (`rootless-docker` and `systemctl --user`) should be able to deploy the same service stack and runtime behavior as the reference host from the files in this repository.

## Host & Port Mapping
* **Host Internal IP / Tailscale IP**: `100.105.4.92` (Verify using `ip route` or `ip addr show`)
* **Docker Environment**: Rootless Docker active at `unix:///run/user/1001/docker.sock`.
* **Port Allocations**:
  * `18009`: `llm-guard-proxy.service` (stable OpenAI-compatible entrypoint for chat, embeddings, and rerank; default chat is force_disable)
  * `18010`: `vllm-aeon-ultimate-uncensored-nvfp4.service` (raw AEON chat backend; 27B DFlash is an explicit non-default fallback)
  * `18011`: `llm-guard-proxy.service` experimental guarded max-thinking AEON chat
  * `18012`: `vllm-embedding.service` (raw Qwen3-Embedding-8B backend routed by guard)
  * `18013`: `vllm-querit-4b-reranker.service` (canonical raw Querit-4B backend routed by guard)
  * `18014`: `llm-guard-proxy.service` opt-in legacy bounded AEON chat (former 18009 default)
  * `18015`: `llm-guard-proxy.service` experimental raw max-thinking AEON chat
  * `18002`: `llm-guard-proxy.service` legacy embedding-compatible listener; only embedding upstream profiles are allowed
  * `18003`: `llm-guard-proxy.service` legacy reranker-compatible listener; only reranker upstream profiles are allowed
  * `18005`: `llm-guard-proxy.service` aggregate listener for chat, embedding, and rerank profiles
  * `20080`: `sparkdash.service` loopback-only MiaAI-Lab/sparkDash dashboard (host Node; see `docs/deployment/sparkdash.md`)

## Current Reference Runtime

* Tracked vLLM source image for central AEON-backed units: `ghcr.io/aeon-7/aeon-vllm-ultimate:2026-09-11-v0.29.0-omni` (`sha256:2421bb1228a85370c1c50adb31f605c4361acf4d48d65282fcb919e74f34fae7`; runtime `v0.29.0-omni`). Ultimate `:18010` is an explicit derived local-image override `sha256:0652d5b5641f673c43455523ceb981e8ddd4df04ad862ad86edb0d59a517672e`. The index selects Linux ARM64 manifest `sha256:1cc0e0921ebf535db40f42e9d0cdf5ac0f94e5e01ac359216b8a51b79811a336`; the second unknown-platform manifest is attestation metadata.
* Rollback/superseded images remain retained: `2026-08-24-v0.27.1-omni` (`sha256:e62ac10d744ed7c8f3dd4d5631be0f7615870a88c327db9c1d382a27b36a61ee`), `2026-08-17-v0.27.1-slim` (`sha256:2fb855ffd6fbf4330cf9f4653c09d3e6584d197acba8e9e93a032da36bb4559f`), and `2026-08-16-v0.27.1` (`sha256:13c0df6a321ade60507a9026b0d2963ad51f0499a228de430eeba3bb74ad7954`).
* The prior v0.25.1 AEON build's MRv2/torchcodec/TP>1 notes are historical release evidence. The v0.29.0-omni release name is not a feature contract; use the dated tag plus immutable digest above as authority and do not infer unverified feature parity or multi-Spark hardware validation.
* `vllm-embedding.service` tracked source contract: BF16 Qwen3-Embedding-8B with 4,096-dimensional output, `max-model-len=32768`, `max-num-batched-tokens=8192`, `max-num-seqs=64`, and `kv-cache-memory-bytes=4800M`. It requests equal 128 GiB Docker memory/swap caps without imposing the obsolete 20 GiB service budget. Its post-start verifier binds full Docker ID/PID/`StartedAt`, `/proc` starttime and canonical Docker scope, scope dev/inode, and authoritative `cgroup.events`, then re-reads the unchanged identity and proves exact `memory.max`, zero `memory.swap.max`, and zero activation-time `memory.swap.current`. The validated 5,820 MiB baseline yielded 41,376 KV tokens; 4,800 MiB projects about 34,124 tokens (4.14% above 32,768) but is not production-verified until an authorized live restart prints at least 32,768 tokens.
* `vllm-aeon-27b-dflash.service` is the retained 27B DFlash fallback (not the live :18010 owner): DFlash n=10, `kv-cache-dtype=fp8_e4m3`, `attention-backend=TRITON_ATTN`, `max-model-len=262144`, `max-num-seqs=16`, and `max-num-batched-tokens=4096`. It reads `/home/obj/.config/gb10/aeon-dflash-profiles/active.env`; tracked `baseline.env` selects `gpu-memory-utilization=0.355` and `hikv.env` selects `0.45`. `active.env` currently links to HiKV. Historical clean-start baseline capacity was 286,962 KV tokens; record a v0.29.0 live receipt before making a capacity claim. Common unit bounds are `TimeoutStartSec=3000` and readiness deadline 2800. The HiKV-named unit is only a compatibility symlink to this canonical unit, never a profile selector. Guard `readiness_deadline_ms` remains `1500000` (25 minutes) and `restart_queue` timeouts remain 600 — cold start can take 15–20 minutes. See the unit header comment for deployment constraints.
* Canonical `:18010` owner is `vllm-aeon-ultimate-uncensored-nvfp4.service`: live mixed weights `/home/obj/models/AEON-7--Qwen3.8-27B-AEON-ULTIMATE-UNCENSORED-NVFP4-MIXED--8b185f4e3c97dfba1b015e652deba6be179ef5f0`, Dynamic DFlash2 K=10 lattice `[[1,1,10],[2,2,10],[3,4,8],[5,8,7],[9,10,6],[11,12,5],[13,14,4],[15,16,3]]`, `--max-num-seqs 16`, `--max-num-batched-tokens 16384`, `FULL_AND_PIECEWISE`, `max-model-len=262144`, util `0.515`, and a 72G no-swap text cgroup. Do not pass `--quantization`; `hf_quant_config.json` selects `modelopt_mixed`. Pin the derived local image ID `sha256:0652d5b5641f673c43455523ceb981e8ddd4df04ad862ad86edb0d59a517672e` (v0.29.0-omni + modelopt-54367). Readiness `ExecStartPost` uses `env -i` with `XDG_RUNTIME_DIR=/run/user/1001`. It sets `VLLM_USE_V2_MODEL_RUNNER=1` because v0.29 DFlash2 requires V2, and native `thinking_token_budget` is supported on the V2 GPU sampler. `scripts/aeon_text_stop_start.sh` recycles this Ultimate unit; Guard `restart_command` remains `/home/obj/scripts/aeon_text_stop_start.sh`.
* The v0.29.0-omni AEON text unit rotates compiled artifacts into `/home/obj/.cache/vllm-compile/aeon-qwen36-v0290-2421bb` (mounted as `/var/cache/vllm/aeon-qwen36-v0290`). The v0.27.1 namespace `/home/obj/.cache/vllm-compile/aeon-qwen36-v0271-2fb855` and prior v0.26.0 namespace `/home/obj/.cache/vllm-compile/aeon-qwen36-v0260-1aa473` remain rollback caches; retain their data.
* `vllm-querit-4b-reranker.service`: single canonical BF16 pooling production owner on `18013`, with a 32,768-token context, 4,800 MiB KV cache, equal 18 GiB Docker memory/swap caps, and the live-proven AEON scheduler profile `--max-num-batched-tokens 16384` and `--max-num-seqs 32`. Every startup first binds the exact Docker generation, then runs the unit-owned strict no-swap verifier, and finally completes the bounded rerank-readiness probe; the verifier does not query the still-starting `Type=simple` service's active state.
* `vllm-qwen3-reranker-8b.service`: BF16 pooling, `max-model-len=40960`, `max-num-batched-tokens=40960`, `kv-cache-memory-bytes=5820M`, verified 41,376 KV tokens.
* `llm-guard-proxy` routes by request `model` to the three forced AEON chat aliases (`abliterated-qwen-latest-27b-none`, `abliterated-qwen-latest-27b-low`, `abliterated-qwen-latest-27b-medium`), while the backend keeps its canonical served names (`aeon`, `abliterated-qwen-latest-27b-nvfp4`, `aeon-ultimate`); legacy qwen3.6 backend aliases (`qwen3.6-27b-decensor-by-aeon`, `qwen3.6-27b-decensored`, `qwen3.6-27b-nvfp4-fast-nothinking`) remain documented for their separate service but are not admitted by the active `:18009` Guard route. Embedding (`qwen3-embedding-8b`, `Qwen/Qwen3-Embedding-8B`), and reranker (`qwen3-reranker-8b`, `Qwen/Qwen3-Reranker-8B`) routes remain available.
* `llm-guard-proxy` default chat (`:18009`) is force_disable with a single no-thinking rung. Opt-in legacy bounded chat (`:18014`) keeps its multi-rung ladder and `bounded_answer_from_cot`; guarded max-thinking (`:18011`) uses `truncate_cot_then_answer` for one retry-local no-thinking synthesis. The legacy 18002/18003 ports are guard-owned downstream listeners, not raw vLLM publishes.
* To change `[server]` default/chat request parallelism, per-`[[upstreams]]` `max_in_flight_requests` / `max_queued_generation_requests`, or `[guardian]` policy, edit the profile-owned source `profile/aeon-ultimate-uncensored-nvfp4/llm-guard-proxy/config.toml`, then atomically replace `/home/obj/.config/llm-guard-proxy/config.toml` (in-place `sed` is rejected). Generation limits are hot-reloadable when topology is unchanged; `systemctl --user restart llm-guard-proxy` is an optional fallback and never restarts vLLM. The Ultimate `:18010` source unit keeps a 16-sequence scheduler ceiling; Guard `:18009` AEON admits 8 active + 56 queued with body-routing 8/128. The prior K=7/`max-num-seqs 32` contract is superseded.

### llm-guard-proxy Enabled Features

The reference guard config intentionally enables the practical production
features from `llm-guard-proxy/deploy/gb10/config.toml` while keeping
chat-only mutation disabled for embedding/reranker profiles:

* **Named upstream routing**: `aeon-chat`, `qwen3-embedding-8b`, and
  `qwen3-reranker-8b` are explicit `[[upstreams]]` profiles selected by the
  request `model` field. The default and aggregate listeners still use port
  `18009`/`18005`; legacy `18002` only allows the embedding profile and legacy
  `18003` only allows the reranker profile.
* **Admission control**: body-routing is `8` in-flight and `128` queued.
  Default `:18009` AEON (`aeon-default-no-think`) is `8` in-flight and `56`
  queued. Embedding and reranker each have independent `8` in-flight and `64`
  queued limits. Full queues return HTTP `429` with `Retry-After: 10`.
* **Control-plane headroom**: `max_control_plane_in_flight_requests = 128`, so
  health/metrics/debug traffic is not starved by generation work.
* **Metadata discovery/enrichment**: upstream model metadata discovery and
  response enrichment are enabled with `input_token_safety_margin = 512`.
* **Chat hot-restart/stall protection**: AEON chat has hot-restart readiness
  probes plus upstream stall detection. Pooling profiles explicitly set
  `hot_restart.enabled = false` because the chat probe is not valid for
  embedding/reranker endpoints.
* **Chat parameter override**: AEON chat overrides requests to the service-unit
  sampling defaults (`temperature = 0.6`, `top_p = 0.95`, `top_k = 20`) and
  `max_tokens = 50000`. Embedding/reranker disable parameter override.
* **Thinking policy (default `:18009` chat)**: after the 2026-07 three-arm
  quality benchmark (arm B force_disable best/fastest), normal multi-model
  entry chat uses `mode = "force_disable"`, `force_disable = true`,
  `budget_tokens = 0`, `max_tokens = 50000`,
  `default_injection_schema = "vllm_native"`, and
  `no_thinking_marker_policy = "force"`. Embedding and reranker models still
  route on `:18009` by `model` name. Opt-in **legacy bounded** chat lives on
  forced listener `:18014` (`aeon-legacy-bounded`: `bounded_thinking` 32768,
  `respect_no_thinking_markers`, loop_guard enforce + retry ladder, and
  `bounded_answer_from_cot`). Guarded max-thinking on `:18011` uses
  `truncate_cot_then_answer` for exactly one no-thinking synthesis from
  retry-local truncated CoT; `:18015` remains raw max-thinking.
* **Shielded retry ladder**: default chat uses a single no-thinking rung.
  Legacy `:18014` and guarded `:18011` retain multi-rung ladders.
* **Loop guard**: disabled on the default `:18009` chat path (matches the
  benchmarked force_disable arm). Legacy `:18014` keeps
  `bounded_answer_from_cot`; guarded `:18011` uses
  `truncate_cot_then_answer` and never exposes captured private CoT to the
  client or a fresh request.
* **Observability**: SQLite observability, Prometheus metrics, upstream health
  probing, and debug summaries are enabled, but raw payload capture is disabled
  (`capture_raw_payloads = false`). `/debug/recent-requests` currently has no
  admin token configured; treat it as Tailscale-private metadata/debug output.
* **Evidence ledger**: evidence recording keeps metadata-only/redacted summaries
  and selected request headers (`include_raw_payloads = false`,
  `include_request_headers = true`). Captured CoT is retry-local and is not
  persisted by shadow or paired comparisons. Paired sampling remains enabled for
  successful primary requests, but raw input, output, and reasoning are disabled
  (`include_raw_input = false`, `include_raw_output = false`, and
  `include_raw_reasoning = false`). Evidence retention remains bounded at
  10 GiB/200k records; no paired raw artifacts are retained.
* **Streaming heartbeat and Cloudflare mode**: SSE heartbeats are emitted every
  15 seconds and `[cloudflare].enabled = true`.

---

## Deployment & Setup

Run these commands sequentially to deploy the stack from this repository:

### 1. Script Provisioning
```bash
# Ensure target folders exist
mkdir -p /home/obj/scripts /home/obj/.local/bin /home/obj/.config/llm-guard-proxy /home/obj/log

# Copy all scripts
cp scripts/aeon_vllm_wrapper.py /home/obj/scripts/
cp scripts/aeon_hang_guard.py /home/obj/scripts/
install -m 0755 scripts/aeon_text_stop_start.sh /home/obj/scripts/aeon_text_stop_start.sh
cp scripts/aeon_chat_ready.py /home/obj/.local/bin/
cp scripts/gb10_check_mem_available.sh /home/obj/.local/bin/
install -m 0644 scripts/gb10_bounded_process.py /home/obj/.local/bin/
cp scripts/llm_guard_proxy_publish_cgroup_registration.sh /home/obj/.local/bin/
install -m 0644 scripts/gb10_verify_vllm_no_swap_core.py /home/obj/.local/bin/gb10_verify_vllm_no_swap_core.py
install -m 0755 scripts/gb10_verify_vllm_no_swap.sh /home/obj/.local/bin/gb10_verify_vllm_no_swap.sh
install -m 0755 scripts/gb10_service_ready.sh /home/obj/.local/bin/gb10_service_ready.sh
install -m 0755 scripts/gb10_lifecycle.sh /home/obj/.local/bin/gb10_lifecycle.sh
cp scripts/sysmon.sh /home/obj/.local/bin/
install -m 0755 scripts/freeze-blackbox.py /home/obj/.local/bin/freeze-blackbox.py
install -m 0755 scripts/vllm_perf_monitor.py /home/obj/.local/bin/vllm_perf_monitor.py

# Make executable
chmod +x /home/obj/scripts/*.sh
chmod +x /home/obj/.local/bin/aeon_chat_ready.py \
  /home/obj/.local/bin/gb10_check_mem_available.sh \
  /home/obj/.local/bin/llm_guard_proxy_publish_cgroup_registration.sh \
  /home/obj/.local/bin/sysmon.sh
```

### 2. Configuration Setup
```bash
# Copy llm-guard-proxy config
cp profile/aeon-ultimate-uncensored-nvfp4/llm-guard-proxy/config.toml /home/obj/.config/llm-guard-proxy/config.toml
# This same config owns the integrated guardian policy.
```

### 3. Build llm-guard-proxy
```bash
# Build/update the reviewed main branch with mise's cargo-Git backend.
mise use -g 'cargo:https://github.com/RyderFreeman4Logos/llm-guard-proxy[crate=llm-guard-proxy,features=guard]@branch:main'
install -Dm755 "$(mise which llm-guard-proxy)" /home/obj/.local/bin/llm-guard-proxy
```

The explicit crate and `guard` feature select the production binary. The user
unit keeps its stable `/home/obj/.local/bin/llm-guard-proxy` entrypoint.

### 4. Verify the integrated guardian profile

The proxy config must enable only `aeon-text` with `mem_threshold_gib = 5`,
`kill_action = "cgroup-kill"`, `poll_interval_secs = 3`, and
`registration_file = "text-cgroup.v1"`. The guardian is built into the proxy;
there is no separate guardian binary or service to install.

### 4b. Admit the Ultimate derived local image

The canonical Ultimate unit pins host-local image ID
`sha256:0652d5b5641f673c43455523ceb981e8ddd4df04ad862ad86edb0d59a517672e`.
A fresh Docker host cannot pull a bare local ID. Before installing or
starting that unit, admit the image from this repository's exact context:

```bash
python3 scripts/gb10_prepare_aeon_ultimate_image.py --build --iidfile /tmp/aeon-ultimate.iid
# or, if a verified artifact already exists:
# python3 scripts/gb10_prepare_aeon_ultimate_image.py --load /path/to/verified.tar --iidfile /tmp/aeon-ultimate.iid
```

The helper uses `profile/aeon-ultimate-uncensored-nvfp4/image` as the
build context, `--network=none --pull=false`, writes `--iidfile`, and
fail-closed compares that ID to the configured override. Rebuild image IDs
are not assumed deterministic: if the iidfile does not match the configured
override, `docker load` a previously verified artifact (`--load`) instead of
starting the unit. A non-activating identity discovery build may pass
`--build --discover` to record a new iidfile without comparing it to the
current override; that does not admit or start the unit. Optional
`ultimate_base_repository_digest` / `ultimate_base_arm64_digest` in
`config/aeon-vllm-release.json` name an Ultimate-only Dockerfile base; when
absent, the generator falls back to the fleet pin. A declared base that does
not match the live derived image ID is rejected.

### 5. Systemd User Services Installation
```bash
# Create user-level systemd directory if missing
mkdir -p /home/obj/.config/systemd/user/

# Install tracked services.
install -m 0644 profile/llm-guard-proxy/llm-guard-proxy.service \
  profile/querit-4b-reranker/vllm-querit-4b-reranker.service \
  profile/sysmon/sysmon.service \
  profile/freeze-blackbox/freeze-blackbox.service \
  profile/vllm-perf-monitor/vllm-perf-monitor.service \
  profile/aeon-ultimate-uncensored-nvfp4/vllm-aeon-ultimate-uncensored-nvfp4.service \
  profile/qwen3-embedding-8b/vllm-embedding.service \
  profile/qwen3-reranker-8b/vllm-qwen3-reranker-8b.service \
  /home/obj/.config/systemd/user/

# Install the Ultimate env. Do not point active.env here; that symlink is only
# for the explicit non-default 27B DFlash fallback below.
install -d -m 0755 /home/obj/.config/gb10/aeon-dflash-profiles
install -m 0644 config/aeon-dflash-profiles/aeon-ultimate-uncensored-nvfp4.env \
  /home/obj/.config/gb10/aeon-dflash-profiles/

# Reload systemd daemon
systemctl --user daemon-reload
```

### 6. Enable and Start Services
```bash
systemctl --user enable --now sysmon.service
# freeze-blackbox is WantedBy=default.target and After=basic.target.
# Do not add After=default.target: that waits for model TimeoutStartSec.
systemctl --user enable --now freeze-blackbox.service
systemctl --user enable --now vllm-perf-monitor.service

# Start model services and the proxy independently. Authorized restart
# order is embedding → reranker → text.
systemctl --user enable --now vllm-embedding.service
systemctl --user disable --now vllm-qwen3-reranker-8b.service
systemctl --user enable --now vllm-querit-4b-reranker.service
systemctl --user enable --now vllm-aeon-ultimate-uncensored-nvfp4.service
systemctl --user enable --now llm-guard-proxy.service
# Optional read-only dashboard (does not start/stop models):
# bash scripts/sparkdash_install.sh && systemctl --user enable --now sparkdash.service
```

### Model lifecycle audit and investigation lock

For an already-running model service, do **not** call `systemctl --user stop`,
`restart`, or a stack-cycle helper directly. Use the installed
`/home/obj/.local/bin/gb10_lifecycle.sh` wrapper for every manual model
stop/start. It accepts only the tracked AEON, embedding, and reranker units,
requires a content-free `--actor` and `--reason` token, serializes operations,
and writes owner-only records to the fixed production path
`/home/obj/.local/state/gb10-lifecycle/lifecycle-audit.log`. Every record
contains UTC and monotonic timestamps, UID, PID, a bounded caller chain, event, actor, reason, and
outcome. Lifecycle request/result records also contain action and unit; failed
results and failed investigation closes include `exit_status`, and blocked
requests identify the active investigation. The accepted request is written
before `systemctl` executes. A successful start result is `submitted`: it means
`systemctl --user start --no-block` accepted the submission, not that the unit
is ready. Before each submission, the wrapper resets the unit's failed state
inside its lifecycle lock; that reset is audited and any reset failure is
propagated. The calling helpers retain their existing readiness deadlines.

Before a benchmark investigation or other evidence-preserving diagnosis, create
the durable marker first:

```bash
/home/obj/.local/bin/gb10_lifecycle.sh investigation-begin \
  --actor benchmark-forensics --reason incident-26
```

While that investigation marker exists, the wrapper rejects **both** model stops
and starts, including the Guard-configured AEON local-recovery helper. End the
investigation explicitly only after recording the conclusion/authorization; do
not delete the marker by hand:

```bash
/home/obj/.local/bin/gb10_lifecycle.sh investigation-end \
  --actor benchmark-forensics --reason evidence-captured
```

The durable investigation-end `requested` event records authorization and
intent before marker removal; it is not a claim that removal completed. A
successful command and the marker's absence are the close outcome. If the
pre-removal audit or the removal itself fails, the marker remains.

An authorized maintenance cycle must use two separately auditable operations;
`restart` is deliberately rejected:

```bash
/home/obj/.local/bin/gb10_lifecycle.sh stop \
  --unit vllm-aeon-ultimate-uncensored-nvfp4.service \
  --actor maintenance-agent --reason approved-maintenance
/home/obj/.local/bin/gb10_lifecycle.sh start \
  --unit vllm-aeon-ultimate-uncensored-nvfp4.service \
  --actor maintenance-agent --reason approved-maintenance
```

The stop and start are intentionally independent audited commands. If an
investigation marker is created between them, start fails closed and the service
remains stopped. This preserves evidence intentionally; do not add an unbounded
cross-process transaction or lock protocol around the pair. Investigation-begin
gates future submissions only; it does not guarantee lifecycle quiescence for an
in-flight start job already submitted with `--no-block`.

`aeon_text_stop_start.sh` routes its AEON stop/start calls through this wrapper.
The independently locked, no-argument embedding activation transaction retains
its own durable receipts; do not replace that transaction with manual lifecycle
commands. `gb10_restart_text_safe.sh` is legacy-27B-fallback-only and is not on
the current install path.

### Generation-bound vLLM no-swap authority

The AEON-based Querit production owner and Qwen reranker fallback must omit
`--swap-space`: the pinned AEON vLLM fork does not support that upstream
option. Every tracked vLLM backend must contain Docker `--memory-swappiness 0`
and use equal Docker `--memory` / `--memory-swap` values. The Querit systemd
parent also retains `MemorySwapMax=0`. Those source-level controls are intent,
not runtime proof.
The public `gb10_verify_vllm_no_swap.sh` wrapper
opens its fixed non-executable `gb10_verify_vllm_no_swap_core.py` companion with
`O_NOFOLLOW`, verifies owner/link/mode/identity and its embedded SHA-256, then
executes the exact bytes read from that descriptor. The verifier accepts the
tracked unit plus the exact container name and binds the full CID, PID, Docker
`StartedAt`, `/proc/<pid>/stat` starttime, the single canonical unified
`/proc/<pid>/cgroup` path ending in `docker-<full-cid>.scope`, the cgroup
directory device/inode, and authoritative `cgroup.events` population. It then
requires the exact expected `HostConfig.Memory`, `MemorySwap == Memory`, exact
unit/container process argv identity, `memory.max`, `memory.swap.max == 0`, and
activation-time `memory.swap.current == 0`, and rejects any identity change on
re-read.
Before that strict verification and before readiness, each tracked vLLM unit
invokes the same authority with `--bind-runtime-swap-max`. This mode first proves
the already-zero kernel state, then binds the owner-only private cidfile's exact
full ID and container name to the live PID, `/proc` path, and Docker scope. Only
then does it run `systemctl --user set-property --runtime
docker-<full-id>.scope MemorySwapMax=0` and require both manager-property and
kernel read-back against the unchanged generation. It never repairs an already
nonzero or unlimited kernel state. The runtime property makes a later
`daemon-reload` replay zero instead of Docker's transient scope reverting to
`infinity`. `systemctl --user show ... ControlGroup` remains only a cross-check;
neither it, the runtime property, nor a parent-service `MemorySwapMax=0`
substitutes for Docker-generation attribution and the following strict verifier.

Verifier and cleanup calls in production units run through fixed absolute tools
under `env -i` with the fixed rootless socket. The explicit `--test-only` seam is
not present in units. `ExecStartPre`, `ExecStop`, and `ExecStopPost` invoke the
fixed `gb10_verify_vllm_no_swap.sh --cleanup` authority. Each unit uses a private
cidfile, and cleanup validates full CID plus exact name-to-ID before stop/remove;
malformed, stale, or replacement identity fails closed. Install the digest-bound
pair source-identically before units, core `0644` before wrapper `0755`: the
Querit deployment owner includes both in its fixed transactional file bundle,
and the embedding activator snapshots prior absence/bytes/mode for both,
publishes core before wrapper, re-attests both authorities, and restores both
exactly on rollback.

Memory recovery is integrated, source-first, and text-only. The text unit's
post-start publisher validates the immutable Docker CID and exact rootless
`app.slice` scope, then atomically publishes owner-only `text-cgroup.v1`.
`llm-guard-proxy` periodically replaces its pre-opened descriptors when that
registration changes. It releases its touched reserve and writes directly to
`cgroup.kill` below 5 GiB `MemAvailable`; no Docker/systemd subprocess is needed
on the emergency path.

The text unit uses `app.slice` and `Restart=always`. It has no
`Requires=`/`Wants=` edge to embedding. Both rerankers have no `Requires=`,
`BindsTo=`, `PartOf=`, or text-readiness gate, while Guard has ordering only.
Embedding and reranker are never guardian targets. `sysmon.service` remains
observer-only and must never stop, kill, or restart a model.

For updates on an already-running GB10, the embedding 32K profile is a
source-first **single-unit** transaction. Never use the general stack installation
commands above for this change, never copy/sync unrelated branch files, and
never stop, start, or restart text, either reranker, or the proxy. Run only the
reviewed no-argument production entry point from the repository root in an
approved maintenance window:

```bash
scripts/gb10_activate_embedding_profile.sh
```

Do not create loose pre-state files or manually copy, reload, restart, curl, or
invoke an alternate verifier. The locked activator owns the private durable
snapshot: exact prior unit bytes/mode or explicit absence, stable embedding
systemd generation, stable text/reranker generations, and fixed outputs from
both aliases. It rejects canonical source mutation, installs atomically,
daemon-reloads, and restarts only `vllm-embedding.service`. Readiness requires a
new `InvocationID`, PID, and monotonic start generation before the activator
invokes the canonical strict verifier with its transaction evidence.

Commit requires the exact effective unit and Docker argv for 32,768 tokens,
4,800 MiB KV, equal 128 GiB Docker memory/swap caps, and the generation-bound
no-swap proof above without imposing the obsolete 20 GiB service budget; a PID
in the exact current cgroup/container generation; all intended finite engine-process metrics; at
least 32,768 startup KV tokens; exact aliases; finite nonzero 4,096-dimensional
vectors; `0.99999` repeat/alias fixture stability; unchanged fixture-neighbor
ordering; and unchanged text/reranker generations. These are fixture invariants,
not a claim of general embedding quality. The profile remains projected, not
production-verified, until the private activation transaction is durably
`committed`.

`HUP`, `INT`, `TERM`, exceptions, timeouts, stale pre-commit transactions, and
receipt failures restore exact prior unit state, reload, and restart only
embedding. Activation requires the embedding service to be active/running;
rollback proves a fresh stable restored generation/readiness and unchanged
neighbors. `rollback_failed` remains private and resumable; the next lock holder
recovers it before any source preflight. A durable `committed` phase is
authoritative and is never rolled back; an activation receipt explicitly
requires that phase and is not a commit claim by itself. Evidence is owner-only under
`$HOME/.local/state/gb10-embedding-activation/`. Never recover by cycling the
stack or replaying copy/reload/restart fragments.

### 27B DFlash fallback

The old 27B DFlash unit is an explicit non-default fallback, not the live
`:18010` owner. Do not enable it on a fresh install. Only after Ultimate is
stopped, install its unit, HiKV `active.env`, and alias:

```bash
install -m 0644 profile/qwen3.6-27b-decensor-by-aeon/vllm-aeon-27b-dflash.service \
  /home/obj/.config/systemd/user/
install -m 0644 config/aeon-dflash-profiles/baseline.env config/aeon-dflash-profiles/hikv.env \
  /home/obj/.config/gb10/aeon-dflash-profiles/
ln -sfn hikv.env /home/obj/.config/gb10/aeon-dflash-profiles/active.env.new
mv -Tf /home/obj/.config/gb10/aeon-dflash-profiles/active.env.new /home/obj/.config/gb10/aeon-dflash-profiles/active.env
ln -sfn vllm-aeon-27b-dflash.service /home/obj/.config/systemd/user/vllm-aeon-27b-dflash-hikv.service
systemctl --user daemon-reload
# To select baseline for a future authorized stop/start, atomically repoint
# active.env to baseline.env; keep the canonical systemd unit enabled.
systemctl --user enable --now vllm-aeon-27b-dflash.service
```

---

## Operational Monitoring & Verification

### Check Services Health & Processes
```bash
# List all running user systemd services
systemctl --user list-units --type=service --state=running

# Check detailed status of core services
systemctl --user status vllm-embedding vllm-aeon-ultimate-uncensored-nvfp4 vllm-querit-4b-reranker \
  llm-guard-proxy sysmon
```

### Retrieve System Resource Log (sysmon output)
```bash
# View the last 20 target-interval samples and their measured cadence
tail -n 20 ~/log/sysmon_$(date +%Y-%m-%d).csv
```

The production unit uses `UnsetEnvironment=` for every `SYSMON_*` fixture
selector and invokes the script without arguments, which hard-binds real `/proc`,
the real clock, and `~/log`. `--test-only` is solely for hermetic source tests;
bounded boot-ID/PSI readers degrade non-regular, symlinked, oversized,
nonterminated, duplicate, missing, or malformed input to `N/A`.

`vllm-perf-monitor.service` appends one row every 30 seconds to
`~/log/vllm_perf_YYYY-MM-DD.csv`. It polls the raw engine publishes
(`:18012` embedding, `:18010` AEON, `:18013` Querit), not the Guard
listeners. An unreachable endpoint records `up=0` and an error class
(`closed`, `refused`, `timeout`, `http_<code>`) with blank workload fields.
Age and total-byte retention never delete the current day's file.

### View Live Service logs
```bash
# View last 50 log lines for chat service
journalctl --user -u vllm-aeon-ultimate-uncensored-nvfp4.service -n 50 --no-pager

# View last 50 log lines for proxy wrapper
journalctl --user -u llm-guard-proxy.service -n 50 --no-pager
```

### Test API Endpoints
```bash
# Test Embedding Endpoint via llm-guard-proxy
curl -s -X POST http://100.105.4.92:18009/v1/embeddings \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen3-embedding-8b","input":"hello"}'

# Test Chat via llm-guard-proxy
curl -s -X POST http://100.105.4.92:18009/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "aeon-ultimate", "messages": [{"role": "user", "content": "你好"}]}'

# The shielded chat retry ladder intentionally starts with max-thinking. A
# trivial probe such as "Say OK" may return content like "\n\nOK" plus
# `reasoning_content`; this is the model/parser's final-answer separator, not a
# failed health check.

# Test explicit no-thinking passthrough. This should return a final answer
# without `reasoning_content`; guard debug metadata should show
# thinking_rewrite_reason=caller_no_thinking_marker_passthrough.
curl -s -X POST http://100.105.4.92:18009/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"aeon-ultimate","messages":[{"role":"user","content":"只输出 OK 两个字。"}],"chat_template_kwargs":{"enable_thinking":false},"max_tokens":16}'

# Test Reranker Endpoint via llm-guard-proxy
curl -s -X POST http://100.105.4.92:18009/v1/rerank \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen3-reranker-8b","query":"hello","documents":["hello world","goodbye"]}'
```

### Hot-reload Guard generation limits

To tune throughput versus single-stream latency, edit the profile-owned source
and atomically replace `/home/obj/.config/llm-guard-proxy/config.toml`
(in-place `sed` is rejected). Generation limits hot-reload when topology is
unchanged. Restarting Guard is an optional fallback; never restart vLLM for
this change.

```toml
# :18009 AEON path (aeon-default-no-think)
max_in_flight_requests = 8
max_queued_generation_requests = 56
```

---

## Troubleshooting & Recovery

### 0. Historical v0.25.1 FlashInfer JIT Compilation (not v0.27.1-slim guidance)

The historical v0.25.1 image (`sha256:c15e2c4b...`) used FlashInfer 0.6.13 which required JIT
compilation of 30+ CUTLASS FP4 GEMM kernels on first startup. Without `MAX_JOBS=1`,
ninja compiles in parallel → multiple nvcc/cc1plus procs exhaust UMA → kernel OOM
→ `ninja: build stopped` → `RuntimeError` exit 1.

**This was the #1 cause of text startup failures on v0.25.x; it is historical
evidence, not a v0.27.1-slim readiness diagnosis.**

The tracked text units retain `MAX_JOBS=1` + `CMAKE_BUILD_PARALLEL_LEVEL=1` to
serialize compilation. The container itself is ephemeral (`--rm`), but both text
units bind-mount a host compile cache at
`/home/obj/.cache/vllm-compile/aeon-qwen36-v0290-2421bb` into
`/var/cache/vllm/aeon-qwen36-v0290`, so host-side JIT/compile artifacts persist
across container recycles. Retained v0.27.1 and v0.26.0 rollback cache namespaces
listed in the current reference runtime above remain immutable history.
This retained v0.25.1 observation does not establish v0.27.1-slim's HIGH-KV
compilation/profiling latency. The integrated guardian remains active and enforces
the configured 5 GiB `MemAvailable` threshold during startup; serialized
compilation is pressure reduction, not an exemption from that guard.

### 1. CUDA Hang or Service Crash
If `vllm-aeon-ultimate-uncensored-nvfp4.service` hangs or refuses to respond, preserve
content-free evidence first. After explicit authorization, temporarily stop Guard
so its local-recovery helper cannot race the recycle. Do **not** disable Guard,
and do **not** begin or end an investigation lock for this recovery. Recycle the
canonical Ultimate unit through the audited lifecycle, then start Guard:
```bash
systemctl --user stop llm-guard-proxy.service
/home/obj/.local/bin/gb10_lifecycle.sh stop \
  --unit vllm-aeon-ultimate-uncensored-nvfp4.service \
  --actor recovery-operator --reason authorized-hang-recovery
/home/obj/.local/bin/gb10_lifecycle.sh start \
  --unit vllm-aeon-ultimate-uncensored-nvfp4.service \
  --actor recovery-operator --reason authorized-hang-recovery
systemctl --user start llm-guard-proxy.service
```
Do not use `systemctl restart`.

### 2. Generation-bound cleanup failures

Do not bypass the unit with direct Docker stop, kill, or remove commands.
`ExecStartPre`, `ExecStop`, and `ExecStopPost` all route through the fixed
`gb10_verify_vllm_no_swap.sh --cleanup` authority, which validates the private
cidfile's full CID and exact name-to-ID binding before bounded stop/remove. If it
fails closed, preserve the evidence and inspect the unit journal rather than
removing a possibly replacement container:
```bash
systemctl --user status vllm-aeon-ultimate-uncensored-nvfp4.service --no-pager
journalctl --user -u vllm-aeon-ultimate-uncensored-nvfp4.service -n 100 --no-pager
```

### 3. OOM / Swap Critical
If the swap observer alerts, inspect its evidence and the integrated guardian
messages in the proxy journal. The observer does not mutate service or container
state, while only the integrated text guardian owns emergency recovery:
```bash
journalctl --user -u llm-guard-proxy.service -n 100 --no-pager

# Check memory allocation
free -h

# Check which processes are consuming top swap/RSS
tail -n 10 ~/log/sysmon_$(date +%Y-%m-%d).csv | awk -F, '{print "Time: "$1" | Top Swap PID: "$38" ("$40"MB)"}'
```
