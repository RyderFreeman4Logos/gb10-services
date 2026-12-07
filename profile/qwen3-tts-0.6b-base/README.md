# Private Qwen3-TTS 0.6B Base candidate

The maintainer accepted 0.6B Base for model selection on December 6, 2026. The
earlier audition used the native CPU runner on `kubuntu-no1` with synthetic
x-vector references. The issue records the listening decision. Performance and
delivery receipts for that run were unavailable here. Production activation
requires an approved target and measured safety evidence. [Model selection #145](https://github.com/RyderFreeman4Logos/gb10-services/issues/145) · [Service #146](https://github.com/RyderFreeman4Logos/gb10-services/issues/146) · [Rollout #144](https://github.com/RyderFreeman4Logos/gb10-services/issues/144)

## Engine and weights

- The service calls the official `qwen-tts==0.1.1` wheel. Its
  `create_voice_clone_prompt` accepts a waveform/rate tuple and an explicit
  x-vector or ICL selection. `generate_voice_clone` consumes that prompt and the
  supplied target language. The checkpoint is
  `Qwen/Qwen3-TTS-12Hz-0.6B-Base@5d83992436eae1d760afd27aff78a71d676296fc`.
  Its config declares Base, size `0b6`, and Chinese and English codec language
  IDs. Its 12 Hz tokenizer declares 24 kHz output. The loader verifies
  every file in `model.sha256` and checks those capabilities at startup.
  [Published SDK](https://pypi.org/project/qwen-tts/0.1.1/) · [Pinned checkpoint](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/tree/5d83992436eae1d760afd27aff78a71d676296fc)
- The native runner v0.23.0 at `e391ec5467b0218eeb175f4888ad65b259d1e7c7`
  accepts a 0.6B Base checkpoint and reference conditioning on the CLI.
  Its HTTP handler takes server-configured voice state and has no per-request
  inline reference or explicit ICL/x-vector switch. Its HTTP path is incompatible.
  [Native CLI](https://github.com/gabriele-mastrapasqua/qwen3-tts/blob/e391ec5467b0218eeb175f4888ad65b259d1e7c7/main.c) · [Native HTTP](https://github.com/gabriele-mastrapasqua/qwen3-tts/blob/e391ec5467b0218eeb175f4888ad65b259d1e7c7/qwen_tts_server.c)
- vLLM-Omni v0.34.0 at `06a28821a7f72bdb436c3df656b10f67fded0846`
  has the inline Base speech fields and the `X-Audio-Truncated` response signal.
  The Spark-optimized v6.15.1 at `94738a2c0035ac7ecb15921d6cac0b000cc5ecb6`
  documents a 0.6B Base streaming profile with model-specific embeddings beside
  configured voices. The CPU SDK profile avoids CUDA allocation and a voice
  registry. It still consumes system memory. GPU container compatibility and
  co-resident performance are unmeasured.
  [Omni implementation](https://github.com/vllm-project/vllm-omni/blob/06a28821a7f72bdb436c3df656b10f67fded0846/vllm_omni/entrypoints/openai/serving_speech.py) · [Omni speech API](https://docs.vllm.ai/projects/vllm-omni/en/stable/serving/speech_api/#truncated-audio) · [Spark 0.6B profile](https://github.com/mARTin-B78/dgx-spark-faster-qwen3-tts/blob/94738a2c0035ac7ecb15921d6cac0b000cc5ecb6/docker/docker-compose.portainer-0.6b.yml)

## HTTP contract

`POST /v1/audio/speech` requires `Authorization: Bearer <private-token>` and
uncompressed UTF-8 `application/json`. The profile accepts the following fields.

| Field | Accepted value |
| --- | --- |
| `model` | `Qwen/Qwen3-TTS-12Hz-0.6B-Base` |
| `task_type` | `Base` |
| `input` | Exact target text, nonblank, up to 500 Unicode characters |
| `language` | `Chinese` or `English`, mapped from plan `zh` and `en` |
| `x_vector_only_mode` | JSON `true` for x-vector or `false` for ICL |
| `ref_text` | Exact matching original transcript for ICL only, nonblank, up to 500 Unicode characters |
| `ref_audio` | `data:audio/wav;base64,<bytes>`, classic RIFF PCM16 WAV, one or two channels, 8–48 kHz, 3–15 seconds inclusive |
| `response_format` | `wav` |

The body limit is 4 MiB. The service rejects unknown fields, voice IDs, URLs,
filesystem paths, non-PCM16 audio, near-silence and severe clipping. Stereo is
averaged to mono before conditioning. The SDK receives the original rate and
handles its own analysis resampling. Use a clean single-speaker clip. The
signal check cannot verify speaker identity, exact transcript alignment or
background noise. The producer and consumer retain plan provenance and handle
authorized FLAC-to-WAV preparation. Supply the token solely to the consumer
authorized for that scope.

Success is `200 audio/wav`, mono PCM16 at the model's native 24 kHz, and an
`X-Model-Revision` header. The service rejects invalid output and codec-cap
truncation with `502`. It calls the SDK in process, so there is no upstream
HTTP truncation header. The pinned SDK discards the termination reason.
The adapter detects the generation ceiling from the fixed 1,920 samples per
codec frame and rejects a borderline full-length waveform. An early model
stop may still omit words. Validate intelligibility and completeness in the
physical rollout test.

## Queue, readiness and isolation

- There is one active synthesis with no batching. Up to 512 upload and queued
  requests share the waiting admission budget. The synthesis queue is FIFO by
  completed validation and retains at most 256 MiB of decoded waiting PCM.
  Up to 16 uploads read bodies concurrently. An upload has 30 seconds to
  acquire a reader and finish reading. Keep ingress connection limits outside
  the inference queue when exposing the private route.
- Queue plus synthesis has a 24-hour deadline starting at the server's receipt
  of the request headers. Configure the consumer's finite request deadline for
  this waiting period and a separate brief connect timeout. The route must
  allow long idle HTTP responses. Overload returns `429` and `Retry-After: 10`.
  Retry within the caller's overall deadline. A disconnect or lost response
  can leave a completed synthesis with no delivery receipt.
- Disconnect and timeout remove queued work. A disconnected active inference
  keeps the single slot until it returns or reaches its original deadline.
  A deadline overrun makes the worker unavailable, fails queued waiters with
  `503`, and exits the container process to stop the stuck native work. A
  connected request reaching its deadline gets `504`. The worker has no durable
  job IDs. Restart or rollback discards queued requests.
- One process serves one bearer scope. The in-memory prompt cache has 32
  entries and a ten-minute reuse window, checked before synthesis. Its key
  contains model revision, SHA-256 of the exact WAV bytes, mode and exact ICL
  transcript. Expired entries are removed on the next synthesis or shutdown.
  The service retains no raw reference files or full synthesis cache. The
  service emits no payload access logs and replies with `Cache-Control: no-store`.
- Unauthenticated `GET /readyz` returns a minimal status only after the model
  and tokenizer load. The probe remains independent of queue admission.
  It does not synthesize speech. The first actual synthesis may pay startup
  costs. The unit waits for the health status of its own container ID.

The coordinator can inject a model using
`make_app(token_bytes, SpeechQueue(QwenEngine(fake_sdk).synthesize, on_stall))`.
For queue-only tests, pass a synchronous `synthesize(SpeechRequest) -> bytes`.
Use the profile directory on the Python import path and start the test listener
with `handler_cancellation=True` and `auto_decompress=False`.

## Authorized staging and rollback

The profile is opt-in. Before staging, approve the target, verify the rootless
Docker publish behavior and confirm that loopback port 18017 and the named
container are available. The profile publishes only `127.0.0.1:18017`. Use
an operator-approved encrypted private route for a remote consumer. Verify
with authorized and unauthorized consumer probes that only the intended
consumer can reach the service. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

1. Build the profile directory with its pinned Python OCI index and hash-locked
   CPython 3.11 wheels on Linux amd64 or arm64. Record the resulting local
   image ID and set `QWEN_TTS_IMAGE=sha256:<image-id>` in
   `~/.config/gb10/qwen3-tts/service.env`. The unit uses `--pull=never`.
2. Stage the pinned checkpoint using the Hugging Face `hf download` command
   with the exact `--revision` and `--local-dir`
   `~/models/Qwen--Qwen3-TTS-12Hz-0.6B-Base--5d83992436eae1d760afd27aff78a71d676296fc`.
   Verify `model.sha256` from inside that directory before activation. The
   container mounts the weights read-only and uses offline model loading.
3. Store a generated 32–256 character bearer token in
   `~/.config/gb10/qwen3-tts/bearer` with mode `0600`. The rootless container
   reads it through a read-only mount. Install the unit and the repository's
   `scripts/gb10_check_mem_available.sh` at the paths used by the unit. Start
   only the TTS unit in the approved staging window.
4. The provisional budget is four CPU cores and an 8 GiB container cap. The
   startup check requires 13 GiB host MemAvailable. The container checks its
   exact cgroup v2 memory cap and zero swap before model loading. Record the
   effective cgroup and measure cold startup, warm synthesis, queue high-water
   and recovery. Stop staging if any #144 constraint fails. On GB10, verify
   that text runs a near-262144-token request with generation, retains usable
   KV/concurrency and measured text performance, and keeps at least 5 GiB
   MemAvailable through representative load with a 5–7 GiB operating target.
   Compare embedding, reranker, guard and no-swap state with the live baseline.
5. For rollback, stop the TTS user unit and remove the private route. Confirm
   its readiness endpoint and container are gone. The unit stops its own
   recorded container ID. Preserve the staged image and weights for diagnosis.

## Loopback verification

The shared English and Chinese plans passed through the HTTP adapter with a
fake SDK, including ICL, distinct adjacent references and a repeated reference.
In a separate synthetic HTTP burst, one held active job and 512 queued fixture
requests reached 16 body readers and 115.8 MiB of waiting PCM. Another 32
requests received `429` with `Retry-After: 10`. After waiting and freeing capacity,
all 32 retries succeeded. The server peaked at 201.0 MiB RSS.

With 15-second, 48 kHz stereo references, the separate byte-cap test held
93 jobs and 255.4 MiB of waiting PCM, with one active job. Twelve excess
requests received `429` before the job-count cap. Server RSS peaked at
408.0 MiB for this test. Both queues drained to zero waiting bytes.
These figures cover the isolated mock server, including the HTTP runtime.

## Local real-model verification

An independent rootless Docker build used the exact
`5c098c29ec1117f168d4ed17b767885a70c87eb5` profile on `linux/amd64`.
The hash-locked install passed
`pip check`. With `--network none`, an 8 GiB memory cap and zero swap, the
container reached readiness in 11.2 seconds and returned `401` without a bearer
token. A separate authorized loopback test used the same image and pinned
weights with pod2notion `af456c6` and md2audio `99a567c`. It produced a
0.936-second MP3 in 29.38 seconds. Replay succeeded after the container stopped.

The following synthetic requests used the exact service code and md2audio
`99a567c` in isolated BF16 runs on an Intel Core i9-12900H.
All successful responses were native 24 kHz mono PCM16 WAV. English references
were 24 kHz and the Mandarin reference was 22.05 kHz.

| Reference → target | Mode | Reference (s) | Synthesis (s) | WAV (s) |
| --- | --- | ---: | ---: | ---: |
| English → English | x-vector | 4.804 | 15.259 | 0.480 |
| English → English | ICL | 5.070 | 201.362 | 0.560 |
| English → Chinese | x-vector | 4.804 | 18.348 | 0.880 |
| English → Chinese | ICL | 5.070 | 209.153 | 0.720 |
| Mandarin → English | x-vector | 5.049 | 36.470 | 0.640 |

Two Mandarin → English ICL requests reached the client deadline with no audio
delivered. The 13.563-second reference reached the 310-second deadline. The
5.049-second reference reached the 600-second deadline. Both used matched
transcripts. The final inference outcome was unknown in each case.

| BF16 scope | Cgroup peak (GiB) | Process RSS peak (GiB) | Min. host MemAvailable (GiB) |
| --- | ---: | ---: | ---: |
| Four English-reference cases and first reverse ICL attempt | 2.15 | 2.91 | 13.42 |
| Short reverse ICL attempt | 6.15 | 7.51 | 10.60 |
| Reverse x-vector | 2.50 | 2.91 | 15.35 |

Each scope used a four-core CPU quota, an 8 GiB memory cap and zero swap.
Warm checkpoint pages can count toward process RSS and be charged outside
the cgroup. No GB10 or other LAN host was used.

Arm64 execution and production throughput are untested. Production rollout
remains pending under [#144](https://github.com/RyderFreeman4Logos/gb10-services/issues/144).
It requires an approved deployment target, authorized consumer access, and
before/after production measurements for the selected topology.
