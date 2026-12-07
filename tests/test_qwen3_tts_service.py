import asyncio
import base64
import hashlib
import importlib.util
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

PROFILE = Path(__file__).resolve().parents[1] / "profile" / "qwen3-tts-0.6b-base"
sys.path.insert(0, str(PROFILE))
import qwen_engine
import speech_service as service
sys.path.pop(0)

SCOPE = b"test-bearer-for-synthetic-requests-only"
SHARED = os.environ.get("GB10_TTS_SHARED_FIXTURE_DIR")
HAS_HTTP = importlib.util.find_spec("aiohttp") is not None
HAS_NUMPY = importlib.util.find_spec("numpy") is not None


def wav_bytes(value=4096, *, rate=8000, frames=None):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        pcm = struct.pack("<hh", value, -value) * ((frames or (rate * 3)) // 2)
        wav.writeframes(pcm)
    return output.getvalue()


def payload(reference=None, **fields):
    raw = reference if reference is not None else wav_bytes()
    return {
        "model": service.MODEL,
        "task_type": "Base",
        "input": "  跨语言 Hello  ",
        "language": "Chinese",
        "x_vector_only_mode": True,
        "response_format": "wav",
        "ref_audio": service.WAV_PREFIX + base64.b64encode(raw).decode(),
        **fields,
    }


def parse(request):
    return service.parse_request(json.dumps(request).encode())


class ValidationTests(unittest.TestCase):
    def test_exact_text_and_reference(self):
        raw = wav_bytes(rate=44100)
        request = payload(raw, x_vector_only_mode=False, ref_text="  Exact source.\n")
        speech = parse(request)
        self.assertEqual(speech.text, request["input"])
        self.assertEqual(speech.ref_text, request["ref_text"])
        self.assertEqual(speech.rate, 44100)
        self.assertEqual(speech.ref_digest, hashlib.sha256(raw).digest())

    def test_explicit_validation(self):
        cases = [
            (payload(model="other"), "capability_unsupported"),
            (payload(language="Auto"), "capability_unsupported"),
            (payload(x_vector_only_mode="false"), "capability_unsupported"),
            (payload(x_vector_only_mode=False), "capability_unsupported"),
            (payload(ref_text="unused"), "capability_unsupported"),
            (payload(voice="advisory speaker"), "invalid_request"),
            (payload(input="🌍" * 501), "invalid_request"),
            (payload(input="\ud800"), "invalid_request"),
            (payload(ref_audio="https://example.invalid/reference.wav"), "capability_unsupported"),
            (payload(ref_audio="/model/ref.wav"), "capability_unsupported"),
            (payload(ref_audio=service.WAV_PREFIX + "###"), "invalid_reference"),
            (payload(wav_bytes()[:-2]), "invalid_reference"),
            (payload(wav_bytes(frames=23998)), "invalid_reference"),
            (payload(wav_bytes(rate=96000)), "capability_unsupported"),
            (payload(wav_bytes(0)), "invalid_reference"),
            (payload(wav_bytes(32767)), "invalid_reference"),
        ]
        for request, expected in cases:
            with self.subTest(expected=expected), self.assertRaises(service.RequestError) as failure:
                parse(request)
            self.assertEqual(failure.exception.code, expected)
        with self.assertRaisesRegex(service.RequestError, "Duplicate"):
            service.parse_request(b'{"model":"first","model":"second"}')

    def test_cgroup_requires_exact_cap_and_zero_swap(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for file, value in (("memory.max", service.CONTAINER_MEMORY), ("memory.swap.max", 0),
                                ("memory.swap.current", 0)):
                (path / file).write_text(str(value))
            service.verify_cgroup(path)
            (path / "memory.swap.max").write_text("max")
            with self.assertRaises(SystemExit):
                service.verify_cgroup(path)


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_episode_fifo_cancellation_and_retry(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        calls = []

        def synthesize(speech):
            calls.append(speech.text)
            if len(calls) == 1:
                loop.call_soon_threadsafe(started.set)
                if not release.wait(5):
                    raise RuntimeError
            return speech.ref_digest

        request = parse(payload())
        episode = [
            parse(payload(wav_bytes(512 + index), input=str(index)))
            for index in range(384)
        ]
        self.assertEqual(len({speech.ref_digest for speech in episode}), 384)
        queue = service.SpeechQueue(synthesize, lambda: self.fail("unexpected stall"), jobs=384)
        worker = asyncio.create_task(queue.run())
        try:
            expires = loop.time() + 10
            active = queue.submit(request, expires)
            await asyncio.wait_for(started.wait(), 2)
            waiting = [queue.submit(speech, expires) for speech in episode]
            self.assertEqual(len(calls), 1)
            self.assertEqual(queue.waiting_bytes, 384 * len(request.pcm))
            with self.assertRaises(service.RequestError) as full:
                queue.submit(request, expires)
            self.assertEqual(full.exception.code, "overloaded")
            waiting[212].cancel()
            queue.remove(waiting[212])
            retried = queue.submit(parse(payload(input="retry")), expires)
            release.set()
            await asyncio.wait_for(asyncio.gather(active, *waiting, retried, return_exceptions=True), 5)
            self.assertEqual(calls, [request.text] + [str(i) for i in range(384) if i != 212] + ["retry"])
            self.assertEqual(await retried, request.ref_digest)
            self.assertEqual(queue.waiting_bytes, 0)
        finally:
            release.set()
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_byte_limit_and_timeout_fence_active_worker(self):
        loop = asyncio.get_running_loop()
        release = threading.Event()
        started = asyncio.Event()
        stalled = asyncio.Event()
        calls = []

        def synthesize(speech):
            calls.append(speech)
            loop.call_soon_threadsafe(started.set)
            release.wait(3)
            return b"synthesis"

        req = parse(payload())
        queue = service.SpeechQueue(synthesize, stalled.set, byte_limit=len(req.pcm))
        worker = asyncio.create_task(queue.run())
        try:
            active = queue.submit(req, loop.time() + 0.25)
            await asyncio.wait_for(started.wait(), 1)
            waiting = queue.submit(req, loop.time() + 5)
            with self.assertRaises(service.RequestError) as full:
                queue.submit(req, loop.time() + 5)
            self.assertEqual(full.exception.code, "overloaded")
            active.cancel()
            await asyncio.wait_for(stalled.wait(), 2)
            self.assertEqual((await waiting).code, "not_ready")
            self.assertEqual(len(calls), 1)
            self.assertFalse(queue.healthy)
            self.assertEqual(queue.waiting_bytes, 0)
        finally:
            release.set()
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


class FakeSDK:
    def __init__(self):
        self.prompts = []
        self.calls = []
        self.rate = 24000
        self.truncated = False

    def create_voice_clone_prompt(self, *, ref_audio, ref_text, x_vector_only_mode):
        samples, rate = ref_audio
        prompt = (hashlib.sha256(samples.tobytes()).digest(), rate, ref_text, x_vector_only_mode)
        self.prompts.append(prompt)
        return [prompt]

    def generate_voice_clone(self, *, text, language, voice_clone_prompt, non_streaming_mode, max_new_tokens):
        import numpy as np

        prompt, = voice_clone_prompt
        self.calls.append((text, language, prompt, non_streaming_mode))
        frames = (max_new_tokens - 1) * qwen_engine.SAMPLES_PER_CODEC_FRAME if self.truncated else 1920
        signal = int.from_bytes(prompt[0][:2], "little") / 65536
        return [np.full(frames, signal, dtype=np.float32)], self.rate


@unittest.skipUnless(HAS_NUMPY, "NumPy required for the mock SDK")
class AdapterTests(unittest.TestCase):
    def test_cache_identity_and_expiration(self):
        sdk = FakeSDK()
        engine = qwen_engine.QwenEngine(sdk)
        xvector = parse(payload())
        icl = parse(payload(x_vector_only_mode=False, ref_text=" source "))
        edited = parse(payload(x_vector_only_mode=False, ref_text="source"))
        with patch.object(qwen_engine.time, "monotonic", return_value=100):
            a = engine.synthesize(xvector)
            self.assertEqual(a, engine.synthesize(xvector))
            self.assertEqual(len(sdk.prompts), 1)
            engine.synthesize(icl)
            engine.synthesize(edited)
            self.assertEqual(len(sdk.prompts), 3)
            with patch.object(qwen_engine, "MODEL_REVISION", "new-pinned-revision"):
                engine.synthesize(xvector)
            qwen_engine.QwenEngine(sdk).synthesize(xvector)
            self.assertEqual(len(sdk.prompts), 5)
        with patch.object(qwen_engine.time, "monotonic", return_value=100 + qwen_engine.PROMPT_TTL):
            self.assertEqual(a, engine.synthesize(xvector))
            self.assertEqual(len(sdk.prompts), 6)
            self.assertEqual(len(engine.prompts), 1)

    def test_truncation_and_non_native_output_are_errors_without_cache(self):
        sdk = FakeSDK()
        engine = qwen_engine.QwenEngine(sdk)
        req = parse(payload())
        sdk.truncated = True
        with self.assertRaises(service.RequestError) as error:
            engine.synthesize(req)
        self.assertEqual(error.exception.code, "audio_truncated")
        self.assertFalse(engine.prompts)
        sdk.truncated = False
        sdk.rate = 16000
        with self.assertRaises(service.RequestError) as error:
            engine.synthesize(req)
        self.assertEqual(error.exception.code, "backend_failure")
        self.assertFalse(engine.prompts)


@unittest.skipUnless(HAS_HTTP, "aiohttp required for hermetic HTTP tests")
class HTTPTests(unittest.IsolatedAsyncioTestCase):
    async def start_app(self, engine):
        from aiohttp.test_utils import TestClient, TestServer

        self.queue = service.SpeechQueue(engine, lambda: self.fail("unexpected stall"))
        client = TestClient(TestServer(service.make_app(SCOPE, self.queue), handler_cancellation=True,
                                       auto_decompress=False, lingering_time=0))
        self.addAsyncCleanup(client.close)
        await client.start_server()
        return client

    async def test_rejections_and_readiness(self):
        def synthesize(_speech):
            raise service.RequestError("audio_truncated", "Generation stopped at its limit.")

        client = await self.start_app(synthesize)
        headers = {"Authorization": "Bearer " + SCOPE.decode()}
        async with client.get("/readyz") as res:
            self.assertEqual(res.status, 200)
        async with client.post("/v1/audio/speech", json=payload()) as res:
            self.assertEqual(res.status, 401)
        async with client.post("/v1/audio/speech", json=payload(language="en"), headers=headers) as res:
            self.assertEqual(res.status, 422)
        async with client.post("/v1/audio/speech", json=payload(), headers=headers) as res:
            self.assertEqual(res.status, 502)
            self.assertEqual((await res.json())["error"]["code"], "audio_truncated")
            self.assertEqual(res.headers["Cache-Control"], "no-store")

    async def test_disconnect_frees_waiting_capacity(self):
        loop = asyncio.get_running_loop()
        active = asyncio.Event()
        release = threading.Event()

        def synthesize(_speech):
            loop.call_soon_threadsafe(active.set)
            release.wait(3)
            return wav_bytes(rate=24000)

        client = await self.start_app(synthesize)
        self.queue.jobs = 1
        headers = {"Authorization": "Bearer " + SCOPE.decode()}
        first = asyncio.create_task(client.post("/v1/audio/speech", json=payload(), headers=headers))
        waiting = None
        try:
            await asyncio.wait_for(active.wait(), 1)
            waiting = asyncio.create_task(client.post("/v1/audio/speech", json=payload(), headers=headers))
            async with asyncio.timeout(1):
                while not self.queue.waiting:
                    await asyncio.sleep(0.01)
            async with client.post("/v1/audio/speech", json=payload(), headers=headers) as res:
                self.assertEqual(res.status, 429)
                self.assertEqual(res.headers["Retry-After"], "10")
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            async with asyncio.timeout(1):
                while self.queue.waiting:
                    await asyncio.sleep(0.01)
            self.assertEqual(self.queue.waiting_bytes, 0)
        finally:
            release.set()
            async with await first as response:
                self.assertEqual(response.status, 200)

    async def test_eager_uploads_wait_behind_bounded_readers(self):
        with patch.object(service, "UPLOAD_LIMIT", 2):
            client = await self.start_app(lambda _: wav_bytes(rate=24000))
        headers = {"Authorization": "Bearer " + SCOPE.decode(), "Content-Type": "application/json"}
        self.queue.jobs = 4
        allow_bodies = asyncio.Event()
        started = asyncio.Event()
        seen = 0

        async def held_body():
            nonlocal seen
            body = json.dumps(payload()).encode()
            yield body[:256]
            seen += 1
            if seen == 2:
                started.set()
            await allow_bodies.wait()
            yield body[256:]

        async def request(data):
            async with client.post("/v1/audio/speech", data=data, headers=headers) as response:
                await response.read()
                return response.status

        held = [asyncio.create_task(request(held_body())) for _ in range(2)]
        waiting = []
        try:
            await asyncio.wait_for(started.wait(), 1)
            for _ in range(2):
                waiting.append(asyncio.create_task(request(json.dumps(payload()).encode())))
            await asyncio.sleep(0.05)
            self.assertFalse(any(task.done() for task in waiting))
            self.assertEqual(await request(json.dumps(payload()).encode()), 429)
        finally:
            allow_bodies.set()
            self.assertEqual(await asyncio.gather(*held, *waiting), [200] * 4)

    async def test_slow_upload_cannot_entangle_faster_request(self):
        first_upload_started = asyncio.Event()
        finish_first_upload = asyncio.Event()

        def synthesize(speech):
            sample, = struct.unpack_from("<h", speech.pcm)
            return wav_bytes(sample, rate=24000)

        client = await self.start_app(synthesize)
        headers = {"Authorization": "Bearer " + SCOPE.decode(), "Content-Type": "application/json"}
        first = json.dumps(payload(wav_bytes(128))).encode()

        async def delayed_body():
            yield first[:256]
            first_upload_started.set()
            await finish_first_upload.wait()
            yield first[256:]

        async def request(data):
            async with client.post("/v1/audio/speech", data=data, headers=headers) as response:
                self.assertEqual(response.status, 200)
                with wave.open(io.BytesIO(await response.read()), "rb") as audio:
                    return struct.unpack("<h", audio.readframes(1))[0]

        pending = asyncio.create_task(request(delayed_body()))
        try:
            await asyncio.wait_for(first_upload_started.wait(), 1)
            self.assertEqual(await request(json.dumps(payload(wav_bytes(256))).encode()), 256)
            self.assertFalse(pending.done())
        finally:
            finish_first_upload.set()
            self.assertEqual(await asyncio.wait_for(pending, 2), 128)

    @unittest.skipUnless(SHARED and HAS_NUMPY, "coordinator fixtures and NumPy required")
    async def test_shared_plans_over_http_through_mock_sdk(self):
        sdk = FakeSDK()
        client = await self.start_app(qwen_engine.QwenEngine(sdk).synthesize)
        headers = {"Authorization": "Bearer " + SCOPE.decode()}
        for target, language in (("zh", "Chinese"), ("en", "English")):
            folder = Path(SHARED)
            plan = json.loads((folder / f"plan-{target}.json").read_text())
            requests = []
            for segment in plan["segments"]:
                ref = segment["reference"]
                raw = (folder / ref["audio_path"]).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), ref["sha256"])
                fields = {} if ref["mode"] == "xvector" else {"ref_text": ref["text"]}
                requests.append(payload(raw, input=segment["text"], language=language,
                                        x_vector_only_mode=ref["mode"] == "xvector", **fields))

            async def synthesize(request):
                async with client.post("/v1/audio/speech", json=request, headers=headers) as res:
                    self.assertEqual(res.status, 200)
                    self.assertEqual(res.content_type, "audio/wav")
                    self.assertEqual(res.headers["X-Model-Revision"], service.MODEL_REVISION)
                    with wave.open(io.BytesIO(await res.read()), "rb") as audio:
                        self.assertEqual((audio.getframerate(), audio.getsampwidth(), audio.getnchannels()),
                                         (24000, 2, 1))
                        return audio.readframes(audio.getnframes())

            output = await asyncio.gather(*(synthesize(req) for req in requests))
            by_reference = {}
            for request, pcm in zip(requests, output):
                if request["ref_audio"] in by_reference:
                    self.assertEqual(pcm, by_reference[request["ref_audio"]])
                by_reference[request["ref_audio"]] = pcm
            self.assertEqual(len(set(by_reference.values())), 3)
            self.assertEqual(len(sdk.prompts), 3)
            self.assertCountEqual([(text, lang, prompt[2], prompt[3], nonstream)
                                   for text, lang, prompt, nonstream in sdk.calls[-4:]],
                                  [(req["input"], language, req.get("ref_text"),
                                    req["x_vector_only_mode"], True) for req in requests])
