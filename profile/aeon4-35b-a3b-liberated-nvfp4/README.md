# AEON4 on the shared GB10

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
The advertised context is per request. Two simultaneous full windows are
not promised. Return 429 on reservation pressure. A small file cache can make
cold reads slow. The author's throughput measurements do not qualify this setup.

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

## Release and rollback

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
