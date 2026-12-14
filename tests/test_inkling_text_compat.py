import importlib.util
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
        if self.server.model == bridge.QWEN4 and self.path == bridge.CHAT:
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
    def backend(self, *kind):
        with serve(ThreadingHTTPServer(("127.0.0.1", 0), Backend)) as upstream:
            upstream.calls = []
            upstream.model = bridge.QWEN4 if kind and kind[0] == "qwen4" else bridge.CANONICAL
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", upstream.server_port, 2, *kind)
            with serve(server) as server:
                yield server.server_port, upstream.calls

    def request(self, port, path, method="GET", payload=None, *, expected=200):
        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            body = None if payload is None else json.dumps(payload).encode()
            conn.request(method, path, body)
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            if expected == 429:
                self.assertEqual(response.getheader("Retry-After"), "60")
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.getheader("Content-Type"), response.read()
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

    def test_qwen4_catalog_preserves_old_names_and_publishes_real_limits(self):
        for configured in (262144, 327680, 524288):
            with self.subTest(configured=configured), self.backend("qwen4", configured) as (port, calls):
                _, raw = self.request(port, "/v1/models")
                cards = json.loads(raw)["data"]
                self.assertEqual(len(cards), len(bridge.MODELS) + 8)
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

    def test_qwen4_legacy_medium_matches_max_through_guard(self):
        with self.backend("qwen4") as (port, calls):
            for path, field in ((bridge.CHAT, "max_tokens"), (bridge.RESPONSES, "max_output_tokens")):
                payloads = []
                for model in (bridge.QWEN4 + "-max", bridge.CANONICAL + "-max", bridge.LEGACY + "-medium"):
                    self.request(port, path, "POST", {
                        "model": model,
                        "chat_template_kwargs": {"enable_thinking": False, "reasoning_effort": "low"},
                        "thinking_token_budget": 0, "max_completion_tokens": 99000,
                    })
                    payloads.append(calls[-1][1])
                self.assertEqual(payloads, [payloads[0]] * 3)
                sent = payloads[0]
                self.assertEqual(sent["model"], bridge.QWEN4)
                self.assertEqual(sent["thinking_token_budget"], 32768)
                self.assertEqual(sent[field], 50000)
                self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "xhigh"})
                self.assertNotIn("max_completion_tokens", sent)
                self.assertNotIn("reasoning_effort", sent)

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
                        self.request(port, route, "POST", {"model": "aeon"}, expected=429)
                    for route in bridge.READ_ROUTES | {"/v1/responses/test"}:
                        self.request(port, route, expected=429)
                    self.request(port, bridge.CHAT, "POST", {"input": "x" * 1048576}, expected=429)
                    self.assertEqual(calls, [])
                    path.unlink()
                    self.request(port, bridge.CHAT, "POST", {"model": "aeon"})
                    self.assertEqual(calls[0][1]["model"], bridge.QWEN4 if backend == "qwen4" else bridge.CANONICAL)

    def test_maintenance_bad_marker_fails_closed_without_exposing_file_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guard.json"
            self.assertIsNone(bridge.maintenance_catalog(path, True))
            with self.backend("qwen4", 327680, path) as (port, calls):
                def blocked():
                    _, body = self.request(port, "/v1/models", expected=429)
                    self.assertNotIn(b"private-value", body)
                    self.assertNotIn(tmp.encode(), body)
                    self.request(port, bridge.CHAT, "POST", {}, expected=429)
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
