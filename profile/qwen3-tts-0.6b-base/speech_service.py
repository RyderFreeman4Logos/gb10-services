"""Private reference-conditioned speech endpoint for one authorized scope."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import io
import json
import logging
import os
import re
import struct
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path
from sys import byteorder

MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
MODEL_REVISION = "5d83992436eae1d760afd27aff78a71d676296fc"
LANGUAGES = ("Chinese", "English")
WAV_PREFIX = "data:audio/wav;base64,"
BODY_LIMIT = 4 * 1024**2
TEXT_LIMIT = 500
OUTPUT_RATE = 24000
CONTAINER_MEMORY = 8 * 1024**3
UPLOAD_TIMEOUT = 30
UPLOAD_LIMIT = 16
QUEUE_JOBS = 512
QUEUE_BYTES = 256 * 1024**2
DEADLINE = 24 * 60 * 60
RETRY_AFTER = 10
ERROR_STATUS = {
    "unauthorized": 401,
    "invalid_request": 400,
    "unsupported_media_type": 415,
    "body_too_large": 413,
    "capability_unsupported": 422,
    "invalid_reference": 422,
    "overloaded": 429,
    "backend_failure": 502,
    "audio_truncated": 502,
    "not_ready": 503,
    "deadline_exceeded": 504,
    "upload_timeout": 408,
}


class RequestError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class SpeechRequest:
    text: str
    language: str
    xvector: bool
    ref_text: str | None
    pcm: bytes
    rate: int
    channels: int
    ref_digest: bytes


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RequestError("invalid_request", "Duplicate JSON field.")
        result[key] = value
    return result


def checked_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > TEXT_LIMIT:
        raise RequestError("invalid_request", "Text must have 1 to 500 Unicode characters.")
    if any((ord(char) < 32 and char not in "\t\r\n") or 0xD800 <= ord(char) <= 0xDFFF
           for char in value):
        raise RequestError("invalid_request", "Text contains an invalid character.")
    return value


def read_reference(uri):
    if not isinstance(uri, str) or not uri.startswith(WAV_PREFIX):
        raise RequestError("capability_unsupported", "Reference must be an audio/wav base64 data URI.")
    try:
        raw = base64.b64decode(uri[len(WAV_PREFIX):], validate=True)
        if len(raw) < 12 or struct.unpack_from("<I", raw, 4)[0] + 8 != len(raw):
            raise ValueError
        with wave.open(io.BytesIO(raw)) as wav:
            channels, width, rate, frames, _, _ = wav.getparams()
            if width != 2 or channels not in (1, 2) or not 8000 <= rate <= 48000:
                raise RequestError("capability_unsupported", "Use mono or stereo PCM16 WAV at 8–48 kHz.")
            if not 3 * rate <= frames <= 15 * rate:
                raise RequestError("invalid_reference", "Reference duration must be 3–15 seconds.")
            pcm = wav.readframes(frames + 1)
            if len(pcm) != frames * channels * width:
                raise ValueError
    except (binascii.Error, ValueError, EOFError, wave.Error):
        raise RequestError("invalid_reference", "Malformed reference WAV.") from None

    samples = array("h", pcm)
    if byteorder != "little":
        samples.byteswap()
    clipped = samples.count(-32768) + samples.count(32767)
    if max(samples) - min(samples) < 64 or clipped * 5 >= len(samples):
        raise RequestError("invalid_reference", "Reference has no usable signal or excessive clipping.")
    return pcm, rate, channels, hashlib.sha256(raw).digest()


def parse_request(body):
    try:
        request = json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise RequestError("invalid_request", "Expected a UTF-8 JSON object.") from None
    required = {"model", "input", "task_type", "language", "ref_audio", "x_vector_only_mode", "response_format"}
    if not isinstance(request, dict) or not required <= request.keys() <= required | {"ref_text"}:
        raise RequestError("invalid_request", "Missing or unsupported request fields.")
    if (request["model"] != MODEL or request["task_type"] != "Base"
            or request["response_format"] != "wav" or request["language"] not in LANGUAGES):
        raise RequestError("capability_unsupported", "Use the pinned Base model, Chinese or English, and WAV.")
    text = checked_text(request["input"])
    xvector = request["x_vector_only_mode"]
    if type(xvector) is not bool or xvector == ("ref_text" in request):
        raise RequestError("capability_unsupported", "Set an explicit mode and supply ref_text only for ICL.")
    ref_text = None if xvector else checked_text(request["ref_text"])
    return SpeechRequest(text, request["language"], xvector, ref_text, *read_reference(request["ref_audio"]))


class SpeechQueue:
    def __init__(self, synthesize, on_stall, *, jobs=QUEUE_JOBS, byte_limit=QUEUE_BYTES, deadline=DEADLINE):
        self.synthesize = synthesize
        self.on_stall = on_stall
        self.jobs = jobs
        self.byte_limit = byte_limit
        self.deadline = deadline
        self.waiting = {}
        self.waiting_bytes = 0
        self.wakeup = asyncio.Event()
        self.healthy = True

    def submit(self, speech, expires):
        if not self.healthy:
            raise RequestError("not_ready", "Speech worker is unavailable.")
        size = len(speech.pcm)
        if len(self.waiting) >= self.jobs or self.waiting_bytes + size > self.byte_limit:
            raise RequestError("overloaded", "Speech queue is full.")
        future = asyncio.get_running_loop().create_future()
        self.waiting[future] = (speech, expires)
        self.waiting_bytes += size
        self.wakeup.set()
        return future

    def remove(self, future):
        entry = self.waiting.pop(future, None)
        if entry is not None:
            self.waiting_bytes -= len(entry[0].pcm)
        return entry

    async def run(self):
        while self.healthy:
            await self.wakeup.wait()
            while self.waiting and self.healthy:
                future = next(iter(self.waiting))
                speech, expires = self.remove(future)
                if not future.done():
                    await self.run_one(future, speech, expires)
                del speech, future
            self.wakeup.clear()

    async def run_one(self, future, speech, expires):
        remaining = expires - asyncio.get_running_loop().time()
        if remaining <= 0:
            future.set_result(RequestError("deadline_exceeded", "Speech request deadline expired."))
            return
        timeout = asyncio.timeout_at(expires)
        try:
            async with timeout:
                result = await asyncio.to_thread(self.synthesize, speech)
        except TimeoutError:
            result = RequestError("backend_failure", "Synthesis failed.")
            if timeout.expired():
                result = RequestError("deadline_exceeded", "Speech request deadline expired.")
                self.healthy = False
                for pending in list(self.waiting):
                    self.remove(pending)
                    if not pending.done():
                        pending.set_result(RequestError("not_ready", "Speech worker is unavailable."))
                self.on_stall()
        except RequestError as error:
            result = RequestError(error.code, error.message)
        except Exception:
            result = RequestError("backend_failure", "Synthesis failed.")
        if not future.done():
            future.set_result(result)


def make_app(token, queue):
    from aiohttp import web

    def fail(error):
        headers = {}
        if error.code == "unauthorized":
            headers["WWW-Authenticate"] = "Bearer"
        if error.code in ("overloaded", "not_ready"):
            headers["Retry-After"] = str(RETRY_AFTER)
        response = web.json_response(
            {"error": {"message": error.message, "type": error.code, "code": error.code}},
            status=ERROR_STATUS[error.code], headers={**headers, "Cache-Control": "no-store"},
        )
        response.force_close()
        return response

    uploads = 0
    readers = asyncio.Semaphore(UPLOAD_LIMIT)

    async def read_body(request):
        body = bytearray()
        async for chunk in request.content.iter_chunked(65536):
            if len(body) + len(chunk) > BODY_LIMIT:
                raise RequestError("body_too_large", "Request body exceeds 4 MiB.")
            body.extend(chunk)
        return body

    async def speech_endpoint(request):
        nonlocal uploads
        loop = asyncio.get_running_loop()
        expires = loop.time() + queue.deadline
        try:
            auth = request.headers.getall("Authorization", [])
            if len(auth) != 1 or not hmac.compare_digest(
                auth[0].encode("utf-8", "surrogateescape"), b"Bearer " + token
            ):
                raise RequestError("unauthorized", "Bearer authentication required.")
            if not queue.healthy:
                raise RequestError("not_ready", "Speech worker is unavailable.")
            if (request.content_type != "application/json"
                    or request.headers.get("Content-Encoding", "identity") != "identity"):
                raise RequestError("unsupported_media_type", "Use uncompressed application/json.")
            if request.content_length is not None and request.content_length > BODY_LIMIT:
                raise RequestError("body_too_large", "Request body exceeds 4 MiB.")
            if uploads + len(queue.waiting) >= queue.jobs:
                raise RequestError("overloaded", "Speech queue is full.")
            uploads += 1
            try:
                async with asyncio.timeout_at(min(expires, loop.time() + UPLOAD_TIMEOUT)):
                    async with readers:
                        # Request.read() would retain the body for the entire queue wait.
                        speech = parse_request(await read_body(request))
                future = queue.submit(speech, expires)
                del speech
            except TimeoutError:
                raise RequestError("upload_timeout", "Request body upload timed out.") from None
            finally:
                uploads -= 1
            try:
                async with asyncio.timeout_at(expires):
                    audio = await future
            except TimeoutError:
                raise RequestError("deadline_exceeded", "Speech request deadline expired.") from None
            finally:
                queue.remove(future)
            if isinstance(audio, RequestError):
                raise audio
        except RequestError as error:
            return fail(error)
        response = web.Response(body=audio, content_type="audio/wav", headers={
            "X-Model-Revision": MODEL_REVISION, "Cache-Control": "no-store",
        })
        response.force_close()
        return response

    async def ready(_request):
        if not queue.healthy:
            return fail(RequestError("not_ready", "Speech worker is unavailable."))
        return web.json_response({"status": "ready"})

    async def worker(_app):
        task = asyncio.create_task(queue.run())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app = web.Application()
    app.router.add_post("/v1/audio/speech", speech_endpoint)
    app.router.add_get("/readyz", ready)
    app.cleanup_ctx.append(worker)
    return app


def verify_cgroup(path):
    if ((path / "memory.max").read_text().strip() != str(CONTAINER_MEMORY)
            or (path / "memory.swap.max").read_text().strip() != "0"
            or (path / "memory.swap.current").read_text().strip() != "0"):
        raise SystemExit("TTS container requires its exact memory cap and disabled swap.")


def main():
    from aiohttp import web
    from qwen_engine import QwenEngine

    verify_cgroup(Path("/sys/fs/cgroup"))
    token = Path("/run/tts-bearer").read_bytes().rstrip(b"\r\n")
    if not re.fullmatch(rb"[A-Za-z0-9._~+/=-]{32,256}", token):
        raise SystemExit("Invalid TTS bearer credential.")

    def on_stall():
        asyncio.get_running_loop().call_later(1, os._exit, 1)

    queue = SpeechQueue(QwenEngine.load(Path("/model")).synthesize, on_stall)
    logging.getLogger("aiohttp.server").disabled = True
    web.run_app(make_app(token, queue), host="0.0.0.0", port=8080, backlog=1024,
                access_log=None, print=None, handler_cancellation=True,
                auto_decompress=False, lingering_time=0, keepalive_timeout=5,
                shutdown_timeout=5)
