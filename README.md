# GB10 AI Service Stack (DGX Spark OEM)

## Active text service on GB10

The [AEON4 profile](profile/aeon4-35b-a3b-liberated-nvfp4/README.md) is active.
Use Guard on port 18009 with `qwen-27b-latest` for the enforced xhigh
preset or `qwen-27b-latest-raw` for custom sampling. Both use the bridge on
18010 and the same AEON4 engine on loopback port 30001. The extended
request deadline is keyed to the compatibility aliases. The checkpoint
name has a shorter deadline at Guard.

Keep eight active slots in the shared bridge. On AEON4, count the measured
input and up to 65,536 initial output tokens plus block padding. Validate
queueing with synthetic clients and preserve the full generation limits.
Use the profile's paged admission probe only on a drained staging service.

The [Shared DFlash2 rollout](profile/aeon4-35b-a3b-liberated-nvfp4/README.md#shared-dflash2-on-035)
starts from the 96 MTP-1 release. Use the 97 pair for the author’s dynamic
draft schedule and a 524,288-token window. The optional 98 pair extends
a verified 97 installation to 1,048,576. Engine sequence capacity and
public reservation limits are separate. Keep public xhigh and Raw names
and use the live catalog for window sizing. The [99 overlay](profile/aeon4-35b-a3b-liberated-nvfp4/README.md#shared-1m-with-a-4-gib-guardian-threshold)
adds a host-specific 4 GiB Guardian policy and a 16,384-token initial
decode reservation for multiple long inputs.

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

For the Qwen4 seat follow the [profile](profile/qwen4-35b-a3b-unbound-nvfp4/README.md) and its Guard
configuration. The AEON instructions below describe earlier deployments.
Keep the Qwen4 tokenizer and the single 30001 engine behind the 18010 bridge.
Verify all public aliases through Guard, including `qwen-27b-latest` and
`qwen-27b-latest-raw`. Keep regular and experimental requests under one KV
limit. Check live request drain, thermal telemetry, the text-only rollback
pair and both pooling services before changing any unit. Verify with synthetic
input only. Never run the TensorFold migration script against a live Qwen4
seat.


This repository contains the complete configuration, scripts, and systemd user services for deploying and maintaining the core AI inference service stack on a **DGX Spark** (or similar GB10-based OEM server). Its goal is to let an agent with GB10 operator access (`rootless-docker` plus `systemctl --user`) reproduce the same service layout used on the reference GB10 host.

The stack consists of **5 main services** (3 model endpoints, 1 loop/shielding proxy wrapper, and 1 system monitor). Host memory protection is integrated into `llm-guard-proxy`.

---

## Architecture Overview

```mermaid
graph TD
    Client[Client Requests] -->|Ports 18009/18005/18002/18003| Proxy[llm-guard-proxy]
    Proxy -->|Port 18010| AEON[vLLM AEON-7 27B Chat]
    Proxy -->|Port 18012| Embed[vLLM Qwen3-Embedding-8B]
    Proxy -->|Port 18013| Rerank[Querit-4B Reranker]

    subgraph Monitoring & Health
        Sysmon[sysmon.sh] -->|Logs target-interval stats + observed cadence| CSV[(~/log/sysmon_*.csv)]
        Proxy -->|Integrated guardian: pre-opened cgroup.kill FD| TextRecovery[Text-only Recovery]
    end
```

### The 5 Core Services
1. **vllm-aeon-27b-dflash.service**
   Serves the uncensored chat model (`aeon-ultimate`) utilizing the `DFlash` speculative decoding draft model. This is run inside the pinned AEON v0.29.0-omni GB10 Docker image for long-context processing up to 256k tokens, with FP8 KV cache and DFlash `TRITON_ATTN` enabled.
2. **vllm-embedding.service**
   Serves BF16 `Qwen/Qwen3-Embedding-8B` with its full 4,096-dimensional output. This is the reliability-critical baseline service. The tracked source profile contracts for 32,768 tokens and 4,800 MiB explicit KV while preserving 8,192 batched tokens, 64 sequences, aliases, and quality semantics. It requests an equal 24g Docker memory/swap envelope (the 5 GiB OS pad lives outside every `--memory`), with the 32,768/4,800M quality contract unchanged. Before readiness, its verifier binds the full Docker ID, PID, Docker `StartedAt`, `/proc` PID starttime and canonical Docker scope, scope inode, and `cgroup.events` population, then proves `HostConfig.MemorySwap == HostConfig.Memory`, `memory.swap.max == 0`, and `memory.swap.current == 0` on that unchanged generation. Its raw backend listens only on port `18012`; clients should use `llm-guard-proxy` on port `18009` or the guard-owned legacy listener `18002` with model `qwen3-embedding-8b`.
3. **vllm-querit-4b-reranker.service**
   The single canonical production owner for `Querit/Querit-4B` is a BF16 vLLM pooling reranker with the legacy compatibility aliases `qwen3-reranker-8b` and `Qwen/Qwen3-Reranker-8B` (both run Querit weights, not Qwen reranker weights), a 32,768-token context, 4,800 MiB KV cache, and equal 18 GiB Docker memory/swap caps. Its raw backend listens on `18013` with the live-proven AEON scheduler profile (`--max-num-batched-tokens 16384` and `--max-num-seqs 32`). Every startup first binds the exact Docker generation, then runs the unit-owned strict no-swap verifier, and finally completes the bounded rerank-readiness probe; the verifier does not query the still-starting `Type=simple` service's active state. Clients should use Guard on `18009` or the restricted listener `18003`. `vllm-qwen3-reranker-8b.service` remains a disabled fallback only. Public `/v1/rerank` and `/v1/score` return Querit classifier `p1 = sigmoid(z1-z0) = (1 + publisher_score)/2` in `[0,1]`, using the official Query/Content input and terminal `[CLS]`. This is the two-class head probability, not empirical relevance calibration or Qwen yes/no probability; do not reuse Qwen thresholds. Prefer `Querit/Querit-4B` through Guard and `gb10/Querit/Querit-4B` through Bifrost. See [the score contract](docs/querit-score-contract.md).
4. **llm-guard-proxy.service**
   A Rust-based shielding gateway proxy ([llm-guard-proxy](https://github.com/RyderFreeman4Logos/llm-guard-proxy)) sitting in front of the chat, embedding, and reranker endpoints. It routes requests by `model` to named upstream profiles, manages request queues, retries, stalls, and loop guards to protect backends from runaway generations. It owns the stable entrypoint `18009`, aggregate listener `18005`, and legacy restricted listeners `18002`/`18003`; raw vLLM backends stay on `18010`/`18012`/`18013`. It is also the runtime control plane for request concurrency and the sole automatic low-memory recovery actor. To tune limits or the `[guardian]` policy, edit the profile-owned source `profile/aeon-ultimate-uncensored-nvfp4/llm-guard-proxy/config.toml`, then atomically replace `/home/obj/.config/llm-guard-proxy/config.toml` (in-place `sed` is rejected). Generation limits hot-reload when topology is unchanged; restarting Guard is an optional fallback. Never restart vLLM for this knob.

   Queueing belongs primarily in Guard, not in an unbounded raw model adapter. The reference profile permits eight concurrent body-routing reads and queues 128 requests before model routing; after routing it allows 8 active + 56 queued AEON requests, 8 + 64 embedding requests, and 8 + 64 Querit requests. Queued requests may wait up to 30 minutes. Only the 128-slot body-routing wait is pre-body and cheap; profile queues retain request bodies, so Guard caps every request at 4 MiB. The worst-case 233 body residencies use a documented 384 MiB baseline plus 1.5× body-overhead budget (1,782 MiB), below `MemoryHigh=1792M` and `MemoryMax=2G`. Querit vLLM uses the live-proven AEON scheduler ceilings (`--max-num-batched-tokens 16384`, `--max-num-seqs 32`), while Guard's lower profile limit controls actual production concurrency and is hot-reloadable when topology is unchanged. The Ultimate `:18010` source unit keeps a 16-sequence scheduler ceiling (Dynamic DFlash2 K=10 lattice). The prior K=7/`max-num-seqs 32` contract is superseded.

   The reference config enables the production guard features that are useful on
   GB10: explicit named upstream profiles, bounded generation queues with HTTP
   `429`/`Retry-After`, model metadata enrichment, AEON chat hot-restart probes,
   stall detection, request parameter overrides for the AEON service-unit
   sampling defaults (`temperature=0.6`, `top_p=0.95`, `top_k=20`,
   `max_tokens=50000`), metrics, debug summaries, SQLite observability,
   metadata-only/redacted evidence logging, SSE heartbeats, and
   Cloudflare-friendly streaming. Default multi-model chat on `:18009` is
   **force_disable** (no thinking, single-rung ladder, loop_guard off) after the
   2026-07 three-arm quality benchmark; embedding/reranker models still route on
   the same port by `model`. Opt-in legacy **bounded** chat on `:18014` keeps
   `bounded_answer_from_cot`, a 32768 budget, and its multi-rung ladder. Guarded
   max-thinking on `:18011` uses `truncate_cot_then_answer` for exactly one
   no-thinking synthesis from retry-local truncated CoT; `:18015` remains raw.

   Captured private CoT stays retry-local and is never persisted. Evidence keeps
   metadata-only/redacted summaries and selected request headers. Every raw
   capture flag is false: `capture_raw_payloads = false`,
   `include_raw_payloads = false`, `include_raw_input = false`,
   `include_raw_output = false`, and `include_raw_reasoning = false`.

   Embedding and reranker profiles explicitly disable chat-only hot-restart
   probes, thinking rewrites, and parameter overrides.
5. **sysmon.service**
   A lightweight observer-only system monitor targeting a one-second interval,
   recording system load, exact Linux `MemAvailable`, temperatures, GPU metrics,
   disk I/O rates, swap-in/out, top process RSS/swap memory, and observed cadence.
   CSV v6 preserves every v5 column and appends content-free `boot_id`,
   `memory_some_avg10`, `memory_full_avg10`, `io_full_avg10`, and
   `cpu_some_avg10`. A 2–3 second loop overrun is recorded as such; the service
   does not claim a guaranteed 1 Hz sampling rate and performs no recovery action.
   Production rejects inherited `SYSMON_*` fixture selectors and uses real
   `/proc`, the real clock, and `~/log`. Only hermetic tests invoke `--test-only`;
   boot-ID and PSI inputs are byte-bounded regular files, with hostile input
   recorded as `N/A`. Install `sysmon_csv_writer.py` beside `sysmon.sh`.
   CSV writes use a finite kernel pipe and atomic nonblocking rows (at most
   4096 bytes). A full pipe, dead writer, or invalid sink fails the observer
   with a content-free error; systemd retains its existing restart policy.
   The writer syncs the first new-file row, then every 60 monotonic seconds,
   on daily rotation and graceful exit. Shutdown drains for at most 2 seconds,
   then uses a generation-checked pidfd kill and a 1-second exit confirmation.
   A failed drain explicitly means queued samples may be lost. Successful
   enqueue is not proof of persistence; a forced reboot may lose the unsynced
   tail. This is observer hardening, not proof of a historical freeze cause,
   Mode-1 recovery, or a guarantee against stalled kernel I/O.
6. **freeze-blackbox.service**
   Observer-only 1-second `fsync` of `MemAvailable`, PSI, `boot_id`, and
   monotonic time to `~/log/freeze-blackbox/`. It is `WantedBy=default.target`
   but `After=basic.target` only, so model startup cannot delay it.
   A separate child writes `slow_*.csv` about every 10 seconds (GPU, thermal
   zone 0, no-auth model gauges, D-state names). A hung child is killed and
   is not allowed to stall the heartbeat. Slow files older than 21 days are
   removed; daily `blackbox_*.csv` history is not. Kernel panic and GPU Xid
   remain unreadable without root. `vllm_perf_*.csv` staying up with blank
   workload columns is a separate gap, not evidence this log is complete.

### Text engine heat mitigation on the GB10

The optional `gb10-thermal.service` reads TSOC and TGPU directly from ACPI.
When both readings stay at or above 88°C for two seconds, the monitor
temporarily paces the text container. It samples about once per second and
checks the container ID, name, PID and rootless Docker scope. It verifies the
TensorFold executable or the Qwen4 profile label and vLLM launch arguments.
It only changes an unlimited `cpu.max` with a 100 ms period.
The temporary budget is 20 ms of CPU time per 100 ms across the whole
container. This slows work submitted by the CPU. GPU kernels already in
flight may keep running. Text latency may rise while pacing is active.

On the Shared GB10, install the optional
`profile/gb10-thermal/90-shared.conf` under
`~/.config/systemd/user/gb10-thermal.service.d/` with the matching updated
script. Reload the user manager and restart only the thermal unit while
the text container is idle. The `--shared` option samples every 0.5 seconds
and starts pacing on the first pair of readings at or above 83°C. It
restores after six readings at or below 79°C, a missing sensor or 20 seconds.
The original per-request thermal cutoffs still apply. Remove the drop-in,
reload and restart the monitor to restore the normal policy.

The default returns after three readings with both sensors at or below
82°C, after 20 seconds, or on loss of a sensor. Sustained heat can trigger
another interval. These thresholds are local policy. Neither the policy nor
a thermal slowdown event establishes the cause of a host outage. The service
does not change GPU firmware, restart containers, or alter the model settings.

For either rootless text engine, run as the service owner from the
repository root. The read-only check requires the running text container.

```sh
python3 -I scripts/gb10_thermal.py --check
install -m 0750 scripts/gb10_thermal.py ~/.local/bin/gb10_thermal.py
install -m 0640 profile/gb10-thermal/gb10-thermal.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gb10-thermal.service
```

To roll back, run `systemctl --user disable --now gb10-thermal.service` and
repeat the read-only check. The stop handler restores only the recorded
scope if its temporary setting still matches. Inspect activation and cleanup
with `journalctl --user -u gb10-thermal.service`.

The separate sysmon observer now filters the streaming GPU data by source
timestamp, draining up to 32 lines per sample. If no valid sample from the
current or previous UTC second is available it records `N/A`. For timing
analysis also check the sampling duration and the independent freeze log.

### Integrated Guardian
`llm-guard-proxy` owns the only automatic low-memory recovery path. The GB10
base profile samples `MemAvailable` every three seconds and sheds only the registered
`aeon-text` Docker cgroup at or below 5 GiB. The 99 overlay specifically requires a
verified 4 GiB threshold. The base 5 GiB threshold is intentionally
earlier than the retired 2 GiB policy because the 2026-07-16 incident included
a 7.4 GiB allocation spike. The emergency path releases a touched 64 MiB reserve
before writing directly to a pre-opened `cgroup.kill` descriptor; it does not
invoke Docker or systemd under pressure. Embedding and reranker remain outside
the target set. `sysmon.service` remains the observer-only host monitor.
Optional loopback dashboard: `sparkdash.service` on `127.0.0.1:20080`
(`docs/deployment/sparkdash.md`); it does not restart models.

This service repository intentionally ships no standalone memory-guardian
Cargo workspace, binary, config, or unit. The external `llm-guard-proxy`
checkout owns the integrated guardian implementation and build. The retained
`%t/gb10-memory-guardian` name is only the runtime registration directory
shared by the proxy and text unit.

### Reference Production Profile (source updated 2026-09-14)

The tracked source selects this friendly release and immutable repository digest
for central AEON-backed units (embedding, Querit, and other fleet peers).
The Ultimate :18010 owner uses an explicit derived local image ID override. The running containers remain on their prior image
until a separately authorized deployment changes them.

```text
friendly tag: ghcr.io/aeon-7/aeon-vllm-ultimate:2026-09-11-v0.29.0-omni
repository digest: sha256:2421bb1228a85370c1c50adb31f605c4361acf4d48d65282fcb919e74f34fae7
ultimate override: sha256:0652d5b5641f673c43455523ceb981e8ddd4df04ad862ad86edb0d59a517672e
rollback/superseded: 2026-08-24-v0.27.1-omni @ sha256:e62ac10d744ed7c8f3dd4d5631be0f7615870a88c327db9c1d382a27b36a61ee; 2026-08-17-v0.27.1-slim @ sha256:2fb855ffd6fbf4330cf9f4653c09d3e6584d197acba8e9e93a032da36bb4559f
runtime version: v0.29.0-omni
```

The official package tag above resolves to the immutable OCI index digest shown
above and selects the Linux ARM64 manifest
`sha256:1cc0e0921ebf535db40f42e9d0cdf5ac0f94e5e01ac359216b8a51b79811a336`.
Optional `ultimate_base_repository_digest` / `ultimate_base_arm64_digest` may
name an Ultimate-only build base later; when omitted, derived builds keep the
fleet pin and do not move embedding/reranker images.
The release name declares vLLM v0.29.0-omni; source pinning does not establish
model readiness or feature compatibility. Historical prior-generation claims
and deployment evidence remain in their dated research records.

For the next release, edit only `config/aeon-vllm-release.json`, then run
`python3 scripts/update_aeon_vllm_release.py`; it regenerates every literal
unit/contract pin and the embedding activation authority-hash chain.

Capacity contracts and evidence:

```text
embedding:  source max-model-len 32,768, KV 4,800M -> projected 34,124 tokens (4.14% margin; live verification pending)
            validated baseline: KV 5,820M -> 41,376 tokens
AEON chat:  source max-model-len 262,144, FP8 AUTO KV at gpu-memory-utilization 0.355
            -> clean-start capacity 286,962 tokens (not a live-production activation claim)
Querit:     canonical vLLM owner, max-model-len 32,768, KV 4,800M, Docker memory 18g
```

The co-resident Docker memory envelopes are embedding 24g, Querit 18g, and text 69g, summing to 111g within `MemTotal` minus a 10 GiB OS pad that lives outside every `--memory`. Every tracked vLLM unit requests `--memory-swappiness 0` with equal Docker memory/swap caps. The pinned AEON vLLM image does not support upstream `--swap-space`, so both the Querit production owner and disabled Qwen reranker fallback deliberately omit it; the production Querit systemd parent also retains `MemorySwapMax=0`. Before readiness, the generation-bound helper's `--bind-runtime-swap-max` mode records the already-zero exact Docker scope as the user manager's runtime `MemorySwapMax=0`, so `daemon-reload` replays zero; the following strict invocation still establishes `memory.max`, zero `memory.swap.max`, and zero activation-time `memory.swap.current` against the unchanged CID/PID/scope. A parent systemd service cgroup or manager property alone is not that proof. The historical 2026-07-14 live receipt records a prior 15 GiB text KV activation at 269,589 cache tokens, a 2.84% margin above one 262,144-token request, and about 31.6 GiB `MemAvailable` after its first 3,300-second attribution window; it is not the current AUTO-KV source profile. With the former 36 GiB text KV profile, stable all-three samples left only about 1.8–2.3 GiB `MemAvailable`, and the same text configuration had previously grown another 8,466 MiB. Two concurrent maximum-length requests are not supported; this is intentional under the service priority embedding > reranker > text. Use `scripts/gb10_apply_aeon_querit_profile.sh` for the reranker migration; it verifies the existing AEON and embedding no-swap generations before and after the switch and leaves text, embedding, and Guard state unchanged.

---

## Directory Structure

```text
gb10-services/
├── LICENSE
├── README.md               # User guide (human-facing)
├── config/
│   ├── aeon-dflash-profiles/ # baseline.env, hikv.env, active.env -> hikv.env
│   └── llm-guard-proxy/
│       └── config.toml     # Proxy routing, shielding, and guardian policy
├── docs/
│   ├── deployment/
│   │   └── AGENTS.md       # Agent-facing service deployment playbook
│   └── research/           # Tracked dated source/live research and decisions
├── scripts/
│   ├── aeon_chat_ready.py  # Waits for Chat vLLM metrics endpoint before starting reranker
│   ├── aeon_hang_guard.py  # Python hook script for Docker container hang protection
│   ├── aeon_vllm_wrapper.py# Wrapper startup script for vLLM container
│   ├── gb10_apply_aeon_querit_profile.sh # Guarded Querit migration/deployer
│   ├── gb10_check_mem_available.sh # Model startup headroom gate
│   ├── llm_guard_proxy_publish_cgroup_registration.sh # Publish exact AEON cgroup identity
│   ├── querit_openai_rerank_server.py # Historical reproducibility adapter
│   ├── sysmon.sh           # Observer-only metrics with measured sample cadence
│   └── freeze-blackbox.py  # 1s fsync heartbeat plus a bounded slow sampler
└── systemd/
    ├── llm-guard-proxy.service
    ├── sysmon.service
    ├── vllm-aeon-27b-dflash.service
    ├── vllm-aeon-27b-dflash-hikv.service # Compatibility symlink to canonical unit
    ├── vllm-embedding.service
    └── vllm-qwen3-reranker-8b.service # disabled fallback only
```

---

## Resumable SGLang throughput benchmark

### Dedicated 64K raw-endpoint run

The tracked 64K plan runs five waves at each concurrency level
`1,2,4,6,8,10,12,14,16` (45 waves total). It targets the raw SGLang
OpenAI-compatible listener and served model from the TOML; do not point it at
Guard or invent a model alias that the server does not expose. The example is
client-only and does not change any live service configuration. Before launch,
an explicitly authorized operator must perform the SGLang backend cutover to
the configured raw listener and alias. This procedure does **not** activate,
restart, or mutate any service; it only verifies the already-authorized target
and runs the client benchmark. The preflight is fail-closed and checks the
configured raw `/v1/models` route for the required served alias before
`nohup` is reached.

```bash
set -euo pipefail
repo_root="$(git rev-parse --show-toplevel)"
run_dir="$repo_root/sglang-64k-run"
mkdir -p "$run_dir"
cp "$repo_root/examples/sglang-64k-concurrency-throughput.toml" "$run_dir/run.toml"
python3 "$repo_root/scripts/sglang_6k_concurrency_throughput.py" \
  --config "$run_dir/run.toml" --preflight
nohup python3 "$repo_root/scripts/sglang_6k_concurrency_throughput.py" \
  --config "$run_dir/run.toml" \
  --state "$run_dir/run.state.json" \
  --progress "$run_dir/run.progress.yaml" \
  --out "$run_dir/run.json" \
  >"$run_dir/run.log" 2>&1 &
pid=$!
start_time=$(awk '{print $22}' "/proc/$pid/stat")
printf '%s %s\n' "$pid" "$start_time" >"$run_dir/run.pid-start"
printf 'pid=%s start_time=%s\n' "$pid" "$start_time"
```

### Dedicated 64K resume

Resume only the dedicated 64K run from `sglang-64k-run`; do not reuse the
legacy 6K `sglang-run` directory or its TOML. Re-run the raw backend identity
preflight before adopting the checkpoint, then verify the saved PID/start-time
receipt before launching the same artifact paths:

```bash
set -euo pipefail
repo_root="$(git rev-parse --show-toplevel)"
run_dir="$repo_root/sglang-64k-run"
config="$run_dir/run.toml"
state="$run_dir/run.state.json"
python3 "$repo_root/scripts/sglang_6k_concurrency_throughput.py" \
  --config "$config" --preflight
saved_pid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"])' "$state")
saved_start=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["start_time"])' "$state")
if [ -r "/proc/$saved_pid/stat" ] && [ "$(awk '{print $22}' "/proc/$saved_pid/stat")" = "$saved_start" ]; then
  echo "refusing resume: saved benchmark owner is still live" >&2
  exit 1
fi
nohup python3 "$repo_root/scripts/sglang_6k_concurrency_throughput.py" \
  --config "$config" \
  --state "$state" \
  --progress "$run_dir/run.progress.yaml" \
  --out "$run_dir/run.json" \
  --resume \
  >"$run_dir/run.log" 2>&1 &
pid=$!
start_time=$(awk '{print $22}' "/proc/$pid/stat")
pid_start_tmp="$run_dir/.run.pid-start.$pid.tmp"
printf '%s %s\n' "$pid" "$start_time" >"$pid_start_tmp"
mv -f -- "$pid_start_tmp" "$run_dir/run.pid-start"
printf 'pid=%s start_time=%s\n' "$pid" "$start_time"
```

### Legacy 6K run

Run the benchmark detached and keep its checkpoint, progress sidecar, output,
log, and launcher identity together:

```bash
repo_root="$(git rev-parse --show-toplevel)"
run_dir="$repo_root/sglang-run"
mkdir -p "$run_dir"
cp "$repo_root/examples/sglang-6k-concurrency-throughput.toml" "$run_dir/run.toml"
nohup python3 "$repo_root/scripts/sglang_6k_concurrency_throughput.py" \
  --config "$run_dir/run.toml" \
  --state "$run_dir/run.state.json" \
  --progress "$run_dir/run.progress.yaml" \
  --out "$run_dir/run.json" \
  >"$run_dir/run.log" 2>&1 &
pid=$!
start_time=$(awk '{print $22}' "/proc/$pid/stat")
printf '%s %s\n' "$pid" "$start_time" >"$run_dir/run.pid-start"
printf 'pid=%s start_time=%s\n' "$pid" "$start_time"
```

The `/proc/$pid/stat` value above is field 22 (the process start time), not the
wall-clock launch time. `--wave-timeout-s` is an observational deadline: a
slow wave is marked in the result, but running Python worker threads are not
force-cancelled; each request retains its own timeout and retry policy. The
`request_timeout_s` value is a monotonic total-attempt deadline covering URL
open and every SSE read (the remaining I/O timeout is refreshed per read), and
is recorded in each request metric. Progress `work_rate` and `eta_s` are
weighted by request work units (the wave concurrency), not by wave count.

Before resuming, verify the checkpoint's recorded PID identity so a reused PID
cannot be mistaken for the old benchmark. A missing `/proc` entry means the old
owner is no longer running; a present entry with a matching start time means the
owner is still live and the resume is refused. A mismatched start time identifies
PID reuse, so the old owner is no longer running:

```bash
repo_root="$(git rev-parse --show-toplevel)"
run_dir="$repo_root/sglang-run"
state="$run_dir/run.state.json"
saved_pid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"])' "$state")
saved_start=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["start_time"])' "$state")
if [ -r "/proc/$saved_pid/stat" ]; then
  if [ "$(awk '{print $22}' "/proc/$saved_pid/stat")" = "$saved_start" ]; then
    echo "refusing resume: saved benchmark owner is still live" >&2
    exit 1
  fi
fi
nohup python3 "$repo_root/scripts/sglang_6k_concurrency_throughput.py" \
  --config "$run_dir/run.toml" \
  --state "$state" \
  --progress "$run_dir/run.progress.yaml" \
  --out "$run_dir/run.json" \
  --resume \
  >"$run_dir/run.log" 2>&1 &
pid=$!
start_time=$(awk '{print $22}' "/proc/$pid/stat")
pid_start_tmp="$run_dir/.run.pid-start.$pid.tmp"
printf '%s %s\n' "$pid" "$start_time" >"$pid_start_tmp"
mv -f -- "$pid_start_tmp" "$run_dir/run.pid-start"
printf 'pid=%s start_time=%s\n' "$pid" "$start_time"
```

---

## Prerequisites & Installation

### 1. Rootless Docker
The vLLM stack runs inside Docker. For safety and isolation, **Rootless Docker** is recommended.
* Ensure the Docker daemon socket is active at `unix:///run/user/$(id -u)/docker.sock`.
* Add `export DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock` to your shell profile.

### 2. Hugging Face Models Cache
Pre-download the required model weights into `~/.cache/huggingface/` or prepare your local directories:
* **Chat Model**: `Qwen/Qwen3.6-27B-AEON-Ultimate-Uncensored-Multimodal-NVFP4-MTP-XS`
* **DFlash Draft Model**: `z-lab/Qwen3.6-27B-DFlash`
* **Embedding Model**: `Qwen/Qwen3-Embedding-8B`
* **Reranker Model**: `Querit/Querit-4B`, snapshot `7b796de30ad8dc772d6c46c75659c1341283a665`

### 3. Build llm-guard-proxy
Build the candidate through mise's cargo-Git backend; building is **not**
permission to replace the running executable:
```bash
mise use -g 'cargo:https://github.com/RyderFreeman4Logos/llm-guard-proxy[crate=llm-guard-proxy,features=guard]@branch:main'
```

The explicit crate and `guard` feature select the production binary. The user
unit keeps its stable `/home/obj/.local/bin/llm-guard-proxy` entrypoint. On an
existing installation, follow the Guard admission contract below **before**
stop, install, start, or any canonical database mutation. The general stack
installation commands are not an upgrade/rollback transaction.

**FIRST INSTALL only:** on an authorized fresh host with no existing Guard
entrypoint or canonical Guard database, publish the built binary before unit
installation/start. Under exclusive installation ownership, this prerequisite
refuses an existing file or symlink (including a dangling link); it is **not**
an upgrade command. Existing installations must use the schema-gated procedure
below instead.
```bash
(
  set -eu
  if [ -e "$HOME/.local/bin/llm-guard-proxy" ] || [ -L "$HOME/.local/bin/llm-guard-proxy" ]; then
    printf '%s\n' 'HOLD: existing Guard installation requires schema admission' >&2
    exit 1
  fi
  install -Dm755 "$(mise which llm-guard-proxy)" "$HOME/.local/bin/llm-guard-proxy"
)
```

#### Guard binary/schema admission and readiness (#128)

`python3 scripts/gb10_guard_deployment.py` is a read-only executable check, not
an installer or deployment authorization. It reuses the bounded-process helper;
no database restore, downgrade, deletion, rerouting, or lifecycle write exists
in it. A cutover caller must fail closed on its nonzero exit **before its first
write**, not run admission after installing the candidate.

Before a separately authorized Guard-only cutover, retain the old executable,
freeze both executable SHA-256 hashes and config/Tier2 plus model/sysmon
identities, and obtain reviewed source/isolated exact-binary evidence for both
schema support sets and the candidate's startup migration target. Do not infer
schema support from a version string, a byte backup, or this incident's values.
Unknown support means HOLD. The private evidence JSON has `old` and `candidate`
objects, each with `sha256`, `source_commit` (40 lowercase hex),
`supported_schemas` (explicit integer list), `evidence_file` (relative to that
JSON), and `evidence_sha256` (the supporting report's actual hash). `candidate`
also has integer `migration_target`. The reports must bind those exact binaries
and source commits to verified schema/reopen behavior; reviewing that evidence
is an operator prerequisite, not something hashing an arbitrary report proves.
No fabricated sample metadata or production schema default is supplied.

Under exclusive cutover ownership, record the canonical database path/identity
and a read-only `PRAGMA user_version` observation without opening it through the
candidate (startup may migrate it). Recheck that identity/schema and the binary
hashes immediately before the first mutation; a changed or unobserved binding
means HOLD. Pass the observed schema and retained/staged binary paths explicitly:

```bash
python3 scripts/gb10_guard_deployment.py admit \
  --old-binary "$retained_old" --candidate-binary "$staged_candidate" \
  --evidence "$reviewed_evidence_json" --current-schema "$observed_schema"
# Only exit 0 + ADMIT permits proceeding with separately authorized cutover.
# Any error/nonzero/missing receipt: HOLD; ZERO stop/install/start/DB writes.
```

Both binaries must support the current schema, and both must support the
candidate migration target. In particular, old support `[4]`, target `5` is
HOLD even if the candidate itself supports `[4,5]`. Snapshot migration is not
admitted by this check. It requires a separate explicit data-loss policy and
reviewed SQLite-consistent snapshot after writer quiescence (including WAL),
canonical ownership/path binding, old-binary reopen on a disposable copy,
restored-generation readiness, and handling of post-snapshot writes/audit loss.
Without that authorization/proof, HOLD; never relabel schema 5 as 4 or restore
production data automatically.

Capture the pre-cutover Guard `systemctl --user show` fields `ActiveState`,
`SubState`, `MainPID`, `InvocationID`, and `ExecMainStartTimestampMonotonic`
as a JSON object of strings. After an admitted and separately authorized start:

```bash
python3 scripts/gb10_guard_deployment.py ready \
  --before "$before_generation_json" --expected-sha256 "$admitted_candidate_sha256"
```

Readiness has one monotonic 60-second deadline; every systemd/HTTP subprocess
is capped at 5 seconds and the remaining budget, including cleanup. It requires
HTTP 200, active/running, a fresh PID/InvocationID/start timestamp, unchanged
generation across health, and the digest of `/proc/<MainPID>/exe` (not merely
the installed path). Transient refusal is retried within the bound, never an
old-byte restore trigger. Deadline expiry, failed startup, or digest mismatch
returns HOLD and preserves canonical data; this helper does not claim rollback
success. Any separately authorized rollback must rerun `admit` against the
**actual post-start schema**, then prove a fresh restored generation with
`ready` and the old digest. Never restore old bytes solely because start or
health failed. Preserve failed receipts and protected-service fences; real
proxy/raw/SSE acceptance and unchanged config/Tier2/neighbors remain required.

Offline regression check (no live endpoints, services, or databases):
`python3 -m unittest discover -s tests -p 'test_guard_deployment_contract.py' -v`.
The same tests run under `just quick-check`; final gates are `just pre-push`.

### 4. Verify the integrated guardian

The guardian ships in the `llm-guard-proxy` binary. The tracked GB10 config
enables target `aeon-text`, direct `cgroup-kill`, a 5 GiB threshold, and a
three-second poll. The text unit publishes `text-cgroup.v1` atomically after
each Docker generation so the proxy can replace its retained descriptors.

---

## Deployment Steps

### Step 1: Copy Scripts and Configurations
Make sure target directories exist, then copy scripts to your local bin and configurations:
```bash
mkdir -p ~/scripts ~/.local/bin ~/.config/llm-guard-proxy ~/log

# Copy scripts
cp scripts/aeon_vllm_wrapper.py ~/scripts/
cp scripts/aeon_hang_guard.py ~/scripts/
install -m 0755 scripts/aeon_text_stop_start.sh /home/obj/scripts/aeon_text_stop_start.sh
cp scripts/aeon_chat_ready.py ~/.local/bin/
cp scripts/gb10_apply_aeon_querit_profile.sh ~/.local/bin/
cp scripts/gb10_check_mem_available.sh ~/.local/bin/
install -m 0644 scripts/gb10_bounded_process.py ~/.local/bin/
cp scripts/llm_guard_proxy_publish_cgroup_registration.sh ~/.local/bin/
install -m 0644 scripts/gb10_verify_vllm_no_swap_core.py ~/.local/bin/gb10_verify_vllm_no_swap_core.py
install -m 0755 scripts/gb10_verify_vllm_no_swap.sh ~/.local/bin/gb10_verify_vllm_no_swap.sh
bash scripts/gb10_install_retain_container_inspect.sh
install -m 0755 scripts/gb10_lifecycle.sh ~/.local/bin/gb10_lifecycle.sh
install -m 0755 scripts/gb10_restart_text_safe.sh ~/.local/bin/gb10_restart_text_safe.sh
install -m 0644 scripts/sysmon_csv_writer.py ~/.local/bin/
cp scripts/sysmon.sh ~/.local/bin/
install -m 0755 scripts/freeze-blackbox.py ~/.local/bin/freeze-blackbox.py


# Make scripts executable
chmod +x ~/scripts/*.sh
chmod +x ~/.local/bin/aeon_chat_ready.py ~/.local/bin/gb10_apply_aeon_querit_profile.sh \
  ~/.local/bin/gb10_check_mem_available.sh \
  ~/.local/bin/llm_guard_proxy_publish_cgroup_registration.sh ~/.local/bin/sysmon.sh

# Copy llm-guard-proxy config
cp config/llm-guard-proxy/config.toml ~/.config/llm-guard-proxy/config.toml
```

> [!NOTE]
> Update the IP address `100.105.4.92` in `profile/*/*.service` and `config/llm-guard-proxy/config.toml` to match your local or Tailscale network interface IP address.

### Step 2: Install Systemd Services
```bash
mkdir -p ~/.config/systemd/user/
install -m 0644 profile/llm-guard-proxy/llm-guard-proxy.service \
  profile/querit-4b-reranker/vllm-querit-4b-reranker.service \
  profile/sysmon/sysmon.service \
  profile/freeze-blackbox/freeze-blackbox.service \
  profile/qwen3.6-27b-decensor-by-aeon/vllm-aeon-27b-dflash.service \
  profile/qwen3-embedding-8b/vllm-embedding.service \
  profile/qwen3-reranker-8b/vllm-qwen3-reranker-8b.service \
  ~/.config/systemd/user/

install -d -m 0755 ~/.config/gb10/aeon-dflash-profiles
install -m 0644 config/aeon-dflash-profiles/baseline.env config/aeon-dflash-profiles/hikv.env config/aeon-dflash-profiles/qwen38.env \
  ~/.config/gb10/aeon-dflash-profiles/
ln -sfn hikv.env ~/.config/gb10/aeon-dflash-profiles/active.env.new
mv -Tf ~/.config/gb10/aeon-dflash-profiles/active.env.new ~/.config/gb10/aeon-dflash-profiles/active.env
ln -sfn vllm-aeon-27b-dflash.service ~/.config/systemd/user/vllm-aeon-27b-dflash-hikv.service

# Optional Qwen38 text unit. Helper must already be installed above.
# Do not enable this together with 27B or Ultimate.
# install -m 0644 profile/qwen3.8-27b-nvfp4-vllm/vllm-aeon-qwen38-dflash.service ~/.config/systemd/user/

# Canonical :18010 Ultimate unit. Helper must already be installed above.
# Source now has --enable-prefix-caching. Keep this install commented; first
# verify every live setting is retained, then copy/reload in a reviewed window.
# install -m 0644 profile/aeon-ultimate-uncensored-nvfp4/vllm-aeon-ultimate-uncensored-nvfp4.service ~/.config/systemd/user/
```

### Step 3: Enable and Start the Stack
Reload systemd configurations and enable the services to persist across boot cycles:
```bash
systemctl --user daemon-reload

systemctl --user enable --now sysmon.service
systemctl --user enable --now freeze-blackbox.service

# Model services remain independent from the proxy lifecycle.
systemctl --user enable --now vllm-embedding.service
systemctl --user enable --now vllm-aeon-27b-dflash.service
systemctl --user disable --now vllm-qwen3-reranker-8b.service
systemctl --user enable --now vllm-querit-4b-reranker.service
systemctl --user enable --now llm-guard-proxy.service

```

The text unit has `Restart=always`, so an integrated-guardian cgroup kill
converges through systemd. The publisher validates the exact rootless Docker
scope and writes only the owner-only registration; it does not set cgroup limits.
Neither the proxy nor text owns embedding/reranker lifecycle.

### Embedding 32K profile activation and rollback

The tracked 32,768-token / 4,800 MiB KV profile is source-first and uses an
equal 24g Docker memory/swap envelope; the 5 GiB OS pad lives outside every
`--memory`. Its post-start verifier must prove the full immutable Docker and
`/proc` identity plus the unchanged exact Docker scope, inode, population,
`memory.max`, `memory.swap.max`, and activation-time `memory.swap.current`
before the unit is active. It must be activated as a
**single-unit** transaction. Do not stop or restart text,
either reranker, or the proxy, and do not copy/sync unrelated files from this
branch. The production entry point accepts no arguments or environment path/tool
overrides:

```bash
scripts/gb10_activate_embedding_profile.sh
```

The activator locks a private owner-only state directory, rejects canonical
source drift, and durably records exact prior unit and no-swap-helper bytes/mode
or explicit absence before mutation. It atomically installs source-identical
helper and unit bytes and restores both exactly on rollback. It also brackets baseline capture with stable embedding
and text/reranker generations. It installs atomically, reloads systemd, restarts
only `vllm-embedding.service`, and requires a new `InvocationID`, PID, and
monotonic start generation. It then invokes the canonical fail-closed verifier;
the caller cannot substitute a unit, verifier, Docker command, or evidence path.

Commit requires the canonical `qwen3-embedding-8b-32k-4800M-24GiB` receipt
profile and exact 24g memory/swap plus zero-swappiness Docker argv, current
systemd/cgroup/container generation, all intended engine-process
metrics, startup capacity of at least 32,768 tokens, exact model aliases, and
finite 4,096-dimensional fixture vectors. The fixture proves only repeat/alias
cosine stability at `0.99999` and unchanged nearest-neighbor ordering; it does
not claim general embedding quality. Text/reranker generation receipts must
remain byte-for-byte unchanged. Until a live activation commits these private
receipts, the profile is projected and **not production-verified**.

`HUP`, `INT`, `TERM`, exceptions, bounded-command failures, stale transactions,
and pre-commit receipt failures restore the exact prior unit state, reload, and
restart only embedding. Activation requires an already-active/running embedding
service; rollback proves a fresh stable restored generation/readiness and
unchanged neighbor generations. A failed rollback preserves
owner-only `rollback_failed` state for the next locked invocation. The durable
phase is authoritative: interruption after `committed` never rolls back. Private
activation receipts explicitly require that phase and are not commit claims on
their own. Activation and rollback evidence lives under
`$HOME/.local/state/gb10-embedding-activation/`. Never replace this transaction
with manual copy/reload/restart or stack-cycle fragments.

## Verifying Status

* **Process Status**:
  ```bash
  systemctl --user status vllm-embedding vllm-aeon-27b-dflash vllm-querit-4b-reranker llm-guard-proxy sysmon
  ```
* **Checking logs**:
  ```bash
  journalctl --user -u llm-guard-proxy.service -f
  ```
* **Performance Monitor**:
  The system monitor `sysmon` appends logs to `~/log/sysmon_$(date +%F).csv`. You can monitor real-time resource usage by tailing this file:
  ```bash
  tail -f ~/log/sysmon_$(date +%Y-%m-%d).csv
  ```

---

## License

This repository is licensed under the Apache License 2.0. See the `LICENSE` file for details.
