import concurrent.futures
import importlib.util
import io
import json
import os
import tempfile
import threading
import time
import tomllib
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

BRIDGE = (
    Path(__file__).resolve().parents[1]
    / "profile/inkling-2-mini-unbound-sglang/text-compat/inkling_bridge.py"
)
spec = importlib.util.spec_from_file_location("inkling_bridge", BRIDGE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
SSE = b'data: {"choices":[{"delta":{"reasoning_content":"test"}}]}\n\ndata: [DONE]\n\n'
QWEN4_SSE = (
    b': keep-alive\r\n\r\n'
    b'data: {"choices":[{"delta":{"reasoning":"test"}}]}\r\n\r\n'
    b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{}"}}]}}]}\n\n'
    b'data: {"choices":[{"delta":{"content":"answer"},"finish_reason":"stop"}]}\n\n'
    b'data: {"choices":[],"usage":{"completion_tokens":7}}\n\ndata: [DONE]\n\n'
)


class Backend(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send(self, data, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.calls.append((self.path, None))
        if self.path == "/metrics":
            self.send(b"", "text/plain")
        elif self.path == "/server_info":
            self.send(b'{"max_req_len":131072,"max_req_input_len":131066}')
        elif self.path == "/v1/models":
            self.send(json.dumps({"data": [
                {"id": self.server.model, "max_model_len": 393216},
            ]}).encode())
        elif self.path == "/health":
            self.send(b'{"status":"ok","max_batch_size":8}')
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length)) if length else None
        self.server.calls.append((self.path, payload))
        if self.server.model in (bridge.QWEN4, bridge.AEON4) and self.path == bridge.CHAT:
            if payload.get("stream"):
                self.send(QWEN4_SSE, "text/event-stream; charset=utf-8")
            else:
                self.send(json.dumps({"choices": [{"message": {
                    "role": "assistant", "reasoning": "test", "content": "answer",
                    "tool_calls": payload.get("tools", []),
                }}]}).encode())
        elif payload and payload.get("stream"):
            self.send(SSE, "text/event-stream")
        elif self.path in ("/v1/tokenize", "/tokenize"):
            self.send(b'{"tokens":[42],"count":1,"max_model_len":393216}')
        else:
            self.send(b'{"ok":true}')


@contextmanager
def serve(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class BridgeTest(unittest.TestCase):
    @contextmanager
    def backend(self, *kind, **options):
        with serve(ThreadingHTTPServer(("127.0.0.1", 0), Backend)) as upstream:
            upstream.calls = []
            upstream.model = bridge.QWEN4 if kind and kind[0] == "qwen4" else bridge.CANONICAL
            if kind and kind[0] == "aeon4":
                upstream.model = bridge.AEON4
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", upstream.server_port, 2, *kind, **options)
            with serve(server) as server:
                yield server.server_port, upstream.calls

    def request(self, port, path, method="GET", payload=None, *, expected=200):
        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            body = None if payload is None else json.dumps(payload).encode()
            conn.request(method, path, body)
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            raw = response.read()
            if expected in (423, 429, 503):
                self.assertEqual(response.getheader("Retry-After"), "60")
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                error = json.loads(raw)["error"]
                if expected in (423, 503):
                    self.assertEqual(error["type"], "server_error")
                    self.assertEqual(error["code"], "maintenance")
                else:
                    self.assertEqual(error["type"], "rate_limit_error")
            return response.getheader("Content-Type"), raw
        finally:
            conn.close()

    def test_tensorfold_catalog_and_health_use_native_metadata(self):
        with self.backend("tensorfold") as (port, calls):
            _, raw = self.request(port, "/v1/models")
            cards = json.loads(raw)["data"]
            self.assertEqual([card["id"] for card in cards], list(bridge.MODELS))
            self.assertEqual({card["context_length"] for card in cards}, {393216})
            _, raw = self.request(port, "/get_model_info")
            self.assertEqual(json.loads(raw)["max_model_len"], 393216)
            _, raw = self.request(port, "/health_generate")
            self.assertEqual(json.loads(raw)["max_batch_size"], 8)
            self.assertEqual([path for path, _ in calls], ["/v1/models", "/v1/models", "/health"])

    def test_tensorfold_max_translation_and_streaming(self):
        with self.backend("tensorfold") as (port, calls):
            content_type, body = self.request(port, bridge.CHAT, "POST", {
                "model": bridge.CANONICAL + "-max",
                "reasoning_effort": "low",
                "thinking_token_budget": 65000,
                "max_completion_tokens": 100000,
                "stream": True,
            })
            self.assertEqual(content_type, "text/event-stream")
            self.assertEqual(body, SSE)
            _, payload = calls[-1]
            self.assertEqual(payload["model"], bridge.CANONICAL)
            self.assertEqual(payload["reasoning_effort"], "max")
            self.assertEqual(payload["thinking_budget"], 32768)
            self.assertEqual(payload["max_tokens"], 50000)
            self.assertNotIn("thinking_token_budget", payload)
            self.assertEqual(payload["temperature"], 0.6)

            self.request(port, bridge.RESPONSES, "POST", {
                "model": bridge.CANONICAL + "-max",
                "max_output_tokens": 100000,
                "max_tokens": 20000,
                "custom_params": {"inkling_thinking_budget": 4096},
            })
            _, payload = calls[-1]
            self.assertEqual(payload["reasoning"]["effort"], "max")
            self.assertEqual(payload["thinking_budget"], 4096)
            self.assertEqual(payload["max_output_tokens"], 20000)
            self.assertNotIn("custom_params", payload)

            self.request(port, "/v1/responses/resp-example/cancel", "POST")
            self.assertEqual(calls[-1], ("/v1/responses/resp-example/cancel", None))
            _, raw = self.request(port, "/v1/tokenize", "POST", {"model": "aeon"})
            self.assertEqual(json.loads(raw)["tokens"], [42])
            self.assertEqual(calls[-1][1]["model"], bridge.CANONICAL)

    def test_legacy_medium_uses_inkling_max_on_both_generation_routes(self):
        with self.backend("tensorfold") as (port, calls):
            for path, effort_field in (
                (bridge.CHAT, {"reasoning_effort": "medium"}),
                (bridge.RESPONSES, {"reasoning": {"effort": "medium"}}),
            ):
                with self.subTest(path=path):
                    self.request(port, path, "POST", {
                        "model": bridge.LEGACY + "-medium",
                        **effort_field,
                        **dict(zip(bridge.OLD_GUARD_FIELDS, bridge.OLD_GUARD_SAMPLING["medium"])),
                    })
                    _, legacy_payload = calls[-1]
                    self.request(port, path, "POST", {
                        "model": bridge.CANONICAL + "-max",
                        **effort_field,
                    })
                    _, max_payload = calls[-1]
                    self.assertEqual(legacy_payload, max_payload)

    def test_default_backend_keeps_sglang_metadata_and_request_contract(self):
        with self.backend() as (port, calls):
            _, raw = self.request(port, "/v1/models")
            cards = json.loads(raw)["data"]
            self.assertEqual(cards[0]["max_model_len"], 131072)
            self.assertEqual(cards[0]["max_input_tokens"], 131066)
            self.assertEqual([path for path, _ in calls], ["/v1/models", "/metrics", "/server_info"])
            self.request(port, bridge.CHAT, "POST", {
                "model": bridge.CANONICAL + "-max",
                "thinking_token_budget": 50000,
            })
            _, payload = calls[-1]
            self.assertEqual(payload["thinking_token_budget"], 50000)
            self.assertNotIn("thinking_budget", payload)
            self.assertNotIn("max_tokens", payload)

    def test_aeon4_identity_budget_and_aliases(self):
        with self.backend("aeon4", 393216, None, 400000) as (port, calls):
            _, raw = self.request(port, "/v1/models")
            cards = json.loads(raw)["data"]
            self.assertEqual({c["root"] for c in cards}, {bridge.AEON4})
            self.assertEqual({c["id"] for c in cards}, {bridge.AEON4, *bridge.QWEN4_MODELS})
            _, raw = self.request(port, "/get_model_info")
            self.assertEqual(json.loads(raw)["served_model_name"], bridge.AEON4)
            for name in (bridge.AEON4, bridge.QUALITY_MODEL, bridge.LEGACY + "-none", bridge.EXPERIMENT_MODEL):
                self.request(port, bridge.CHAT, "POST", {
                    "model": name, "messages": [{"role": "user", "content": "test"}],
                    "temperature": 0.3, "max_tokens": 129, "extra_body": {"enable_thinking": False},
                })
                self.assertEqual(calls[-2][1]["model"], bridge.AEON4)
                self.assertEqual(calls[-1][1]["model"], bridge.AEON4)
                raw = name == bridge.EXPERIMENT_MODEL
                self.assertEqual(calls[-1][1]["max_tokens"], 129 if raw else 393215)
                self.assertEqual(calls[-1][1]["temperature"], 0.3 if raw else 1.0)
                self.assertEqual(calls[-1][1].get("thinking_token_budget"), None if raw else 262143)
            for name in (bridge.QWEN4, bridge.AEON4):
                self.request(port, "/v1/tokenize", "POST", {"model": name, "prompt": "x"})
                self.assertEqual(calls[-1][0], "/tokenize")
                self.assertEqual(calls[-1][1]["model"], bridge.AEON4)
        with self.backend("qwen4") as (port, _):
            self.request(port, bridge.CHAT, "POST", {"model": bridge.AEON4}, expected=404)

    def test_aeon4_sixteen_sessions_preserve_generation_limits(self):
        # Hold wave one inside a fake engine. Count actual HTTP requests, not
        # just calls into the reservation arithmetic.
        resume = threading.Event()
        observed = []

        class BatchBackend(Backend):
            def do_POST(self):
                if self.path == "/tokenize":
                    self.rfile.read(int(self.headers["Content-Length"]))
                    self.send(b'{"count":20480,"max_model_len":1048576}')
                    return
                observed.append(self.path)
                resume.wait(10)
                super().do_POST()

        def client(i):
            path, fields = (
                (bridge.CHAT, {"messages": [{"role": "user", "content": "test"}]}),
                (bridge.RESPONSES, {"input": "test"}),
                ("/v1/completions", {"prompt": "test"}),
            )[i % 3]
            model = bridge.QUALITY_MODEL if i % 2 else bridge.EXPERIMENT_MODEL
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=12)
            try:
                conn.request("POST", path, json.dumps(dict(fields, model=model, max_tokens=393216)))
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()

        with serve(ThreadingHTTPServer(("127.0.0.1", 0), BatchBackend)) as engine:
            engine.socket.listen(32)
            engine.model = bridge.AEON4
            engine.calls = []
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", engine.server_port,
                                        12, "aeon4", 1048576, None, 1653760)
            self.assertGreaterEqual(server.request_queue_size, 18)
            with serve(server), concurrent.futures.ThreadPoolExecutor(16) as pool:
                jobs = [pool.submit(client, i) for i in range(16)]
                try:
                    end = time.monotonic() + 5
                    while time.monotonic() < end:
                        if (len(observed), len(server.ingress.waiters), len(server.reservations.waiters)) == (8, 6, 2):
                            break
                        time.sleep(0.01)
                    self.assertEqual(len(observed), 8)
                    self.assertEqual(len(server.ingress.waiters), 6)
                    self.assertEqual(len(server.reservations.waiters), 2)
                    self.assertEqual(server.reservations.available, 1653760 - 8 * 82 * 1088)
                finally:
                    resume.set()
                self.assertEqual([job.result() for job in jobs], [200] * 16)
            self.assertEqual(len(engine.calls), 16)
            for path, data in engine.calls:
                self.assertEqual(data["max_output_tokens" if path == bridge.RESPONSES else "max_tokens"], 393216)
                if path != "/v1/completions":
                    self.assertEqual(data["thinking_token_budget"], 262144)
            self.assertEqual(server.reservations.available, 1653760)
            self.assertEqual(server.ingress.available, 10)

    def test_aeon4_large_waiter_fifo_cancel_and_timeout(self):
        pool = bridge.Reservations(1653760, paged=True)
        # A long ingress wait plus tokenization can already have consumed
        # the shared deadline even if KV is free when tokenization finishes.
        with self.assertRaises(bridge.CapacityError):
            pool.acquire(1048576, 256, time.monotonic() - 1)
        self.assertEqual((pool.available, pool.slots), (1653760, 8))
        weight = pool.acquire(1048576, 256)
        self.assertEqual(weight, 966 * 1088)
        with self.assertRaises(bridge.CapacityError):
            pool.acquire(1048576, 256, time.monotonic() + 0.01)
        self.assertEqual(pool.waiters, [])
        queued = threading.Event()
        with concurrent.futures.ThreadPoolExecutor(1) as worker:
            pending = worker.submit(pool.acquire, 1048576, 256, time.monotonic() + 3, queued.set)
            try:
                self.assertTrue(queued.wait(1))
                # A later small job cannot bypass a waiting full window.
                with self.assertRaises(bridge.CapacityError):
                    pool.acquire(256, 128, time.monotonic() + 0.01)
                self.assertFalse(pending.done())
            finally:
                pool.release(weight)
            self.assertEqual(pending.result(), weight)
        with self.assertRaises(bridge.ClientDisconnected):
            pool.acquire(1048576, 256, time.monotonic() + 1, mock.Mock(side_effect=bridge.ClientDisconnected))
        self.assertEqual(pool.waiters, [])
        pool.release(weight)
        self.assertEqual((pool.available, pool.slots), (1653760, 8))

    def test_aeon4_header_checks_precede_ingress_and_idle_half_close_works(self):
        import socket

        with serve(ThreadingHTTPServer(("127.0.0.1", 0), Backend)) as engine:
            engine.model = bridge.AEON4
            engine.calls = []
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", engine.server_port,
                                        2, "aeon4", 393216, None, 400000)
            with serve(server):
                with mock.patch.object(server.ingress, "take", side_effect=AssertionError) as take:
                    for headers, expected in [({}, 411), ({"Content-Length": "-1"}, 400),
                                              ({"Transfer-Encoding": "chunked"}, 400),
                                              ({"Content-Length": str(bridge.BODY_LIMIT + 1)}, 413)]:
                        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                        conn.putrequest("POST", bridge.CHAT)
                        for k, v in headers.items():
                            conn.putheader(k, v)
                        conn.endheaders()
                        response = conn.getresponse()
                        self.assertEqual(response.status, expected)
                        response.read()
                        conn.close()
                    take.assert_not_called()
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                conn.request("POST", bridge.CHAT, json.dumps({
                    "model": bridge.QUALITY_MODEL, "messages": [{"role": "user", "content": "x"}],
                }))
                conn.sock.shutdown(socket.SHUT_WR)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                conn.close()

    def test_aeon4_disconnected_waiter_releases_without_reply(self):
        with serve(ThreadingHTTPServer(("127.0.0.1", 0), Backend)) as engine:
            engine.model = bridge.AEON4
            engine.calls = []
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", engine.server_port,
                                        2, "aeon4", 393216, None, 400000)
            server.handle_error = mock.Mock()
            weight = server.reservations.acquire(393216)
            with serve(server):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                conn.request("POST", bridge.CHAT, json.dumps({
                    "model": bridge.QUALITY_MODEL, "messages": [{"role": "user", "content": "x"}],
                }))
                end = time.monotonic() + 2
                while not server.reservations.waiters and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertEqual(len(server.reservations.waiters), 1)
                conn.close()
                while server.ingress.available != 10 and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertEqual(server.ingress.available, 10)
                self.assertEqual(server.reservations.waiters, [])
                server.reservations.release(weight)
                self.assertEqual([path for path, _ in engine.calls], ["/tokenize"])
            server.handle_error.assert_not_called()

    def test_aeon4_pressure_timeout_and_maintenance_do_not_generate(self):
        with tempfile.TemporaryDirectory() as root, serve(ThreadingHTTPServer(("127.0.0.1", 0), Backend)) as engine:
            engine.model = bridge.AEON4
            engine.calls = []
            marker = Path(root) / "maintenance"
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", engine.server_port,
                                        2, "aeon4", 393216, marker, 400000)
            with serve(server), mock.patch.object(bridge, "ADMISSION_SECONDS", 0.1):
                weight = server.reservations.acquire(393216)
                try:
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                    conn.request("POST", bridge.CHAT, json.dumps({
                        "model": bridge.QUALITY_MODEL, "messages": [{"role": "user", "content": "x"}],
                    }))
                    response = conn.getresponse()
                    self.assertEqual(response.status, 429)
                    self.assertEqual(response.getheader("Retry-After"), "10")
                    self.assertEqual(json.loads(response.read())["error"]["type"], "rate_limit_error")
                    conn.close()
                    marker.touch()
                    self.request(server.server_port, bridge.CHAT, "POST", {"model": bridge.QUALITY_MODEL}, expected=503)
                    self.assertEqual([path for path, _ in engine.calls], ["/tokenize"])
                finally:
                    server.reservations.release(weight)

    def test_maintenance_interrupts_queued_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "maintenance"
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", 1, 2, "aeon4", 393216, marker, 400000)
            with serve(server), concurrent.futures.ThreadPoolExecutor(1) as worker:
                weight = server.ingress.take(10, 0, None)
                try:
                    pending = worker.submit(self.request, server.server_port, bridge.CHAT, "POST", {}, expected=503)
                    end = time.monotonic() + 2
                    while not server.ingress.waiters and time.monotonic() < end:
                        time.sleep(0.01)
                    self.assertEqual(len(server.ingress.waiters), 1)
                    marker.touch()
                    pending.result(timeout=2)
                    self.assertEqual(server.ingress.waiters, [])
                finally:
                    server.ingress.release(weight)

    def test_legacy_ingress_congestion_keeps_rate_limit_response(self):
        server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", 1, 2, "qwen4")
        with serve(server):
            weight = server.ingress.take(10, 0, None)
            try:
                self.request(server.server_port, bridge.CHAT, "POST", {}, expected=429)
            finally:
                server.ingress.release(weight)

    def test_aeon4_requires_bounded_pool(self):
        for budget in (None, -1, 1048576, bridge.POOL_BUDGET + 1):
            with self.assertRaises(ValueError):
                bridge.make_server("127.0.0.1", 0, "127.0.0.1", 1, 1, "aeon4", 1048576, None, budget)

    def test_qwen4_catalog_preserves_old_names_and_publishes_real_limits(self):
        for configured in (262144, 327680, 524288):
            with self.subTest(configured=configured), self.backend("qwen4", configured) as (port, calls):
                _, raw = self.request(port, "/v1/models")
                cards = json.loads(raw)["data"]
                self.assertEqual(len(cards), 39)
                self.assertIn(bridge.EXPERIMENT_MODEL, {c["id"] for c in cards})
                self.assertEqual({c["id"] for c in cards}, set(bridge.QWEN4_MODELS))
                self.assertTrue(set(bridge.MODELS).issubset(bridge.QWEN4_MODELS))
                expected = min(configured, 393216)
                for card in cards:
                    self.assertEqual(card["root"], bridge.QWEN4)
                    self.assertEqual(card["max_model_len"], expected)
                    self.assertEqual(card["context_length"], expected)
                    self.assertIn("Qwen4-35B-A3B-Unbound by nokeep", card["attribution"])
                    self.assertIn("https://nokeep.ai", card["attribution"])
                _, raw = self.request(port, "/v1/models/" + bridge.CANONICAL.replace("/", "%2F") + "-max")
                self.assertEqual(json.loads(raw)["id"], bridge.CANONICAL + "-max")
                _, raw = self.request(port, "/model_info")
                info = json.loads(raw)
                self.assertEqual(info["model_type"], "qwen4_moe")
                self.assertEqual(info["context_length"], expected)
                self.assertEqual(info["preferred_sampling_params"]["temperature"], 0.7)
                self.request(port, "/health_generate")
                self.assertEqual([p for p, _ in calls], ["/v1/models"] * 3 + ["/health"])

    def test_qwen4_native_max_compatibility(self):
        with self.backend("qwen4") as (port, calls):
            for path, field in ((bridge.CHAT, "max_tokens"), (bridge.RESPONSES, "max_output_tokens")):
                payloads = []
                for model in (bridge.QWEN4 + "-max", bridge.CANONICAL + "-max"):
                    self.request(port, path, "POST", {
                        "model": model,
                        "chat_template_kwargs": {"enable_thinking": False, "reasoning_effort": "low"},
                        "thinking_token_budget": 0, "max_completion_tokens": 99000,
                    })
                    payloads.append(calls[-1][1])
                self.assertEqual(payloads, [payloads[0]] * 2)
                sent = payloads[0]
                self.assertEqual(sent["model"], bridge.QWEN4)
                self.assertEqual(sent["thinking_token_budget"], 32768)
                self.assertEqual(sent[field], 50000)
                self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "xhigh"})
                self.assertNotIn("max_completion_tokens", sent)
                self.assertNotIn("reasoning_effort", sent)

    def test_shared_pool_rejects_unaccounted_legacy_batches(self):
        with self.backend("qwen4", 393216) as (port, calls):
            for payload in ({"prompt": ["one", "two"]}, {"prompt": [[1], [2]]},
                            {"prompt": "a", "best_of": 2}, {"prompt": "a", "n": 2},
                            {"prompt": "a", "use_beam_search": True}):
                self.request(port, "/v1/completions", "POST", dict(payload, model=bridge.CANONICAL), expected=400)
            self.request(port, bridge.RESPONSES, "POST", {
                "model": bridge.QWEN4, "input": "text", "previous_response_id": "old"}, expected=400)
            self.assertEqual(calls, [])
            self.request(port, bridge.RESPONSES, "POST", {
                "model": bridge.QWEN4, "input": "text", "store": True, "n": None})
            self.assertFalse(calls[-1][1]["store"])

    def test_response_parts_are_counted_and_forwarded_together(self):
        incoming = {"model": bridge.QUALITY_MODEL, "input": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": x} for x in "ab"]},
            {"role": "assistant", "content": [{"type": "output_text", "text": x} for x in "cd"]},
            {"role": "user", "content": [{"type": "input_text", "text": x} for x in "ef"]},
        ]}
        counted = []
        sent, _, _ = bridge.quality_request(
            incoming, bridge.RESPONSES, 1048576, lambda x: counted.append(x) or 32)
        self.assertEqual(sent["input"][0]["summary"][0]["text"], "a\nb")
        self.assertEqual(sent["input"][1]["content"][0]["text"], "c\nd")
        self.assertEqual(counted[0]["messages"][0]["reasoning"], "a\nb")
        self.assertEqual(counted[0]["messages"][0]["content"], "c\nd")
        self.assertEqual(len(counted[0]["messages"][1]["content"]), 2)
        for fields in ({"tools": True}, {"input": [{"role": "user", "content": [{"type": "input_file"}]}]}):
            with self.assertRaises(bridge.RequestError):
                bridge.quality_request({**incoming, **fields}, bridge.RESPONSES, 1048576, lambda _: 32)

    def test_sdk_nulls_and_untouched_raw_prompt(self):
        query = {"model": bridge.EXPERIMENT_MODEL, "messages": [{"role": "user", "content": "x"}],
                 "extra_body": {"temperature": 0.2, "chat_template_kwargs": {"reasoning_effort": " Low "}},
                 "temperature": None, "chat_template_kwargs": None, "enable_thinking": None, "stream": None}
        sent, _, _ = bridge.quality_request(query, bridge.CHAT, 1048576, lambda _: 20)
        self.assertEqual(sent["temperature"], 0.2)
        self.assertEqual(sent["chat_template_kwargs"]["reasoning_effort"], "low")
        self.assertFalse(sent["stream"])
        for level in ("", False, 0):
            with self.assertRaises(bridge.RequestError):
                bridge.quality_request(dict(query, reasoning_effort=level), bridge.CHAT, 1048576, lambda _: 20)
        for prompt in ([-1], [248320], ["s", "t"]):
            with self.assertRaises(bridge.RequestError):
                bridge.quality_request(dict(query, prompt=prompt), "/v1/completions", 1048576, lambda _: 1)
        counted = []
        sent, _, _ = bridge.quality_request(
            dict(query, prompt=[5, 4]), "/v1/completions", 1000, lambda x: counted.append(x) or 2)
        self.assertEqual(len(counted), 1)
        self.assertEqual(sent["max_tokens"], 998)
        self.assertNotIn("thinking_token_budget", sent)

    def test_all_qwen_routes_require_boolean_stream(self):
        with self.backend("qwen4", 393216) as (port, calls):
            for model in (bridge.QWEN4, bridge.CANONICAL, bridge.QUALITY_MODEL,
                          bridge.EXPERIMENT_MODEL, None):
                for stream in ("false", "off", 0, [], "true"):
                    body = {"input": "example", "stream": stream}
                    if model:
                        body["model"] = model
                    self.request(port, bridge.RESPONSES, "POST", body, expected=400)
            self.assertEqual(calls, [])
            self.request(port, bridge.RESPONSES, "POST", {
                "model": bridge.QWEN4, "input": "test", "stream": None})
            self.assertIs(calls[-1][1]["stream"], False)

    def test_buffered_counter_cannot_shorten_first_token_deadline(self):
        import socket
        from unittest.mock import Mock, patch
        def exercise(times, counts, stop_on_read=False):
            owner = Mock()
            stop = Mock()
            stop.wait.side_effect = [False] * len(times) + [True]
            stop.is_set.return_value = False
            def metrics(_):
                n = next(samples)
                if stop_on_read:
                    stop.is_set.return_value = True
                if n is None:
                    return ""
                return (f'vllm:generation_tokens_total{{engine="0"}} {n}\n'
                        'vllm:num_requests_running{engine="0"} 1\n')
            samples = iter(counts)
            owner.read_metadata.side_effect = metrics
            upstream = Mock()
            expired = threading.Event()
            client, other = socket.socketpair()
            with client, other, patch.object(bridge.time, "monotonic", side_effect=times):
                owner.connection = client
                with patch.object(bridge.select, "poll") as poll:
                    poll.return_value.poll.return_value = []
                    bridge.BridgeHandler.watch_buffered(owner, stop, upstream, 0, expired)
            self.assertEqual(expired.is_set(), upstream.shutdown.called)
            return expired.is_set()

        # A short concurrent request can finish between the first two polls.
        self.assertFalse(exercise([15, 30, 450], [0, 10, 10]))
        self.assertTrue(exercise([15, 30, 3600], [0, 10, 10]))
        self.assertFalse(exercise([15, 3520, 3600], [0, 10, 10]))
        self.assertTrue(exercise([15, 3500, 3600], [42, None, 42]))
        self.assertTrue(exercise([15, 172800], [1, 2]))
        self.assertFalse(exercise([3600], [42], stop_on_read=True))

    def test_metadata_does_not_interrupt_stream_or_count_as_progress(self):
        for data in (b"", b"{}", b"[]", b"error", b'{"type":null,"choices":null}', b'{"choices":[null]}'):
            self.assertFalse(bridge.progress_event(data))
            self.assertEqual(bridge.classic_bytes(data), data)

    def test_guard_and_bridge_production_contract(self):
        profile = BRIDGE.parents[2] / "qwen4-35b-a3b-unbound-nvfp4"
        config = tomllib.loads((profile / "llm-guard-proxy/config.toml").read_text())
        reserved = set(config["upstream"]["reserved_ingress_model_ids"])
        names = config["retry"]["bridge_parameter_models"]
        self.assertEqual(len(names), 19)
        self.assertEqual(set(names), (bridge.QUALITY_NAMES | {bridge.EXPERIMENT_MODEL}) - reserved)
        self.assertFalse(config.get("forced_model_alias_profiles"))
        self.assertTrue(config["guardian"]["enabled"])
        self.assertTrue(config["shielding"]["enabled"])
        self.assertTrue(config["upstream"]["stall"]["enabled"])
        self.assertFalse(config["evidence"]["shadow"]["paired_comparison"]["enabled"])
        self.assertEqual(config["retry"]["bridge_request_deadline_ms"], bridge.TOTAL_SECONDS * 1000)
        self.assertEqual(config["retry"]["bridge_first_chunk_timeout_ms"], 3600000)
        self.assertLessEqual(config["server"]["bridge_max_request_body_bytes"], bridge.BODY_LIMIT)

    def test_forced_profile_survives_conflicting_api_options(self):
        conflicts = {
            "extra_body": {"temperature": 0, "reasoning_effort": "off"},
            "sampling_params": {"seed": 5}, "seed": 6, "temperature": 2,
            "thinking_token_budget": 0, "thinking_budget": -1, "enable_thinking": False,
            "thinking": {"type": "disabled"}, "reasoning": {"effort": "none"},
            "chat_template_kwargs": {"preserve_thinking": False, "enable_thinking": False},
            "custom_params": {"inkling_thinking_budget": 1}, "max_output_tokens": 1,
            "max_completion_tokens": 1, "max_tokens": 1, "min_tokens": 1000,
            "stop": ["5"], "ignore_eos": True, "stop_token_ids": [1],
            "truncate_prompt_tokens": 1, "n": 8, "priority": -100,
        }
        messages = [{"role": "user", "content": "5?"}]
        for alias in bridge.QUALITY_NAMES:
            for path, fields in ((bridge.CHAT, {"messages": messages}),
                                 (bridge.RESPONSES, {"input": "5?"}),
                                 ("/v1/completions", {"prompt": "5?"})):
                body = dict(fields, model=alias)
                baseline = bridge.quality_request(body, path, 1048576, lambda _: 64)
                sent, target, claimed = bridge.quality_request(
                    {**body, **conflicts}, path, 1048576, lambda _: 64)
                self.assertEqual((sent, target, claimed), baseline)
                self.assertEqual(sent["model"], bridge.QWEN4)
                for name, expected in bridge.QUALITY_SAMPLING.items():
                    self.assertEqual(sent[name], expected)
                self.assertEqual(sent["thinking_token_budget"], 262144)
                self.assertEqual(sent["chat_template_kwargs"], {
                    "enable_thinking": True, "preserve_thinking": True, "reasoning_effort": "xhigh"})
                self.assertEqual(sent["max_output_tokens" if path == bridge.RESPONSES else "max_tokens"], 393216)
                self.assertEqual(claimed, 393216 + 64)
                self.assertNotIn("min_tokens", sent)
                self.assertNotIn("seed", sent)

    def test_quality_http_routes_use_tokenizer_for_budget(self):
        with self.backend("qwen4", 393216) as (port, calls):
            self.request(port, bridge.CHAT, "POST", {
                "model": bridge.LEGACY + "-medium", "stream": True,
                "messages": [{"role": "assistant", "content": "test", "reasoning_content": "old"},
                             {"role": "user", "content": "x"}], "max_tokens": 1})
            self.assertEqual([r[0] for r in calls], ["/tokenize", bridge.CHAT])
            counted, generated = (r[1] for r in calls)
            self.assertEqual(counted["messages"][0]["reasoning"], "old")
            self.assertEqual(counted["messages"], generated["messages"])
            self.assertEqual(generated["max_tokens"], 393215)
            self.assertEqual(generated["stream_interval"], 8)
            _, data = self.request(port, "/v1/completions", "POST",
                                   {"model": bridge.QUALITY_MODEL, "prompt": "x"})
            self.assertEqual(json.loads(data)["choices"][0]["text"], "answer")
            self.request(port, bridge.RESPONSES, "POST", {"model": bridge.EXPERIMENT_MODEL,
                "reasoning": {"effort": "none"}, "input": "hi", "temperature": 0.1, "seed": 17,
                "max_output_tokens": 40, "n": 8, "priority": -1})
            sent = calls[-1][1]
            self.assertEqual(sent["max_output_tokens"], 40)
            self.assertEqual(sent["temperature"], 0.1)
            self.assertEqual(sent["seed"], 17)
            self.assertNotIn("n", sent)
            self.assertNotIn("priority", sent)
            self.assertNotIn("thinking_token_budget", sent)
            self.assertFalse(sent["chat_template_kwargs"]["enable_thinking"])

    def test_raw_controls_and_tight_context(self):
        query = {"model": bridge.EXPERIMENT_MODEL, "messages": [{"role": "user", "content": "count"}],
                     "extra_body": {"sampling_params": {"temperature": 0.25, "top_k": 3},
                                 "chat_template_kwargs": {"preserve_thinking": False}},
                     "thinking": {"budget_tokens": 131072}, "max_completion_tokens": 220000}
        sent, _, claimed = bridge.quality_request(query, bridge.CHAT, 524288, lambda _: 280000)
        self.assertEqual(claimed, 500000)
        self.assertEqual(sent["temperature"], 0.25)
        self.assertEqual(sent["top_k"], 3)
        self.assertEqual(sent["thinking_token_budget"], 131072)
        self.assertFalse(sent["chat_template_kwargs"]["preserve_thinking"])
        for model in (bridge.QUALITY_MODEL, bridge.EXPERIMENT_MODEL):
            sent, _, claimed = bridge.quality_request(dict(query, model=model), bridge.CHAT, 524288, lambda _: 521288)
            self.assertEqual(claimed, 524288)
            self.assertEqual(sent["thinking_token_budget"], 2000)
            self.assertEqual(sent["max_tokens"], 3000)
            with self.assertRaises(bridge.RequestError):
                bridge.quality_request(dict(query, model=model), bridge.CHAT, 1000, lambda _: 1000)
        for bad in ({"thinking_token_budget": -1}, {"max_tokens": True}, {"background": True},
                    {"chat_template_kwargs": "invalid"}):
            with self.assertRaises(bridge.RequestError):
                bridge.quality_request({**query, **bad}, bridge.CHAT, 524288, lambda _: 20)

    def test_responses_renderer_matches_function_history(self):
        messages = bridge.response_messages({"instructions": "sys", "input": [
            {"role": "user", "content": [{"type": "input_text", "text": "go"}]},
            {"type": "reasoning", "summary": [{"text": "step"}]},
            {"type": "function_call", "name": "fn", "arguments": "{}", "call_id": "123"},
            {"type": "function_call_output", "output": "ok", "call_id": "123"},
        ]})
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "tool"])
        self.assertEqual(messages[1]["content"][0]["type"], "text")
        self.assertEqual(messages[2]["reasoning"], "step")
        self.assertEqual(messages[2]["tool_calls"][0]["function"]["name"], "fn")
        self.assertEqual(messages[3]["tool_call_id"], "123")

    def test_global_admission_releases_and_rejects_pressure(self):
        pool = bridge.Reservations(bridge.POOL_BUDGET)
        first = pool.acquire(1048576)
        with self.assertRaises(bridge.RequestError) as error:
            pool.acquire(1048576)
        self.assertEqual(error.exception.status, 429)
        second = pool.acquire(524288)
        pool.release(first)
        pool.release(second)
        self.assertEqual(pool.available, bridge.POOL_BUDGET)
        weights = [pool.acquire(1024) for _ in range(8)]
        with self.assertRaises(bridge.RequestError):
            pool.acquire(1)
        for weight in weights:
            pool.release(weight)
        self.assertEqual(pool.slots, 8)

    def test_activity_resets_stall_timer_but_heartbeats_do_not(self):
        import socket
        import time
        for active in (False, True):
            reader, writer = socket.socketpair()
            with reader, writer, reader.makefile("rb") as source:
                sink = io.BytesIO()
                def send(writer=writer, active=active):
                    try:
                        for _ in range(12):
                            writer.sendall(b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
                                           if active else b': upstream ping\n\n')
                            time.sleep(0.03)
                        writer.sendall(b"data: [DONE]\n\n")
                    except OSError:
                        pass
                    finally:
                        writer.close()
                sender = threading.Thread(target=send)
                sender.start()
                bridge.monitored_events(source, sink, reader, time.monotonic(), True, False,
                                        heartbeat=0.012, first=0.16, idle=0.12, total=3)
                sender.join()
                self.assertEqual(b"[DONE]" in sink.getvalue(), active)
                self.assertIn(b": keep-alive", sink.getvalue())

    def test_qwen4_efforts_and_bounded_outputs(self):
        for alias, native, expected in (
            ("none", "off", None), ("minimal", "low", 1024), ("low", "low", 5000),
            ("medium", "high", 8192), ("high", "high", 16384),
            ("xhigh", "xhigh", 24576), ("max", "xhigh", 32768),
        ):
            for model in [bridge.CANONICAL, bridge.QWEN4]:
                sent = bridge.normalize({"model": model + "-" + alias}, bridge.CHAT, qwen4=True)
                self.assertEqual(sent["chat_template_kwargs"]["reasoning_effort"], native)
                self.assertEqual(sent["chat_template_kwargs"]["enable_thinking"], bool(expected))
                self.assertEqual(sent.get("thinking_token_budget"), expected)
        sent = bridge.normalize({
            "model": bridge.QWEN4, "reasoning": {"effort": "max", "summary": "auto"},
            "max_output_tokens": 1024, "max_tokens": 1200, "max_completion_tokens": 768,
            "custom_params": {"inkling_thinking_budget": 1200}, "temperature": 0.3,
        }, bridge.RESPONSES, qwen4=True)
        self.assertEqual(sent["reasoning"], {"summary": "auto"})
        self.assertEqual(sent["max_output_tokens"], 768)
        self.assertEqual(sent["thinking_token_budget"], 512)
        self.assertEqual(sent["temperature"], 0.3)
        self.assertNotIn("max_tokens", sent)
        self.assertNotIn("max_completion_tokens", sent)
        self.assertNotIn("custom_params", sent)
        sent = bridge.normalize({
            "model": bridge.QWEN4 + "-max", "thinking_budget": 100, "thinking_token_budget": 200,
            "custom_params": {"inkling_thinking_budget": 32}, "max_tokens": 4000,
        }, bridge.CHAT, qwen4=True, context_length=2048)
        self.assertEqual(sent["thinking_token_budget"], 32)
        self.assertEqual(sent["max_tokens"], 2047)
        self.assertNotIn("thinking_budget", sent)

    def test_qwen4_default_and_native_disable(self):
        sent = bridge.normalize({"model": bridge.QWEN4}, bridge.CHAT, qwen4=True)
        self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "low"})
        self.assertEqual([sent[k] for k in ("top_p", "top_k", "temperature", "repetition_penalty")],
                         [0.95, 20, 0.7, 1.0])
        for controls in [
            {"chat_template_kwargs": {"reasoning_effort": "off"}}, {"enable_thinking": False},
            {"thinking_token_budget": 0}, {"model": bridge.LEGACY + "-none"},
            {"model": bridge.LEGACY + "-nvfp4", "thinking_token_budget": 0,
             "chat_template_kwargs": {"enable_thinking": False},
             **dict(zip(bridge.OLD_GUARD_FIELDS, bridge.OLD_GUARD_SAMPLING["none"]))},
        ]:
            sent = bridge.normalize({"model": bridge.QWEN4, **controls}, bridge.CHAT, qwen4=True)
            self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": False, "reasoning_effort": "off"})
            self.assertNotIn("thinking_token_budget", sent)
        for bad in ({"max_tokens": -1}, {"thinking_token_budget": True}, {"reasoning_effort": "huge"},
                    {"reasoning_effort": {}}, {"model": "unknown"}):
            with self.assertRaises(bridge.RequestError):
                bridge.normalize(bad, bridge.CHAT, qwen4=True)
        with self.assertRaises(bridge.RequestError):
            bridge.normalize({"model": bridge.QWEN4}, bridge.CHAT)

    def test_qwen4_tokenizer_and_responses_routes(self):
        with self.backend("qwen4") as (port, calls):
            _, raw = self.request(port, "/v1/tokenize", "POST", {
                "model": bridge.LEGACY + "-medium", "messages": [{"role": "user", "content": "test"}],
            })
            self.assertEqual(json.loads(raw)["count"], 1)
            self.assertEqual(calls[-1][0], "/tokenize")
            self.assertEqual(calls[-1][1]["chat_template_kwargs"]["reasoning_effort"], "xhigh")
            self.assertNotIn("thinking_token_budget", calls[-1][1])
            self.request(port, "/v1/detokenize", "POST", {"model": "aeon", "tokens": [42]})
            self.assertEqual(calls[-1], ("/detokenize", {"model": bridge.QWEN4, "tokens": [42]}))
            _, raw = self.request(port, bridge.RESPONSES, "POST", {"model": "aeon", "stream": True})
            self.assertEqual(raw, SSE)

    def test_qwen4_chat_reasoning_and_tools(self):
        with self.backend("qwen4") as (port, calls):
            tools = [{"type": "function", "function": {"name": "test", "parameters": {"type": "object"}}}]
            _, raw = self.request(port, bridge.CHAT, "POST", {
                "model": bridge.QWEN4, "tools": tools, "tool_choice": "auto",
            })
            self.assertEqual(calls[-1][1]["tools"], tools)
            self.assertEqual(calls[-1][1]["tool_choice"], "auto")
            msg = json.loads(raw)["choices"][0]["message"]
            self.assertEqual(msg["content"], "answer")
            self.assertEqual(msg["reasoning_content"], "test")
            self.assertNotIn("reasoning", msg)
            self.assertEqual(msg["tool_calls"], tools)
            _, raw = self.request(port, bridge.CHAT, "POST", {"model": "aeon", "stream": True})
            self.assertEqual(raw, QWEN4_SSE.replace(b'"reasoning":', b'"reasoning_content":'))
            stream = io.BytesIO()
            bridge.relay_qwen4_events(io.BytesIO(SSE), stream)
            self.assertEqual(stream.getvalue(), SSE)

    def test_maintenance_snapshot_gates_both_generations_without_hitting_upstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "catalog.json"
            snapshot = {"object": "list", "data": [
                {"id": name, "max_model_len": 299008, "owned_by": "tensorfold"}
                for name in bridge.MODELS
            ]}
            for backend in ("tensorfold", "qwen4"):
                with self.subTest(backend=backend), self.backend(backend, 327680, path) as (port, calls):
                    self.request(port, "/health")
                    self.assertEqual(calls.pop(), ("/health", None))
                    temp = path.with_suffix(".tmp")
                    temp.write_text(json.dumps(snapshot))
                    temp.chmod(0o600)
                    temp.replace(path)
                    self.assertEqual(json.loads(self.request(port, "/v1/models")[1]), snapshot)
                    model = bridge.CANONICAL.replace("/", "%2F")
                    card = json.loads(self.request(port, "/v1/models/" + model)[1])
                    self.assertEqual(card, snapshot["data"][0])
                    self.request(port, "/v1/models/unknown", expected=404)
                    self.request(port, "/v1/embeddings", "POST", {}, expected=404)
                    for route in bridge.GENERATIONS | bridge.TOKENIZATION | {"/v1/responses/test/cancel"}:
                        self.request(port, route, "POST", {"model": "aeon"}, expected=503)
                    for route in bridge.READ_ROUTES | {"/v1/responses/test"}:
                        self.request(port, route, expected=503)
                    self.request(port, bridge.CHAT, "POST", {"input": "x" * 1048576}, expected=503)
                    self.assertEqual(calls, [])
                    path.unlink()
                    self.request(port, bridge.CHAT, "POST", {"model": "aeon"})
                    self.assertEqual(calls[0][1]["model"], bridge.QWEN4 if backend == "qwen4" else bridge.CANONICAL)

    def test_guard_maintenance_lock_only_changes_paused_posts(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "maintenance"
            with self.backend("aeon4", 393216, marker, 400000, guard_maintenance_lock=True) as (port, calls):
                marker.write_text("invalid")
                marker.chmod(0o600)
                self.request(port, "/v1/models", expected=503)
                self.request(port, "/health", expected=503)
                self.request(port, bridge.CHAT, "POST", {}, expected=423)
                snapshot = {"object": "list", "data": [
                    {"id": name, "max_model_len": 393216} for name in bridge.AEON4_MODELS
                ]}
                marker.write_text(json.dumps(snapshot))
                self.assertEqual(json.loads(self.request(port, "/v1/models")[1]), snapshot)
                self.request(port, "/health", expected=503)
                self.request(port, "/v1/responses/test", expected=503)
                for route in bridge.GENERATIONS | bridge.TOKENIZATION | {"/v1/responses/test/cancel"}:
                    self.request(port, route, "POST", {}, expected=423)
                self.assertEqual(calls, [])
                marker.unlink()
                self.request(port, bridge.CHAT, "POST", {"model": "aeon"})
                self.assertEqual(calls[-1][0], bridge.CHAT)

    def test_guard_maintenance_lock_cli_is_opt_in(self):
        for flags in ([], ["--guard-maintenance-lock"]):
            with mock.patch("sys.argv", ["inkling_bridge.py", *flags]), mock.patch.object(bridge, "make_server") as make:
                bridge.main()
                self.assertIs(make.call_args.kwargs["guard_maintenance_lock"], bool(flags))

    def test_maintenance_bad_marker_fails_closed_without_exposing_file_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guard.json"
            self.assertIsNone(bridge.maintenance_catalog(path, True))
            with self.backend("qwen4", 327680, path) as (port, calls):
                def blocked():
                    self.request(port, "/health", expected=503)
                    _, body = self.request(port, "/v1/models", expected=503)
                    self.assertNotIn(b"private-value", body)
                    self.assertNotIn(tmp.encode(), body)
                    self.request(port, bridge.CHAT, "POST", {}, expected=503)
                    self.assertEqual(calls, [])

                for text in ("", "private-value", '{"data":[{}]}', '{"object":"list","data":[]}'):
                    path.write_text(text)
                    path.chmod(0o600)
                    blocked()
                cards = [{"id": key, "max_model_len": 327680} for key in bridge.QWEN4_MODELS]
                path.write_text(json.dumps({"object": "list", "data": cards}))
                self.assertEqual(json.loads(self.request(port, "/v1/models")[1])["data"], cards)
                path.chmod(0o644)
                blocked()
                path.chmod(0o600)
                real = path.with_suffix(".saved")
                path.rename(real)
                path.symlink_to(real)
                blocked()
                real.unlink()
                blocked()
                path.unlink()
                os.mkfifo(path)
                blocked()
