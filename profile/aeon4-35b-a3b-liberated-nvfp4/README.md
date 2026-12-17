# AEON4 on the shared GB10

## Shared DFlash2 on 0.35

Use this profile on the co-hosted GB10 only after the 96 MTP-1 release.
It uses the [author's Shared recipe](https://github.com/AEON-7/AEON4-35B-A3B-LIBERATED/blob/2d05853d7c50fe19080bf61d45153edb15c1199d/recipes/spark-shared-nvfp4.sh)
and the same pinned ARM64 image as 96. The 97 overlay enables DFlash2,
the author's batch-dependent depth schedule, FP8 draft and target output
heads, 2,304-token blocks, 16,384-token batches, asynchronous scheduling
and 32 engine sequences. The public bridge keeps eight active reservations.
This preserves the shared queue policy across aliases. The weights stay
NVFP4, the KV cache uses the BF16 model dtype and the indexer stays BF16.
The output head changes from BF16 to FP8. Exact output parity is untested.

The upstream example caps a single request at 65,536. This deployment
requires 524,288 and a measured pool large enough for that window after
10% holdback and block padding. The original 0.55 fraction hit the host's
5 GiB floor during startup. Start at 0.50 with automatic KV sizing. Allow
two bounded adjustments toward 6.5 GiB available after a stable excess.
The 71 GiB container ceiling, zero swap, thermal pacing and integrated
Guardian remain in force.

1. Install only the config, weights and license from
   [incoai/Qwen4-35B-A3B-DFlash2](https://huggingface.co/incoai/Qwen4-35B-A3B-DFlash2/tree/c5a9152602aa9af9165e518f1df3aa09688217fe)
   in `~/models/hf/Qwen4-35B-A3B-DFlash2-c5a9152602aa`. The installer
   checks the config and weight SHA-256 and mounts the draft read-only.
2. Run `stage.sh` with a new absolute destination and copy the resulting
   directory to GB10. In that directory run
   `bash cutover.sh --shared --preflight`. Verify both current 96
   drop-ins and the unchanged bridge before proceeding.
3. Run `bash cutover.sh --shared --deploy` once. It uses the existing
   drain, temporary maintenance response, private trial and rollback.
   Inspect `~/.local/state/gb10-aeon4-shared-20261216/latest-cutover`.
   Require real multi-token draft and acceptance deltas, cache hits,
   recall of a synthetic key with 524,032 input tokens, 256 output slots,
   a drained 60-second plateau within 5–7 GiB, unchanged pooling services,
   public alias checks and `deploy.ok`. The synthetic checks do not
   measure throughput or certify 32 concurrent client requests.
4. Keep the 95 and 96 files and their runtimes intact. A failed private
   trial restores the 96 configuration. After a public change, rollback
   first checks for live requests and ownership. Investigate any
   `rollback.deferred` before taking further action. After promotion, set
   the xhigh and Raw model cards' history compaction threshold to 262,144.
   On return to 96 restore the previous model-card versions as well.

### Extend a verified Shared deployment to 1M

The 0.35 image can commit physical KV pages after CUDA graph warmup.
Read the running engine's measured pool before deciding how large a
single window can be. The upstream 65,536 example and the 524,288 trial
do not establish 1M capacity or retrieval.

For an accepted 97 pair, stage a fresh bundle and use
`bash cutover.sh --shared-1m --preflight` followed by
`bash cutover.sh --shared-1m --deploy`. This requires the exact 97
receipts and installed files, reuses the proven memory fraction and
checks the new engine pool again. It adds the 98 pair only after a
1,048,320-token synthetic input with 256 output positions, a successful
key retrieval, the same steady memory gate, live draft and prefix
counters, and public validation. It does not increase the memory
fraction on a failed 1M trial. Inspect
`~/.local/state/gb10-aeon4-shared-1m-20261216/latest-cutover`.
A failed trial keeps the 524,288 fallback. At 1M the two Open WebUI
cards can keep their original 524,288 history threshold. Output stays
capped at 393,216 including up to 262,144 thinking tokens. Input length
can reduce both limits.

### Shared 1M with a 4 GiB Guardian threshold

Use the 99 pair only on this GB10 with an accepted 98 installation.
The 98 files and runtime remain the rollback point. A 4 GiB threshold
leaves less room to absorb sudden host allocations. The active Guardian
sheds the registered text cgroup at or below 4 GiB. The base templates
remain at 5 GiB for other profiles.

1. Verify the text cgroup, both neighboring services, engine traffic and
   all Guard endpoints. Wait for request and restart queues to drain.
   Change only `[guardian].mem_threshold_gib` from 5 to 4 in the local
   Guard configuration, preserving the original securely for rollback.
   The unit takes a systemd credential snapshot at startup. Restart
   only the drained Guard, then verify all seven listeners, its cgroup
   binding and the loaded credential with `python3 -I shared_guard.py check`.
   Never change the running configuration by editing the credential copy.
2. Stage a new bundle. Run `bash cutover.sh --shared-4g --preflight`
   then `bash cutover.sh --shared-4g --deploy` from that directory.
   This mode requires the prior 0.521 installation with a measured
   1,320,192-token bridge pool. It tries 0.537 once, retaining the
   existing device, 71 GiB container limit, zero container swap and
   thermal controls. It requires 75 GiB available before startup.
   Each sample must be above 4 GiB, and the 60-second drained plateau
   must have at least 4.125 GiB on every sample and a median at most
   5 GiB. Allow individual increases up to 5.25 GiB. The 1M functional checks,
   Guard metadata and neighbors must pass again.
3. Check `~/.local/state/gb10-aeon4-shared-4g-20261216/latest-cutover`,
   the live PID, `deploy.ok`, `pool.json`, `post.json` and `public.json`.
   Require at least 1,359,360 admission tokens after the 10% reserve,
   2,304-token blocks, 8 active bridge slots and 32 engine sequences.
   The opt-in `--decode-reserve 16384` charges measured inputs for the
   first 16,384 output tokens plus rounding and two blocks per stream.
   Smaller client limits cost less. Unknown inputs retain their full
   charge. Budget, sampling, xhigh, Raw and compaction stay unchanged.

For independent inputs after templating, the minimum new pool admits
six 200,000-token, five 250,000-token or four 300,000-token xhigh
requests initially. Long simultaneous generations may still need
preemption or recomputation. These are admission calculations only.

On failure, check for `rollback.ok` and verify the 98 service and
its original bridge. A deferred rollback requires investigation.
For a later deliberate rollback, drain requests, enter maintenance,
remove only the owned 99 overlay pair and restore the 98 runtime.
The 98 or 97 engine needs at least 74 GiB available before restart.
Restore the 5 GiB Guardian policy only after the previous profile is
stable with more than 5 GiB plus its 64 MiB reserve. Drain and restart
Guard again, then check the credential, listeners and binding.
Never remove a lower numbered pair based on the stale header in the
first 98 release.

## Previous MTP-1 engine update

The [author's vLLM 0.35.0 release](https://github.com/AEON-7/vllm-ultimate-dgx-spark/blob/b11042538aaf1bf9c5118ceeaedb003a27aaf201/README.md)
uses a new ARM64 image. The 96 drop-in pins its OCI index and the installer
verifies the ARM64 image ID. This shared host uses the release's native
disk offload for the n-gram table and native Responses thinking budget.
Keep MTP-1, BF16 output head, KV and indexer, eight active sequences, and
the original NVFP4 checkpoint. The dedicated server DFlash2 launch changes
the block layout, output precision and context capacity. Its performance
results do not describe this deployment.

Run `stage.sh` with a new absolute directory and copy that directory to
GB10. Pull the digest in `96-aeon4-v035.conf.in` via the rootless daemon.
From the new bundle use `bash cutover.sh --upgrade-035 --preflight`, then
`bash cutover.sh --upgrade-035 --deploy` once. The installer requires
the original pair of 95 drop-ins, the matching rollback image and verifier,
and the bridge from d4e945e. It keeps the old Responses backport and PLE
directory for rollback. It uses a separate compiler cache, scope verifier and bridge file.
The 0.35 trial starts with 34 GiB of KV. With 262k verified it can adjust
toward 6.625 GiB available, with a cold ceiling of 38 GiB KV. The 39.5 GiB
cold start exited with status 137 near the 5 GiB protection threshold.
The admission pool is measured on each start. A later configuration
collision defers rollback and preserves the operator's files.

After a 34 then 38 GiB run with a verified rollback and over 7 GiB
available for the entire second plateau, the operator can add
`--resume-from-38` after `--upgrade-035`. This requires a matching local
cache seed from the first candidate, the same 0.33 rollback pair and a
successful 262k probe. Use it only for this recovery with its original
private receipts. Seeded starts can use up to 39.875 GiB of KV when the
previous startup low still projects at least 5.5 GiB free. The same
runtime limits and functional checks apply to both paths.

The owner-only NVMe directories preserve compiler outputs across container
recreation. Keep the original in-container paths for Triton, CUDA and
TileLang because cache manifests can hold absolute paths. FlashInfer and
vLLM use the image-specific `/root/.cache` mount. Only seed caches from the
same trusted engine, device and runtime. A cold cache is valid. Never copy
kernels from a different image or a shared writable directory.
The compiler build and Triton warmup limits do not change the eight active
sequences or the two OpenMP threads. Some CuTe kernels still compile each
time. GPU graph capture and workspace memory are not disk caches.

The upgrade waits for idle Guard, engine and sockets, serves a temporary
retry response, checks the candidate pool for a full 1,048,576-token
reservation plus padding, and recalculates the bridge limit. It checks
synthetic Chat, Responses and streaming, one 262,144-token context with 256
reserved output tokens, and the 60-second memory plateau. It skips the
concurrency sweep. A 1M catalog and capacity check does not prove 1M recall.
Promotion requires identical model catalogs, verified no-swap scope, and
unchanged Guard, embedding and reranker invocations. Check the run directory
in `~/.local/state/gb10-aeon4-upgrade-20261216/latest-cutover` for
`deploy.ok`, `rollback.ok` or a deferred rollback. If the process changes
unexpectedly, check ownership and wait for drain before further action.
The prior pair stays installed throughout. Removing the 96 pair in a
drained, lifecycle-managed rollback reselects 0.33.

## Original AEON4 installation

Use the [single-node MTP-1 recipe](https://github.com/AEON-7/AEON4-35B-A3B-LIBERATED/blob/main/recipes/gb10-mtp1.sh)
(Git blob `21983e7812c835f7e7be70f815f51cba301d06e2`) with the
[pinned NVFP4 checkpoint](https://huggingface.co/AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4/tree/143463c67b3bdce6f350287525394b31481279a2).
The main experts are NVFP4, 320 projections are FP8 and the n-gram table is BF16.
The native tokenizer, template, MTP head, Qwen4 reasoning and tool parsers,
FlashInfer CUTLASS MoE backend and repetition penalty 1.0 stay together.
The ARM64 image index is pinned in the unit. The extracted table has its own
revision-specific writable NVMe directory and the weights are mounted read-only.

The pinned build is `0.33.0+aeon.sm121a`. It accepts a thinking budget in
Chat and Completions but drops the field in Responses. The preflight copies
only the Responses protocol from a stopped container, checks the input and
output digests, and adds the three missing sampler bindings. Mount that
module read-only, with a fresh Python bytecode search path. Keep the image
and all other files unchanged.

## Local operating limits

The author tests a 65,536-token window with 64 sequences and recommends
20 GiB of available memory. This shared machine has two pooling models,
a 71 GiB container limit, disabled swap and a tighter warmed 5–7 GiB target.
An explicit KV allocation replaces a percentage-only allocation. Limit the
trial to eight sequences and 4096 batched tokens. Require the 1,048,576
window, BF16 KV and indexer, prefix caching, and a measured usable pool for
one full window plus three blocks after holding back at least 10 percent.
The advertised context is per request. Two simultaneous full windows cannot
fit. A small file cache can make cold reads slow. The author's throughput
measurements do not qualify this setup.

### Shared admission

Guard queues additional clients. At the bridge all aliases share eight
generation slots. Charge the measured input plus up to 65,536 output tokens
at admission, round up to a KV block and add two safety blocks. This allows
eight 128K inputs on the measured pool. Unknown legacy input sizes still
cost one full window plus rounding and safety. vLLM allocates subsequent
pages as needed and may preempt and recompute when several outputs grow.
Do not change the output, thinking or per-request context limits to tune
this initial allowance.

Allow ten resident uploads and eight additional waiters before reading
bodies. Each stage serves waiters in arrival order within a shared 180s
bridge admission deadline. Disconnects and maintenance cancel waiting.
During a planned swap the bridge health endpoint returns HTTP 503 with
a 60-second Retry-After and code `maintenance`. The Guard deployment uses
`--guard-maintenance-lock` for HTTP 423 on paused POSTs. Guard would treat
an upstream 503 on a generation as a failure eligible for automatic recovery.
Capacity timeout or queue overflow returns HTTP 429 with a 10-second retry
hint. Maintenance keeps its 60-second cooldown. The separate Qwen4 fallback
continues to charge the full output and reject overcommit immediately.

The [existing Guard policy](../qwen4-35b-a3b-unbound-nvfp4/README.md)
continues to apply. The canonical ID is
`AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4`. This ID, `qwen-27b-latest` and the public
27B legacy spellings use xhigh, native thinking with explicit history,
temperature 1.0, top-p 0.95, top-k 20, zero min-p and penalties, no fixed
seed and no minimum output. For P template tokens the response limit G is
min(393216, 1048576 − P). The enforced thinking limit is the smallest of
262144, floor(2G/3) and G − 2. Reject a forced request with less than 256
tokens left. `qwen-27b-latest-raw` uses the same pool, checks, limits and
timeout policy and accepts lower budgets and custom sampling. Retain
the old Qwen4 and Inkling IDs and tier behavior. Only send synthetic data
to the acceptance scripts.

## Verified deployment on 2026-12-14

Release `63d3d72` used vLLM `0.33.0+aeon.sm121a` with a 40.5 GiB KV
allocation after the first 34 GiB trial left too much memory idle.
The second pass measured 1,838,481 cache tokens and admitted reservations
against 1,653,760. Available memory ranged from 6.72 to 6.86 GiB across
61 drained samples in 60.54 seconds. The lowest observed value under test
was 5.95 GiB. Recheck on the target host before reusing the allocation.

All three synthetic retrievals found their keys with 261,888, 524,032 and
1,048,320 input tokens. Each reserved 256 output tokens. The short
admission test completed eight concurrent requests at a 64-token output
cap. With 16,425 input tokens each and a 393,216-token output cap, four
completed and four received a capacity response under the original full
output reservation rule. For a new AEON4 qualification, the paged admission
probe requires all eight requests in each batch to complete.

Use `qwen-27b-latest` through Guard for long requests. The 19 compatibility
names share a 48-hour ceiling on the tested Guard configuration. A proxy
in front of Guard can impose a shorter limit. The engine ID below is for
tokenization. Run the updated check from the repository root on an idle
GB10. Generation still uses the Raw alias through Guard.

```sh
python3 profile/qwen4-35b-a3b-unbound-nvfp4/compare-quality.py \
  --run apc --url http://100.105.4.92:18009 \
  --engine-url http://127.0.0.1:30001 \
  --engine-model AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4
```

The deployed release predates this diagnostic flag. Use the updated
checkout for the check and keep existing release bundles immutable.

## Initial migration from Qwen4 and rollback

1. From the repository root run `profile/aeon4-35b-a3b-liberated-nvfp4/stage.sh /absolute/new/stage`.
   Transfer that owner-only directory to GB10. On the target run
   `bash cutover.sh --preflight` from the copy to verify the expected
   starting configuration. This step leaves the server running.
2. Require the exact local image ID and a complete, quiescent snapshot under
   `~/models/hf/AEON4-35B-A3B-LIBERATED-NVFP4-143463c67b3b`. Check the
   engine flags and budget forwarding against that build before any drain.
   Stage a single `bash cutover.sh --deploy` under the service account.
   Verification of every hash and tensor header precedes maintenance.
3. The script checks Guard queues, engine gauges and active connections,
   returns a retryable maintenance response, drains again and changes only
   the text seat through the lifecycle helper. The heat controller changes
   while the text engine is absent. The private trial measures prefix and
   MTP progress, alias behavior, shared admission and retrieval at 262144,
   524288 and 1048576. Each qualifying window reserves 256 output tokens.
   Only an idle 60-second plateau inside the limits can be promoted.
   Keep both trial overlays in the runtime directory with automatic engine
   restarts disabled until all public checks have passed. Promotion installs
   the persistent drop-ins and enables restart on failure without reloading
   model weights. A different invocation is never stopped by rollback.
4. Use `~/.local/state/gb10-aeon4-20261214/latest-cutover` to locate the
   receipt directory. Require `deploy.ok`, the post-switch catalog,
   Guard checks and unchanged pooling invocations before claiming success.
   A failed trial removes only its new overlays and restores the previous
   thermal controller and Qwen4 service. If a public request cannot drain,
   `rollback.deferred` requires a fresh idle check. Do not force-stop it.
   Preserve `90-qwen4.conf`, both old artifacts and all failure evidence.
