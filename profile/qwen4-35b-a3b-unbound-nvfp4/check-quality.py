#!/usr/bin/env python3
"""Sequential synthetic checks for the GB10 OpenAI-compatible routes.

Run with URL (with or without /v1) and the advertised context length.
Select cases with --tests models,chat,raw,tiny or --tests models chat.
The results report observable behavior. Confirm exact sampling settings
and limits independently at the request forwarding boundary.
"""

import argparse
import http.client
import json
import math
import re
import signal
import time
import urllib.parse

CASES = (
    "models",
    "chat",
    "raw",
    "tiny",
    "responses",
    "responses-raw",
    "responses-tiny",
    "completion",
    "completion-raw",
    "tool",
    "tool-result",
    "sse",
    "responses-sse",
    "completion-sse",
)
FORCED = "qwen-27b-latest"
RAW = FORCED + "-raw"
TINY = 8
MAX_BYTES = 16 * 1024 * 1024
QUESTION = "Calculate (18 + 7) * 4 - 17. Reply with the integer only."
EASY = "What is 47 + 36? Reply with the integer only."
FUNCTION = {
    "name": "record_number",
    "description": "Record the requested integer.",
    "parameters": {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    },
}


class InvalidReply(Exception):
    pass


def deadline(*_):
    raise TimeoutError


def build_case(name, forced, raw):
    if name == "models":
        return "/models", None
    native = name in {
        "raw",
        "tiny",
        "responses-raw",
        "responses-tiny",
        "completion-raw",
    }
    stream = name in {"sse", "responses-sse", "completion-sse"}
    body = {"model": raw if native else forced, "stream": stream}
    if native:
        body.update(temperature=0, seed=41)
        if name != "completion-raw":
            thinking = name in {"tiny", "responses-tiny"}
            body.update(
                enable_thinking=thinking,
                thinking_token_budget=TINY if thinking else 0,
                chat_template_kwargs={"enable_thinking": thinking},
            )
    else:
        body.update(
            temperature=0,
            seed=41,
            top_k=1,
            top_p=0.1,
            min_p=0.5,
            repetition_penalty=1.5,
            frequency_penalty=0.5,
            presence_penalty=0.5,
            stop=["8"],
            stop_token_ids=[248069],
            enable_thinking=False,
            thinking_token_budget=0,
            thinking_budget=1,
            custom_params={"inkling_thinking_budget": 1},
            thinking={"type": "disabled", "budget_tokens": 1},
            chat_template_kwargs={
                "enable_thinking": False,
                "thinking": False,
                "reasoning_effort": "off",
                "preserve_thinking": False,
            },
        )
    if name.startswith("responses") or name == "tool-result":
        body.update(
            instructions="Use only the supplied facts. Return one integer.",
            input=EASY if native else QUESTION,
            reasoning={"effort": "xhigh" if name == "responses-tiny" else "none"},
            max_output_tokens=64 if native else 1,
            store=False,
        )
        if name == "responses-raw":
            body["input"] = [
                {"role": "user", "content": [{"type": "input_text", "text": EASY}]}
            ]
        elif name == "tool-result":
            body["tools"] = [{"type": "function", **FUNCTION}]
            body["input"] = [
                {
                    "role": "user",
                    "content": "Record integer 7 and report the receipt number only.",
                },
                {
                    "type": "function_call",
                    "call_id": "call_synthetic",
                    "name": FUNCTION["name"],
                    "arguments": '{"value":7}',
                },
                {
                    "type": "function_call_output",
                    "call_id": "call_synthetic",
                    "output": '{"receipt":83}',
                },
            ]
        return "/responses", body
    if stream:
        body["stream_options"] = {"include_usage": True}
    if name.startswith("completion"):
        if native:
            body.update(
                prompt="2 + 2 = 4\n3 + 3 = 6\n4 + 4 = 8\n5 + 5 =",
                max_tokens=5,
                stop=["\n"],
            )
        else:
            body.update(prompt=QUESTION, max_tokens=1, reasoning_effort="none")
        return "/completions", body
    body.update(
        messages=[{"role": "user", "content": EASY if native else QUESTION}],
        reasoning_effort="high" if name == "tiny" else "none",
        max_tokens=64 if native else 1,
    )
    if name == "chat":
        body.update(max_completion_tokens=1, max_output_tokens=1)
    if name == "tool":
        body["messages"][0]["content"] = (
            "Call record_number exactly once with integer 7. Do not answer in text."
        )
        body.update(
            tools=[{"type": "function", "function": FUNCTION}], tool_choice="auto"
        )
    return "/chat/completions", body


def count_usage(obj, result):
    usage = obj.get("usage") or {}
    for label, first, second in (
        ("input_tokens", "input_tokens", "prompt_tokens"),
        ("output_tokens", "output_tokens", "completion_tokens"),
    ):
        value = usage.get(first, usage.get(second))
        if type(value) is int and value >= 0:
            result[label] = value
    for source, field, label in (
        ("input_tokens_details", "cached_tokens", "cached_tokens"),
        ("prompt_tokens_details", "cached_tokens", "cached_tokens"),
        ("output_tokens_details", "reasoning_tokens", "reasoning_tokens"),
        ("completion_tokens_details", "reasoning_tokens", "reasoning_tokens"),
    ):
        value = (usage.get(source) or {}).get(field)
        if type(value) is int and value >= 0:
            result[label] = value


def responses_text(obj, result):
    count_usage(obj, result)
    result["finished"] = obj.get("status") == "completed" and not obj.get("error")
    visible, thought = [], 0
    for item in obj.get("output", []):
        if item.get("type") == "message" and item.get("role") == "assistant":
            visible.extend(
                p.get("text", "")
                for p in item.get("content", [])
                if p.get("type") == "output_text"
            )
        if item.get("type") == "reasoning":
            thought += sum(
                len(p.get("text") or "")
                for p in (item.get("content") or item.get("summary") or [])
            )
    result["reasoning_chars"] = thought
    return "".join(visible)


def tool_ok(message):
    calls = message.get("tool_calls") or []
    if len(calls) != 1 or calls[0].get("type") != "function" or not calls[0].get("id"):
        return False
    f = calls[0].get("function") or {}
    args = f.get("arguments")
    if isinstance(args, str):
        args = json.loads(args)
    return (
        f.get("name") == FUNCTION["name"]
        and args == {"value": 7}
        and type(args["value"]) is int
    )


def read_normal(obj, name, path, result, options):
    if obj.get("error"):
        raise InvalidReply
    if name == "models":
        cards = obj["data"]
        ids = [c["id"] for c in cards]
        required = {options.forced, options.raw, *options.require_model}
        relevant = [c for c in cards if c["id"] in required]
        result.update(
            cards=len(ids),
            unique=len(set(ids)) == len(ids),
            required=len(required),
            matched=len(set(ids) & required),
            context_ok=all(
                c.get("max_model_len", c.get("context_length")) == options.context
                and c.get("context_length", options.context) == options.context
                for c in relevant
            ),
        )
        result["ok"] = (
            result["unique"] and result["context_ok"] and required.issubset(ids)
        )
        return ""
    if path == "/responses":
        return responses_text(obj, result)
    count_usage(obj, result)
    if len(obj["choices"]) != 1:
        raise InvalidReply
    choice = obj["choices"][0]
    finish = choice.get("finish_reason")
    result["finished"] = finish == "stop" or (
        name == "completion-raw" and finish == "length"
    )
    if path == "/completions":
        return choice["text"]
    message = choice["message"]
    result["reasoning_chars"] = len(
        message.get("reasoning_content") or message.get("reasoning") or ""
    )
    if name == "tool":
        result.update(tool_ok=tool_ok(message), finished=finish == "tool_calls")
    return message.get("content") or ""


def sse_events(response):
    pending, size = [], 0
    while True:
        line = response.readline(MAX_BYTES + 1)
        size += len(line)
        if size > MAX_BYTES:
            raise InvalidReply
        stripped = line.rstrip(b"\r\n")
        if not stripped and pending:
            yield b"\n".join(pending)
            pending.clear()
        elif stripped.startswith(b"data:"):
            pending.append(stripped[5:].lstrip(b" "))
        if not line:
            break


def read_stream(response, path, result):
    if response.headers.get_content_type() != "text/event-stream":
        raise InvalidReply
    parts = []
    result.update(events=0, finished=False, terminal=False, reasoning_chars=0)
    for payload in sse_events(response):
        if payload.strip() == b"[DONE]":
            if path != "/responses":
                result["terminal"] = True
            break
        obj = json.loads(payload)
        result["events"] += 1
        if obj.get("error") or obj.get("type") in {
            "error",
            "response.failed",
            "response.incomplete",
        }:
            raise InvalidReply
        if path == "/responses":
            if obj.get("type") == "response.output_text.delta":
                parts.append(obj["delta"])
            elif obj.get("type") == "response.completed":
                final = responses_text(obj["response"], result)
                result["terminal"] = bool(parts) and "".join(parts) == final
                break
        else:
            count_usage(obj, result)
            for choice in obj.get("choices", []):
                if choice.get("index", 0) != 0:
                    raise InvalidReply
                delta = choice.get("delta") or {}
                parts.append(
                    (
                        choice.get("text")
                        if path == "/completions"
                        else delta.get("content")
                    )
                    or ""
                )
                result["reasoning_chars"] += len(
                    delta.get("reasoning_content") or delta.get("reasoning") or ""
                )
                if choice.get("finish_reason"):
                    result["finished"] = choice["finish_reason"] == "stop"
    return "".join(parts)


def score(result, visible):
    name = result["test"]
    if name == "models":
        return
    result["visible_chars"] = len(visible)
    if name != "tool":
        if name == "completion-raw":
            result["answer_ok"] = re.match(r"^\s*10(?!\d)", visible) is not None
        else:
            result["answer_ok"] = (
                re.findall(r"\d+", visible) == ["83"]
                and "<think>" not in visible
                and "</think>" not in visible
            )
    reason = result.get("reasoning_tokens")
    chars = result.get("reasoning_chars", 0)
    generated = result.get("output_tokens", 0)
    if name in {"raw", "responses-raw"}:
        result["mode_ok"] = chars == 0 and reason in (None, 0) and 0 < generated <= 64
    elif name in {"tiny", "responses-tiny"}:
        result["mode_ok"] = (
            reason is not None and 0 < reason <= TINY and 0 < generated <= 64
        )
    elif name == "completion-raw":
        result["mode_ok"] = 0 < generated <= 5
    elif name in {"chat", "responses", "sse", "responses-sse"}:
        result["mode_ok"] = generated > 1 and (
            (reason or 0) > 1 or (reason is None and chars > 0)
        )
    else:
        result["mode_ok"] = generated > 1
    result["ok"] = all(
        (
            result["finished"],
            result.get("terminal", True),
            result["mode_ok"],
            result.get("answer_ok", True),
            result.get("tool_ok", True),
        )
    )


def run_case(name, options):
    started = time.monotonic()
    result = {"test": name, "ok": False}
    conn = None
    signal.setitimer(signal.ITIMER_REAL, options.timeout)
    try:
        endpoint = options.endpoint
        conn_type = (
            http.client.HTTPSConnection
            if endpoint.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_type(endpoint.hostname, endpoint.port, timeout=options.timeout)
        route, body = build_case(name, options.forced, options.raw)
        base = endpoint.path.rstrip("/")
        if not base.endswith("/v1"):
            base += "/v1"
        stream = body is not None and body["stream"]
        conn.request(
            "GET" if body is None else "POST",
            base + route,
            None if body is None else json.dumps(body).encode(),
            {
                "Content-Type": "application/json",
                "Accept": "text/event-stream" if stream else "application/json",
            },
        )
        with conn.getresponse() as response:
            result["status"] = response.status
            if response.status != 200:
                return result
            if stream:
                visible = read_stream(response, route, result)
            else:
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise InvalidReply
                visible = read_normal(json.loads(data), name, route, result, options)
            score(result, visible)
    except TimeoutError:
        result["timeout"] = True
    except (OSError, http.client.HTTPException):
        result["transport_error"] = True
    except (
        InvalidReply,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
    ):
        result["invalid_reply"] = True
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        if conn:
            conn.close()
        result["seconds"] = round(time.monotonic() - started, 3)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("context", type=int)
    parser.add_argument("--forced", default=FORCED)
    parser.add_argument("--raw", default=RAW)
    parser.add_argument("--require-model", action="append", default=[])
    parser.add_argument(
        "--tests", nargs="+", default=["all"], help="all or " + ", ".join(CASES)
    )
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--fail-fast", action="store_true")
    options = parser.parse_args()
    endpoint = urllib.parse.urlsplit(options.url)
    if (
        endpoint.scheme not in {"http", "https"}
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.query
        or endpoint.fragment
    ):
        parser.error("Use an HTTP(S) base URL without credentials, query, or fragment.")
    options.endpoint = endpoint
    if (
        options.context < 2
        or not math.isfinite(options.timeout)
        or options.timeout <= 0
    ):
        parser.error("Expected context >= 2 and a finite positive timeout.")
    names = [n for v in options.tests for n in v.split(",")]
    if names == ["all"]:
        names = list(CASES)
    if not names or not set(names) <= set(CASES):
        parser.error("Select all or named tests from --help.")
    signal.signal(signal.SIGALRM, deadline)
    passed = total = 0
    for name in dict.fromkeys(names):
        result = run_case(name, options)
        print(json.dumps(result, separators=(",", ":")), flush=True)
        passed += int(result["ok"])
        total += 1
        if result.get("timeout") or (not result["ok"] and options.fail_fast):
            break
    planned = len(set(names))
    print(
        json.dumps(
            {
                "planned": planned,
                "tested": total,
                "passed": passed,
                "failed": total - passed,
                "skipped": planned - total,
                "ok": passed == planned,
            }
        ),
        flush=True,
    )
    return int(passed != planned)


if __name__ == "__main__":
    raise SystemExit(main())
