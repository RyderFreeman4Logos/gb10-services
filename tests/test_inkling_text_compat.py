import importlib.util
import json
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
                {"id": bridge.CANONICAL, "max_model_len": 393216},
            ]}).encode())
        elif self.path == "/health":
            self.send(b'{"status":"ok","max_batch_size":8}')
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length)) if length else None
        self.server.calls.append((self.path, payload))
        if payload and payload.get("stream"):
            self.send(SSE, "text/event-stream")
        elif self.path == "/v1/tokenize":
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
            server = bridge.make_server("127.0.0.1", 0, "127.0.0.1", upstream.server_port, 2, *kind)
            with serve(server) as server:
                yield server.server_port, upstream.calls

    def request(self, port, path, method="GET", payload=None):
        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            body = None if payload is None else json.dumps(payload).encode()
            conn.request(method, path, body)
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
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
