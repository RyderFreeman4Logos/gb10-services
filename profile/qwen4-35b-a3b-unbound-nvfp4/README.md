# GB10 text service

[Qwen4-35B-A3B-Unbound by nokeep](https://nokeep.ai) uses the
[NVFP4 v1.4 checkpoint](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-NVFP4/tree/2925ce097da1f7840a408eb57cc64f5460ef07f2).
Keep its LICENSE and NOTICE with the weights. The model and its tokenizer stay
on the host. The routed experts use ModelOpt NVFP4. The engine reads PLE
n-gram rows from the original files on NVMe, so page cache and SSD read latency
can still affect performance. The main cache uses the BF16 model dtype and
the indexer requests BF16. This profile serves text only.

## Qwen4 reasoning and admission

The chat bridge on 18010 serves one vLLM instance on loopback port 30001.
The public Guard listener is 18009. Use the Guard build that recognizes
`retry.bridge_parameter_models` with this profile's
[Guard config](llm-guard-proxy/config.toml). Install the bridge first.
Keep the original listener authentication, ingress restrictions, paired
comparison setting, queue limits, stall detection, loop detection, thermal
observer, cgroup registration, no-swap checks and Guardian. Use the same
model name across turns for predictable routing.

| Public name | Server behavior |
| --- | --- |
| `qwen-27b-latest` | Fixed reasoning profile |
| `abliterated-qwen-latest-27b`, `abliterated-qwen-27b-latest` and their published suffixes | Same profile even when the old suffix says none or low |
| `qwen-27b-latest-raw` | Custom effort, thinking switches, seed, sampling, stop and output limits within the same resource envelope |

Guard still reserves the original internal `abliterated-qwen-latest-27b-nvfp4`.
The other Inkling and native Qwen4 tier names retain their individual settings.
The two word-order variants above share the original tokenizer, weights, prefix
cache and memory pool. Changing effort or tools can change the prompt prefix.

The [Qwen reasoning preset](https://huggingface.co/Qwen/Qwen4-35B-A3B)
uses temperature 1, top-p 0.95, top-k 20, min-p 0, presence and frequency
penalties 0, repetition penalty 1 and no fixed seed. The bridge selects the
native Python encoder's xhigh mode and sets both enable_thinking and
preserve_thinking. It retains only supplied assistant reasoning and maps
reasoning_content to reasoning once. The [Unbound model card](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound)
suggests low at 0.7 for everyday chat. Use Raw for that comparison.

The server rebuilds generation controls from an allowlist. Chat, Responses
and text completions use the engine tokenizer before admission. With input
length P the generation allowance is min(393216, 1048576 − P). The thinking
limit is min(262144, floor(2 × allowance / 3)), leaving space for the closing
delimiter and an answer. There is no minimum generation length. Forced calls
with less than 256 positions free fail before inference. Raw may request a
smaller output or thinking allowance. For example, to compare deterministic
non-thinking chat, use the same messages with these fields.

```json
{"model":"qwen-27b-latest-raw","temperature":0,"enable_thinking":false,"max_tokens":1024}
```

Use explicit history and text or function tools for stateless Responses.
Stored-response continuation and background jobs are unavailable on these
aliases. Forced text completions use the native chat renderer and return
text-completion objects. Raw completions accept one untemplated prompt or token
sequence. Use raw chat for explicit reasoning effort. Batching, multiple
choices, custom templates and unbounded output cannot increase admission.

The eight scheduler slots share a 42.5 GiB BF16 main and indexer pool.
Reserve each request's worst-case input plus output, round up to 1088 tokens
and add two blocks. The bridge admits up to 1966080 reserved tokens. A
second full-window reservation gets HTTP 429 with Retry-After. Prefix hits
are a performance benefit and never justify accepting extra work. The pinned
SM121 build has FP8 paths that can also quantize Q. The installed FlashInfer
CAKE path for NVFP4 KV lacks SM121 support. Keep the NVFP4 expert weights
and BF16 cache separately configured.

Long calls have a finite 48-hour deadline. The bridge sends SSE comments
during prefill, allows one hour for the first generated delta and 300 seconds
between subsequent deltas. Comments do not reset progress. Buffered Guard
chat also uses an upstream stream. Direct buffered calls without deltas can
only observe engine-wide progress. Their initial one-hour allowance cannot
be shortened by other requests. Positive counter deltas can extend the
allowance by 300 seconds from the latest progress, subject to the absolute
deadline. Concurrent work can mask a stall. Use SSE for per-request detection. A 16 MiB Guard body limit applies to the 19 public
IDs on text-generation endpoints. On a 1M window use a 524288-token Open
WebUI compaction threshold for the two new names. A single oversized user
message still needs to fit.

### Qualification

Run synthetic probes from a private working directory after draining existing
traffic. Never record user messages, generated text or reasoning. Confirm the
original embedding and reranker service invocation IDs before and after the
trial. Require 60 drained seconds in the 5–7 GiB MemAvailable range and
check the actual Docker scope has zero swap. Check the engine catalog and
cache metrics on every restart. An advertised million-token limit needs an
independent retrieval probe.

* `python3 long_context.py` runs isolated recall at total windows 262144,
  524288 and 1048576, reserving 256 tokens for each answer.
* `python3 through_guard.py` sends a synthetic request above 4 MiB with conflicting
  options and checks delivery past the legacy first-progress deadline.
* `python3 admission_probe.py` tests eight normal and eight high-reservation
  calls against an isolated bridge bound to 127.0.0.1 port 38010.
* `python3 check-quality.py http://100.105.4.92:18009 1048576` checks
  stateless Chat, Responses, completions, tools and streaming.
* `python3 compare-quality.py` runs offline fixtures. Select `--run all`,
  `--url http://100.105.4.92:18010` and `--engine-url http://127.0.0.1:30001`
  on the host for synthetic scoring and prefix reuse. To compare the full
  budgets use `--run scores --full --profiles xhigh xhigh07 low --seed 413820
  --jobs 2 --timeout 1200` with the same URL. The xhigh07 variant changes
  only temperature to 0.7. Test seeds are never applied to production calls.
  A correct short answer with a large allowance verifies acceptance of the
  budget. Exercise a small thinking limit in check-quality.py to verify the
  actual transition to visible output.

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

For a first migration from TensorFold only, run `bash cutover.sh --deploy` once from the staged directory after both
downloads finish. It verifies the image and model before touching the running
units. Only the text engine and compatibility bridge change. During probes
the bridge retains the previous catalog and responds to generation with
HTTP 429 and a 60-second retry hint. The candidate listens on loopback.

The first pass measures the effect of 32 GiB allocated to KV. Later passes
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
