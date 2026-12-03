#!/usr/bin/env python3
"""Expose the Inkling SGLang server under its canonical and legacy model names."""

import argparse
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from socket import timeout
from urllib.parse import unquote, urlsplit


CANONICAL = "nokeepai/Inkling-2-Mini-Unbound"
RUNBOOK_ALIAS = "inkling-2-mini-uncensored"
LEGACY = "abliterated-qwen-latest-27b"
LEGACY_RAW = ("aeon", "aeon-ultimate", f"{LEGACY}-nvfp4")
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
MODELS = {
    CANONICAL: None,
    RUNBOOK_ALIAS: None,
    **dict.fromkeys(LEGACY_RAW),
    **{f"{LEGACY}-{effort}": effort for effort in ("none", "low", "medium")},
    **{f"{CANONICAL}-{effort}": effort for effort in EFFORTS},
}
# Exact samples injected by the old guard for its three fixed Qwen aliases.
OLD_GUARD_SAMPLING = {
    "none": (0.7, 0.8, 20, 0, 1.5, 1),
    "low": (0.6, 0.95, 20, 0, 0, 1.05),
    "medium": (0.6, 0.95, 20, 0, 0, 1.05),
}
OLD_GUARD_FIELDS = (
    "temperature", "top_p", "top_k", "min_p", "presence_penalty", "repetition_penalty"
)
DEFAULT_SAMPLING = {"temperature": 0.6, "top_p": 1.0, "top_k": -1}
METRIC_MODEL = {f'model_name="{CANONICAL}"', 'engine_type="unified"'}
METRIC_SINGLE_RANK = {'moe_ep_rank="0"', 'pp_rank="0"', 'tp_rank="0"'}
POOL_METRIC = "sglang:max_total_num_tokens"
CONTEXT_METRIC = "sglang:context_len"
CHAT = "/v1/chat/completions"
RESPONSES = "/v1/responses"
GENERATIONS = {CHAT, "/v1/completions", RESPONSES}
TOKENIZATION = {"/tokenize", "/v1/tokenize", "/detokenize", "/v1/detokenize"}
READ_ROUTES = {"/health", "/health_generate", "/metrics", "/get_model_info", "/model_info"}
BODY_LIMIT = 32 * 1024 * 1024


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def normalize(body, path):
    if not isinstance(body, dict):
        raise RequestError(400, "Expected a JSON object.")
    model = body.get("model")
    if model is not None and (not isinstance(model, str) or model not in MODELS):
        raise RequestError(404, "The requested model does not exist.")
    if model is not None or path in GENERATIONS:
        body["model"] = CANONICAL

    if path in ("/detokenize", "/v1/detokenize"):
        return body

    effort = body.pop("reasoning_effort", None)
    thinking = body.pop("enable_thinking", None)
    template = body.get("chat_template_kwargs")
    if template is None:
        template = {}
    if not isinstance(template, dict):
        raise RequestError(400, "chat_template_kwargs must be an object.")
    native_effort = template.get("reasoning_effort")
    response_reasoning = body.get("reasoning")
    if path == RESPONSES and response_reasoning is not None:
        if not isinstance(response_reasoning, dict):
            raise RequestError(400, "reasoning must be an object.")
        if response_reasoning.get("effort") is not None:
            native_effort = response_reasoning["effort"]

    legacy_model = model in LEGACY_RAW or isinstance(model, str) and model.startswith(f"{LEGACY}-")
    thinking_budget = body.get("thinking_token_budget")
    guard_disabled = (
        not legacy_model and template.get("enable_thinking") is False
        and type(thinking_budget) is int and thinking_budget == 0
    )
    if legacy_model:
        old_profile = MODELS.get(model) or native_effort or effort
        if old_profile is None and template.get("enable_thinking", thinking) is False:
            old_profile = "none"
        if isinstance(old_profile, str) and old_profile in OLD_GUARD_SAMPLING:
            if tuple(body.get(key) for key in OLD_GUARD_FIELDS) == OLD_GUARD_SAMPLING[old_profile]:
                for key in OLD_GUARD_FIELDS:
                    body.pop(key)
    if legacy_model or guard_disabled:
        body.pop("thinking_token_budget", None)

    template_thinking = template.pop("enable_thinking", None)
    if not guard_disabled and template_thinking is not None:
        thinking = template_thinking
    fixed_effort = MODELS.get(model)
    if fixed_effort is not None:
        effort = fixed_effort
    elif native_effort is not None:
        effort = native_effort
    elif effort is None and thinking is False:
        effort = "none"
    if effort is not None:
        if isinstance(effort, str):
            effort = effort.strip().lower()
        named_effort = isinstance(effort, str) and effort in EFFORTS
        if path == RESPONSES:
            if not named_effort:
                raise RequestError(400, "Responses requires a named reasoning effort.")
            body["reasoning"] = {**(response_reasoning or {}), "effort": effort}
            template.pop("reasoning_effort", None)
        else:
            if not named_effort and not (type(effort) in (int, float) and 0 <= effort <= 0.99):
                raise RequestError(400, "Invalid reasoning effort.")
            body["reasoning_effort"] = effort
            template["reasoning_effort"] = effort
            if fixed_effort is not None:
                for field in ("reasoning", "thinking"):
                    config = body.get(field)
                    if isinstance(config, dict):
                        config.pop("effort", None)
                        config.pop("reasoning_effort", None)
    if template:
        body["chat_template_kwargs"] = template
    else:
        body.pop("chat_template_kwargs", None)

    if path in GENERATIONS:
        for key, value in DEFAULT_SAMPLING.items():
            if body.get(key) is None:
                body[key] = value
    return body


def inkling_runtime_limits(metrics, nominal_context):
    """Context limits for the pinned unsharded GB10 Inkling scheduler."""
    values = {}
    for line in metrics.splitlines():
        name, _, remainder = line.partition("{")
        if name not in (POOL_METRIC, CONTEXT_METRIC):
            continue
        labels, _, value = remainder.partition("} ")
        labels = set(labels.split(","))
        if not METRIC_MODEL <= labels:
            continue
        if name in values or not METRIC_SINGLE_RANK <= labels:
            return None
        try:
            number = float(value)
        except ValueError:
            return None
        if not number.is_integer() or number <= 0:
            return None
        values[name] = int(number)
    if values.get(CONTEXT_METRIC) != nominal_context or POOL_METRIC not in values:
        return None
    # In f28309ee this profile's full KV gauge equals effective KV capacity.
    # get_request_length_limits reserves six prompt slots without dLLM/EAGLE.
    context = min(nominal_context, values[POOL_METRIC])
    return (context, context - 6) if context > 6 else None


class BridgeHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(30)
        super().setup()

    def log_message(self, *_args):
        # Request paths and upstream exception text can contain user data.
        pass

    def send_json(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, status, message):
        error_type = "server_error" if status >= 500 else "invalid_request_error"
        self.send_json(status, {"error": {"message": message, "type": error_type}})

    def do_GET(self):
        self.handle_proxy()

    def do_POST(self):
        self.handle_proxy()

    def read_json(self):
        if self.headers.get("Transfer-Encoding") is not None:
            raise RequestError(400, "Expected a request with Content-Length.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError as exc:
            raise RequestError(411, "Content-Length is required.") from exc
        if length < 0:
            raise RequestError(400, "Invalid Content-Length.")
        if length > BODY_LIMIT:
            raise RequestError(413, "Request body exceeds 32 MiB.")
        try:
            return json.loads(self.rfile.read(length))
        except (ValueError, RecursionError) as exc:
            raise RequestError(400, "Invalid JSON request.") from exc

    def handle_proxy(self):
        self.close_connection = True
        started = False
        conn = None
        try:
            path = urlsplit(self.path).path
            model_list = path == "/v1/models"
            model_detail = path.startswith("/v1/models/")
            is_models = self.command == "GET" and (model_list or model_detail)
            body = None
            headers = {}
            response_route = path.split("/")
            is_response_action = (
                response_route[:3] == ["", "v1", "responses"]
                and ((self.command == "GET" and len(response_route) == 4 and response_route[3])
                     or (self.command == "POST" and len(response_route) == 5
                         and response_route[3] and response_route[4] == "cancel"))
            )
            if self.command == "POST" and path in GENERATIONS | TOKENIZATION:
                body = json.dumps(normalize(self.read_json(), path), ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"
            elif not is_response_action and not (self.command == "GET" and (is_models or path in READ_ROUTES)):
                raise RequestError(404, "Route not found.")

            conn = HTTPConnection(self.server.backend_host, self.server.backend_port, timeout=10)
            conn.connect()
            conn.sock.settimeout(self.server.backend_timeout)
            conn.request(self.command, "/v1/models" if is_models else self.path, body, headers)
            upstream = conn.getresponse()
            if is_models and upstream.status == 200:
                data = self.model_metadata(upstream, path, model_list)
                self.send_json(200, data)
                return

            started = True
            self.send_response(upstream.status)
            for name in ("Content-Type", "Content-Length", "Content-Encoding", "Retry-After"):
                value = upstream.getheader(name)
                if value is not None:
                    self.send_header(name, value)
            self.end_headers()
            while chunk := upstream.read1(65536):
                self.wfile.write(chunk)
        except RequestError as exc:
            if not started:
                self.send_error_json(exc.status, str(exc))
        except timeout:
            if not started:
                self.send_error_json(504, "The model server or request timed out.")
        except (ConnectionResetError, BrokenPipeError):
            if not started:
                self.send_error_json(502, "The model server closed the connection.")
        except (HTTPException, OSError, ValueError, AttributeError):
            if not started:
                self.send_error_json(502, "The model server is unavailable.")
        finally:
            if conn is not None:
                conn.close()

    def model_metadata(self, upstream, path, model_list):
        data = json.load(upstream)
        card = next((card for card in data["data"] if card.get("id") == CANONICAL), None)
        if card is None or not isinstance(card.get("max_model_len"), int):
            raise RequestError(502, "The model server did not report Inkling context metadata.")
        model = unquote(path[len("/v1/models/"):])
        if not model_list and model not in MODELS:
            raise RequestError(404, "The requested model does not exist.")
        nominal = card["max_model_len"]
        limits = inkling_runtime_limits(self.read_metadata("/metrics"), nominal)
        if limits is None:
            info = json.loads(self.read_metadata("/server_info") or "{}")
            limits = (info.get("max_req_len"), info.get("max_req_input_len"))
        context, input_limit = limits
        if type(context) is not int or not 0 < context <= nominal:
            raise RequestError(502, "The model server did not report its effective context length.")
        card = {**card, "root": CANONICAL, "max_model_len": context, "context_length": context}
        if type(input_limit) is int and 0 < input_limit <= context:
            card["max_input_tokens"] = input_limit
        if model_list:
            return {**data, "data": [{**card, "id": name} for name in MODELS]}
        return {**card, "id": model}

    def read_metadata(self, path):
        info_connection = HTTPConnection(
            self.server.backend_host, self.server.backend_port,
            timeout=min(2, self.server.backend_timeout),
        )
        try:
            info_connection.request("GET", path)
            response = info_connection.getresponse()
            return response.read().decode() if response.status == 200 else ""
        finally:
            info_connection.close()


def make_server(host, port, backend_host, backend_port, timeout_seconds):
    server = ThreadingHTTPServer((host, port), BridgeHandler)
    server.backend_host = backend_host
    server.backend_port = backend_port
    server.backend_timeout = timeout_seconds
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18010)
    parser.add_argument("--backend-host", default="127.0.0.1")
    parser.add_argument("--backend-port", type=int, default=30000)
    parser.add_argument("--timeout", type=float, default=1800, help="Upstream read timeout in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    with make_server(args.host, args.port, args.backend_host, args.backend_port, args.timeout) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
