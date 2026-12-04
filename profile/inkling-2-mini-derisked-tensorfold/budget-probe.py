#!/usr/bin/env python3
"""Verify that a bounded synthetic reasoning request still returns an answer."""

import argparse
from dataclasses import dataclass, field
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


MODEL = "nokeepai/Inkling-2-Mini-Unbound"
THINKING_TOKENS = 12
OUTPUT_TOKENS = 128
QUESTION = "Work out 17 + 24. In your final answer, give only the decimal integer."
EXPECTED = re.compile(r"(?<!\d)41(?!\d)")
FINISH_REASONS = {
    "stop", "length", "content_filter", "tool_calls", "cancelled",
    "completed", "incomplete", "failed",
}


@dataclass(frozen=True)
class Case:
    route: str
    streaming: bool
    draft: bool | None = None

    def payload(self):
        common = {"stream": self.streaming, "temperature": 0}
        if self.route == "responses":
            return {
                **common,
                "model": MODEL,
                "input": QUESTION,
                "max_output_tokens": OUTPUT_TOKENS,
                "reasoning": {"effort": "max"},
                "thinking_budget": THINKING_TOKENS,
                "chat_template_kwargs": {"enable_thinking": True},
            }

        body = {
            **common,
            "model": f"{MODEL}-max" if self.route == "guard" else MODEL,
            "messages": [{"role": "user", "content": QUESTION}],
            "max_tokens": OUTPUT_TOKENS,
        }
        if self.route == "guard":
            # Guard zeroes the standard budget fields before forwarding.
            body["custom_params"] = {"inkling_thinking_budget": THINKING_TOKENS}
        else:
            body["reasoning_effort"] = "max"
            body["thinking_budget"] = THINKING_TOKENS
            body["chat_template_kwargs"] = {"enable_thinking": True}
        if self.streaming:
            body["stream_options"] = {"include_usage": True}
        if self.draft is not None:
            body["draft"] = self.draft
        return body


def count(value):
    return value if type(value) is int and value >= 0 else None


@dataclass
class Observation:
    answer_parts: list[str] = field(default_factory=list, repr=False)
    reasoning_chars: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    finish_reason: str | None = None
    saw_terminal: bool = False

    def finish(self, value):
        if isinstance(value, str):
            self.finish_reason = value if value in FINISH_REASONS else "other"

    def record_usage(self, usage, input_field, output_field):
        if not isinstance(usage, dict):
            return
        self.prompt_tokens = count(usage.get(input_field))
        self.completion_tokens = count(usage.get(output_field))
        details = usage.get(f"{output_field}_details")
        if isinstance(details, dict):
            self.reasoning_tokens = count(details.get("reasoning_tokens"))

    def chat(self, payload):
        self.record_usage(payload.get("usage"), "prompt_tokens", "completion_tokens")
        choices = payload.get("choices") or []
        if not choices:
            return
        choice = choices[0]
        self.finish(choice.get("finish_reason"))
        message = choice.get("delta") or choice.get("message") or {}
        answer = message.get("content")
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        if isinstance(answer, str):
            self.answer_parts.append(answer)
        if isinstance(reasoning, str):
            self.reasoning_chars += len(reasoning)

    def responses(self, payload):
        self.finish(payload.get("status"))
        self.saw_terminal = self.finish_reason is not None
        self.record_usage(payload.get("usage"), "input_tokens", "output_tokens")
        for item in payload.get("output") or []:
            if item.get("type") == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                        self.answer_parts.append(part["text"])
            elif item.get("type") == "reasoning":
                for part in item.get("content") or []:
                    if isinstance(part.get("text"), str):
                        self.reasoning_chars += len(part["text"])

    def receipt(self, case):
        answer = "".join(self.answer_parts).strip()
        correct = EXPECTED.search(answer) is not None
        return {
            "route": case.route,
            "stream": case.streaming,
            "draft": case.draft,
            "requested_completion_tokens": OUTPUT_TOKENS,
            "requested_reasoning_tokens": THINKING_TOKENS,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "answer_chars": len(answer),
            "reasoning_chars": self.reasoning_chars,
            "finish_reason": self.finish_reason,
            "terminal": self.saw_terminal,
            "arithmetic_passed": correct,
            "passed": (
                self.saw_terminal
                and self.finish_reason == ("completed" if case.route == "responses" else "stop")
                and self.reasoning_tokens is not None
                and 0 < self.reasoning_tokens <= THINKING_TOKENS
                and self.completion_tokens is not None
                and self.reasoning_tokens < self.completion_tokens <= OUTPUT_TOKENS
                and correct
            ),
        }


def read_reply(response, case, observation):
    if not case.streaming:
        payload = json.load(response)
        if case.route == "responses":
            observation.responses(payload)
        else:
            observation.chat(payload)
            observation.saw_terminal = observation.finish_reason is not None
        return

    for line in response:
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            observation.saw_terminal = True
            break
        payload = json.loads(data)
        if case.route != "responses":
            observation.chat(payload)
        elif payload.get("type") in ("response.completed", "response.incomplete", "response.failed"):
            observation.responses(payload["response"])
            break


def probe(opener, case, engine, guard, timeout):
    base = guard if case.route == "guard" else engine
    path = "/v1/responses" if case.route == "responses" else "/v1/chat/completions"
    request = Request(
        f"{base.rstrip('/')}{path}",
        data=json.dumps(case.payload()).encode(),
        headers={"Content-Type": "application/json"},
    )
    observation = Observation()
    failure = {}
    try:
        with opener.open(request, timeout=timeout) as response:
            read_reply(response, case, observation)
    except HTTPError as error:
        failure = {"http_status": error.code, "passed": False}
        error.close()
    except (OSError, HTTPException):
        failure = {"error": "transport", "passed": False}
    except (ValueError, AttributeError, KeyError, TypeError):
        failure = {"error": "invalid_response", "passed": False}
    return observation.receipt(case) | failure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, help="Native engine base URL")
    parser.add_argument("--guard", required=True, help="Guard aggregate base URL")
    parser.add_argument("--responses", action="store_true", help="Also require native Responses API probes")
    parser.add_argument("--timeout", type=float, default=45, help="Socket timeout in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    cases = [
        Case("native", False),
        Case("native", True),
        Case("native", True, draft=False),
        Case("guard", False),
        Case("guard", True),
    ]
    if args.responses:
        cases.extend((Case("responses", False), Case("responses", True)))

    opener = build_opener(ProxyHandler({}))
    checks = [probe(opener, case, args.engine, args.guard, args.timeout) for case in cases]
    passed = all(check["passed"] for check in checks)
    print(json.dumps({"passed": passed, "checks": checks}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
