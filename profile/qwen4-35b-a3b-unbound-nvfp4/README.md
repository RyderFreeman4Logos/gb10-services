# GB10 text service

[Qwen4-35B-A3B-Unbound by nokeep](https://nokeep.ai) uses the
[NVFP4 v1.4 checkpoint](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-NVFP4/tree/2925ce097da1f7840a408eb57cc64f5460ef07f2).
Keep its LICENSE and NOTICE with the weights. The model and its tokenizer stay
on the host. The routed experts use ModelOpt NVFP4. The engine reads PLE
n-gram rows from the original files on NVMe, so page cache and SSD read latency
can still affect performance. The main cache uses the BF16 model dtype and
the indexer requests BF16. This profile serves text only.

The eight sequences share one KV pool. The engine context limit of 327680 leaves
room for 262144 input tokens and a 50000-token completion, with at most 32768
reasoning tokens at Max. The bridge retains existing model IDs, including
`abliterated-qwen-latest-27b-medium` mapped to Max.

## Staging on this host

The existing TensorFold systemd units, the lifecycle tools and the updated
thermal observer are prerequisites. Keep the old model and both original
drop-ins installed. Use the service owner's rootless Docker socket. The exact
image index, ARM64 digest, build commit and model manifest are pinned in
`verify_artifacts.py`.

1. Place the selected top-level files of the frozen snapshot under
   `~/models/hf/Qwen4-35B-A3B-Unbound-NVFP4-2925ce097da1`. Exclude Git
   metadata, nested files and SillyTavern assets. The verifier rejects extra
   files and checks all 11 shards against the index and publisher hashes.
2. Use `~/.local/state/gb10-qwen4-20261213` for the pinned Hub metadata
   `NVFP4.json` (model revision API with `blobs=true`) and the fetch receipt
   `verified-nvfp4.json`. The receipt carries the model ID, revision, absolute
   path, list of filenames and total bytes in fields `model`, `revision`,
   `path`, `files` and `bytes`.
3. From the repository root on the target, prepare a private release.

```bash
set -euo pipefail
umask 077
state="$HOME/.local/state/gb10-qwen4-20261213"
release=$(mktemp -d "$state/release-XXXXXXXX")
cp profile/qwen4-35b-a3b-unbound-nvfp4/{90-*,*.py,weights.sha256,cutover.sh} "$release/"
cp profile/inkling-2-mini-unbound-sglang/text-compat/inkling_bridge.py "$release/"
cd "$release"
sha256sum 90-* *.py weights.sha256 cutover.sh >release.sha256
bash cutover.sh --preflight
```

## Switch and recovery

Run `bash cutover.sh --deploy` once from the staged directory after both
downloads finish. It verifies the image and model before touching the running
units. Only the text engine and compatibility bridge change. During probes
the bridge retains the previous catalog and responds to generation with
HTTP 429 and a 60-second retry hint. The candidate listens on loopback.

The first pass measures the effect of 16 GiB allocated to KV. Later passes
use the observed memory budget and synthetic inputs of 8192 and 262144
tokens. Acceptance requires 60 idle seconds entirely within 5–7 GiB of
MemAvailable. The winning config is made persistent without restarting the
qualified engine. Each run checks the original Guard, embedding and reranking
service identities, exercises both neighboring routes and verifies text replies
through Guard. No chat history is used.

Inspect `latest-cutover` in the state directory, then the named run's
`progress`, `checks.jsonl`, per-probe measurements and `deploy.ok`. On failure
the script restores the prior units and records `rollback.ok` or
`rollback.failed`. A `recovery-deferred` marker means safe drainage could
not be confirmed. Inspect the current units and traffic before intervening.

Docker can create an empty CID file before writing the container ID. The
Qwen4 unit waits for the complete ID, running process, configured image,
model, and matching Docker scope before handing the ID to Guard. The wait is
bounded and read-only. The subsequent swap binding checks the identity again.

If a rollout reports `rollback.failed`, check the previous engine's CUDA
budget before trying to restore it. A warm host may have enough reclaimable
pages for Linux to report substantial available RAM while the previous
eight-stream allocation fails. The maintenance catalog remains visible even
when neither text engine is available. Verify an actual synthetic answer
and both neighboring services before declaring a recovery.
