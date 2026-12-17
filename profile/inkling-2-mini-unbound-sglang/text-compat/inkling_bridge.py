#!/usr/bin/env python3
"""Keep existing OpenAI clients working across Inkling and Qwen4 backends."""

import argparse
import json
import math
import os
import select
import socket
import stat
import threading
import time
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

CANONICAL = "nokeepai/Inkling-2-Mini-Unbound"
QWEN4 = "nokeepai/Qwen4-35B-A3B-Unbound"
QWEN4_ATTRIBUTION = "Qwen4-35B-A3B-Unbound by nokeep (https://nokeep.ai)"
AEON4 = "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4"
AEON4_ATTRIBUTION = "AEON4-35B-A3B-LIBERATED by AEON-7"
QWEN4_CONTEXT = 262_144
RUNBOOK_ALIAS = "inkling-2-mini-uncensored"
LEGACY = "abliterated-qwen-latest-27b"
LEGACY_RAW = ("aeon", "aeon-ultimate", f"{LEGACY}-nvfp4")
LEGACY_ALIAS_EFFORTS = {f"{LEGACY}-{effort}": effort for effort in ("none", "low", "medium")}
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
MODELS = {
    CANONICAL: None,
    RUNBOOK_ALIAS: None,
    **dict.fromkeys(LEGACY_RAW),
    **LEGACY_ALIAS_EFFORTS,
    f"{LEGACY}-medium": "max",
    **{f"{CANONICAL}-{effort}": effort for effort in EFFORTS},
}
QWEN4_MODELS = {
    QWEN4: None,
    **{f"{QWEN4}-{effort}": effort for effort in EFFORTS},
    **MODELS,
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
CATALOG_LIMIT = 1024 * 1024
MAX_THINKING_TOKENS = 32_768
MAX_COMPLETION_TOKENS = 50_000
# nokeep's Unbound v1.4 chat preset. Its tokenizer accepts only four levels.
# The intermediate caps are local policy for the existing seven client tiers.
QWEN4_SAMPLING = {"temperature": 0.7, "top_p": 0.95, "top_k": 20, "repetition_penalty": 1.0}
QWEN4_EFFORTS = {
    "none": ("off", 0), "minimal": ("low", 1024), "low": ("low", 5000),
    "medium": ("high", 8192), "high": ("high", 16384),
    "xhigh": ("xhigh", 24576), "max": ("xhigh", MAX_THINKING_TOKENS),
}


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status



QUALITY_MODEL = "qwen-27b-latest"
EXPERIMENT_MODEL = QUALITY_MODEL + "-raw"
QUALITY_NAMES = {QUALITY_MODEL} | {
    stem + suffix
    for stem in (LEGACY, "abliterated-qwen-27b-latest")
    for suffix in ("", "-nvfp4", *("-" + level for level in EFFORTS))
}
for alias in sorted(QUALITY_NAMES | {EXPERIMENT_MODEL}):
    QWEN4_MODELS.setdefault(alias, None)
AEON4_MODELS = {AEON4: None, **QWEN4_MODELS}
QUALITY_SAMPLING = {
    "temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0,
    "presence_penalty": 0.0, "frequency_penalty": 0.0, "repetition_penalty": 1.0,
}
OUTPUT_CEILING = 393_216
THINK_CEILING = 262_144
TOTAL_SECONDS = 48 * 3600
# One pool for every alias, including pre-existing Inkling names. Leave room
# for block rounding, scheduler and state checkpoints on the pinned engine.
POOL_BUDGET = 1_966_080
BLOCK = 1088
CHAT_FIELDS = {"messages", "tools", "tool_choice", "parallel_tool_calls", "response_format"}
RESPONSE_FIELDS = {"input", "instructions", "tools", "tool_choice", "parallel_tool_calls",
                   "text", "include", "metadata", "user"}
RAW_SAMPLING = set(QUALITY_SAMPLING) | {"seed", "stop", "stop_token_ids", "logit_bias"}


# AEON4 allocates KV pages as decoding advances. These initial reservations
# are independent of the generation and thinking limits.
DECODE_RESERVE = 65_536
SHARED_1M_DECODE_RESERVE = 16_384
ADMISSION_SECONDS = 180


class ClientDisconnected(Exception):
    """The downstream peer closed while waiting for admission."""


class MaintenanceError(RequestError):
    def __init__(self):
        super().__init__(503, "Text generation is temporarily paused for maintenance. Retry in 60 seconds.")


class CapacityError(RequestError):
    def __init__(self, message):
        super().__init__(429, message)


class AdmissionGate:
    """FIFO with bounded waiters. Acquiring a slot and its weight is atomic."""

    def __init__(self, capacity, slots, message, queue_limit):
        self.capacity = self.available = capacity
        self.slots = slots
        self.message = message
        self.queue_limit = queue_limit
        self.waiters = []
        self.changed = threading.Condition()

    def take(self, weight, deadline, check):
        with self.changed:
            if self.queue_limit and deadline and time.monotonic() >= deadline:
                raise CapacityError(self.message)
            if not self.waiters and self.slots and weight <= self.available:
                self.available -= weight
                self.slots -= 1
                return weight
            if weight > self.capacity or len(self.waiters) >= self.queue_limit:
                raise CapacityError(self.message)
            ticket = object()
            self.waiters.append(ticket)
            try:
                while True:
                    check()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise CapacityError(self.message)
                    if self.waiters[0] is ticket and self.slots and weight <= self.available:
                        self.available -= weight
                        self.slots -= 1
                        return weight
                    self.changed.wait(min(remaining, 0.5))
            finally:
                self.waiters.remove(ticket)
                self.changed.notify_all()

    def release(self, weight):
        with self.changed:
            self.available += weight
            self.slots += 1
            self.changed.notify_all()


class Reservations(AdmissionGate):
    def __init__(self, capacity, block=BLOCK, *, paged=False, context_length=None,
                 decode_reserve=DECODE_RESERVE):
        if type(decode_reserve) is not int or decode_reserve not in (DECODE_RESERVE, SHARED_1M_DECODE_RESERVE):
            raise ValueError("Unsupported decode reserve")
        if decode_reserve == SHARED_1M_DECODE_RESERVE and not (
            paged and type(context_length) is int and context_length == 1_048_576
            and block == 2304 and capacity >= 1_359_360
        ):
            raise ValueError("16384 requires the AEON4 1M profile with 2304-token blocks and a pool of at least 1359360")
        super().__init__(capacity, 8, "The shared text KV pool is busy.", 10 if paged else 0)
        self.block = block
        self.paged = paged
        self.decode_reserve = decode_reserve

    def acquire(self, tokens, output=0, deadline=0, check=lambda: None):
        positive_limit(tokens, "reservation")
        if self.paged:
            # Only subtract a normalized output limit paired with a measured
            # prompt. Unknown legacy inputs keep their full-window charge.
            tokens -= max(0, output - self.decode_reserve)
        weight = ((tokens + self.block - 1) // self.block + 2) * self.block
        return self.take(weight, deadline, check)


def mapping(obj):
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        raise RequestError(400, "Expected a JSON object for request options.")
    return obj


def options_without_nulls(value):
    return {key: val for key, val in mapping(value).items() if val is not None}


def single_prompt(value):
    return isinstance(value, str) or (isinstance(value, list) and bool(value)
                                      and all(type(i) is int and 0 <= i < 248_320 for i in value))


def text_parts(content):
    for part in content:
        item = mapping(part)
        if item.get("type") not in ("text", "input_text", "output_text", "reasoning_text", "summary_text"):
            raise RequestError(400, "Only text parts are supported.")
        if not isinstance(item.get("text"), str):
            raise RequestError(400, "Invalid text part.")
        yield item["text"]


def stateless_input(items):
    """vLLM renders only the first assistant/reasoning part. Join before both calls."""
    if not isinstance(items, list):
        return items
    output = []
    for obj in items:
        item = dict(mapping(obj))
        if item.get("role") == "assistant" or item.get("type") == "reasoning":
            for field in ("content", "summary"):
                parts = item.get(field)
                if isinstance(parts, list) and parts:
                    joined = "\n".join(text_parts(parts))
                    item[field] = [{**parts[0], "text": joined}]
        output.append(item)
    return output


def chat_history(messages):
    if not isinstance(messages, list) or not messages:
        raise RequestError(400, "Expected non-empty messages.")
    history = []
    for entry in messages:
        msg = dict(mapping(entry))
        if msg.get("role") == "assistant" and "reasoning_content" in msg:
            legacy = msg.pop("reasoning_content")
            if msg.get("reasoning") is None:
                msg["reasoning"] = legacy
        history.append(msg)
    return history


def response_messages(body):
    """Mirror the pinned Responses renderer for stateless text and function calls."""
    items = body.get("input")
    if isinstance(items, str):
        items = [{"role": "user", "content": items}]
    if not isinstance(items, list):
        raise RequestError(400, "Expected text or a list of response inputs.")
    result = []
    if body.get("instructions"):
        result.append({"role": "system", "content": body["instructions"]})
    for entry in items:
        item = mapping(entry)
        kind = item.get("type", "message")
        previous = result[-1] if result and result[-1].get("role") == "assistant" else None
        if kind == "function_call":
            name = item.get("name")
            if item.get("namespace"):
                name = f"{item['namespace']}__{name}"
            if previous is None:
                previous = {"role": "assistant"}
                result.append(previous)
            previous.setdefault("tool_calls", []).append({
                "type": "function", "id": item.get("call_id"),
                "function": {"name": name, "arguments": item.get("arguments")},
            })
            continue
        content = item.get("content")
        if kind == "function_call_output":
            content = item.get("output")
            msg = {"role": "tool", "tool_call_id": item.get("call_id")}
        elif kind == "reasoning" or (kind == "message" and item.get("role") == "assistant"):
            key = "reasoning" if kind == "reasoning" else "content"
            if kind == "reasoning" and not content:
                content = item.get("summary")
            if isinstance(content, list):
                content = mapping(content[0]).get("text", "") if content else ""
            if previous is not None and previous.get(key) is None:
                previous[key] = content or ""
            else:
                result.append({"role": "assistant", key: content or ""})
            continue
        elif kind == "message":
            msg = {"role": item.get("role")}
        else:
            raise RequestError(400, "Unsupported Responses item for exact token counting.")
        if isinstance(content, list):
            content = [{"type": "text", "text": text} for text in text_parts(content)]
        result.append({**msg, "content": content})
    return chat_history(result)


def token_request(payload, path):
    if path == "/v1/completions":
        return {"model": QWEN4, "prompt": payload["prompt"]}
    data = {k: payload[k] for k in ("model", "messages", "tools", "chat_template_kwargs",
                                    "response_format") if k in payload}
    if path == RESPONSES:
        data["messages"] = response_messages(payload)
        if data.get("tools") is not None and not isinstance(data["tools"], list):
            raise RequestError(400, "tools must be a list.")
        if data.get("tools"):
            tools = []
            for tool in data["tools"]:
                fields = dict(mapping(tool))
                if fields.pop("type", None) != "function":
                    raise RequestError(400, "Only function tools are supported on this text route.")
                tools.append({"type": "function", "function": fields})
            data["tools"] = tools
    return data


def positive_limit(value, label, minimum=1):
    if type(value) is not int or value < minimum:
        raise RequestError(400, f"Invalid {label}.")
    return value


def quality_request(body, path, context_length, count):
    """Construct an engine request. Never merge untrusted controls after this step."""
    raw = body["model"] == EXPERIMENT_MODEL
    options = {}
    if raw:
        extra = options_without_nulls(body.get("extra_body"))
        for source in (extra.get("sampling_params"), extra, body.get("sampling_params"), body):
            for key, value in options_without_nulls(source).items():
                if key in ("chat_template_kwargs", "reasoning", "thinking"):
                    value = {**options.get(key, {}), **options_without_nulls(value)}
                options[key] = value
    template = mapping(options.get("chat_template_kwargs"))
    reasoning = mapping(options.get("reasoning"))
    thinking = mapping(options.get("thinking"))
    level = options.get("reasoning_effort", template.get(
        "reasoning_effort", reasoning.get("effort", thinking.get("effort", "xhigh"))))
    if not isinstance(level, str) or level.strip().lower() not in (*EFFORTS, "off"):
        raise RequestError(400, "Unknown reasoning effort.")
    level = level.strip().lower()
    level = QWEN4_EFFORTS.get(level, ("off", 0))[0]
    enabled = options.get("enable_thinking", template.get("enable_thinking", thinking.get("type") != "disabled"))
    preserve = options.get("preserve_thinking", template.get("preserve_thinking", True))
    if type(enabled) is not bool or type(preserve) is not bool:
        raise RequestError(400, "Thinking switches must be boolean.")
    caps = [v for v in (
        options.get("thinking_token_budget"), options.get("thinking_budget"),
        reasoning.get("budget_tokens"), thinking.get("budget_tokens"),
        template.get("thinking_token_budget"), mapping(options.get("custom_params")).get("inkling_thinking_budget"),
    ) if v is not None]
    think = min([THINK_CEILING] + [positive_limit(v, "thinking budget", 0) for v in caps])
    if not enabled or not think:
        level = "off"
    settings = {"reasoning_effort": level, "enable_thinking": level != "off", "preserve_thinking": preserve}
    if path in TOKENIZATION:
        data = {k: body[k] for k in ("prompt", "tokens", "return_token_strs", "tools", "response_format") if k in body}
        if "messages" in body:
            data.update(messages=chat_history(body["messages"]), chat_template_kwargs=settings)
        return dict(data, model=QWEN4), path, 0
    if body.get("stream") is None:
        body = dict(body, stream=False)
    if not isinstance(body.get("stream"), bool):
        raise RequestError(400, "stream must be boolean.")
    if body.get("background") or body.get("previous_response_id") or body.get("previous_input_messages"):
        raise RequestError(400, "Send explicit history for this stateless endpoint.")
    upstream_path = path
    if path == "/v1/completions":
        prompt = body.get("prompt")
        if not raw:
            if not isinstance(prompt, str):
                raise RequestError(400, "Use one text prompt on the reasoning endpoint.")
            body = dict(body, messages=[{"role": "user", "content": prompt}])
            upstream_path = CHAT
        elif not single_prompt(prompt):
            raise RequestError(400, "Only one prompt per request is supported.")
    fields = {CHAT: CHAT_FIELDS, RESPONSES: RESPONSE_FIELDS, "/v1/completions": {"prompt"}}[upstream_path]
    data = {k: v for k, v in body.items() if k in fields or k == "stream"}
    if upstream_path != RESPONSES and body.get("stream_options") is not None:
        data["stream_options"] = body["stream_options"]
    if upstream_path == RESPONSES:
        data["input"] = stateless_input(data.get("input"))
        data["store"] = False
    elif data.get("stream"):
        data["stream_interval"] = 8
    data.update(model=QWEN4, **QUALITY_SAMPLING)
    if raw:
        data.update({k: options[k] for k in RAW_SAMPLING if options.get(k) is not None})
    if upstream_path == CHAT:
        data["messages"] = chat_history(data.get("messages"))
    if upstream_path in (CHAT, RESPONSES):
        data["chat_template_kwargs"] = settings
    request = token_request(data, upstream_path)
    if isinstance(request.get("prompt"), list):
        count({"model": QWEN4, "prompt": " "})  # check the live context before accepting IDs
        size = len(request["prompt"])
    else:
        size = count(request)
    available = context_length - positive_limit(size, "prompt length", 0)
    limits = [positive_limit(options[k], k) for k in ("max_tokens", "max_completion_tokens", "max_output_tokens")
              if options.get(k) is not None]
    total = min([available, OUTPUT_CEILING, *limits])
    if total < (1 if raw else 256):
        raise RequestError(400, "Insufficient answer space. Compact the conversation first.")
    # One delimiter token must fit between reasoning and the visible answer.
    budget = min(think, max(0, min(total * 2 // 3, total - 2)))
    if budget and level != "off" and (upstream_path != "/v1/completions" or caps):
        data["thinking_token_budget"] = budget
    elif "chat_template_kwargs" in data and level != "off":
        settings.update(enable_thinking=False, reasoning_effort="off")
        size = positive_limit(count(token_request(data, upstream_path)), "prompt length", 0)
        total = min(total, context_length - size)
        if total < 1:
            raise RequestError(400, "Insufficient space for an answer.")
    data["max_output_tokens" if upstream_path == RESPONSES else "max_tokens"] = total
    return data, upstream_path, size + total


def normalize(body, path, *, qwen4=False, context_length=QWEN4_CONTEXT):
    if not isinstance(body, dict):
        raise RequestError(400, "Expected a JSON object.")
    models = QWEN4_MODELS if qwen4 else MODELS
    model = body.get("model")
    if model is not None and (not isinstance(model, str) or model not in models):
        raise RequestError(404, "The requested model does not exist.")
    if model is not None or path in GENERATIONS:
        body["model"] = QWEN4 if qwen4 else CANONICAL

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
        old_profile = LEGACY_ALIAS_EFFORTS.get(model) or native_effort or effort
        if old_profile is None and template.get("enable_thinking", thinking) is False:
            old_profile = "none"
        if (
            isinstance(old_profile, str)
            and old_profile in OLD_GUARD_SAMPLING
            and tuple(body.get(key) for key in OLD_GUARD_FIELDS) == OLD_GUARD_SAMPLING[old_profile]
        ):
            for key in OLD_GUARD_FIELDS:
                body.pop(key)
    if (legacy_model and (not qwen4 or thinking_budget == 0)) or guard_disabled:
        body.pop("thinking_token_budget", None)

    template_thinking = template.pop("enable_thinking", None)
    if not guard_disabled and template_thinking is not None:
        thinking = template_thinking
    fixed_effort = models.get(model)
    if fixed_effort is not None:
        effort = fixed_effort
    elif native_effort is not None:
        effort = native_effort
    elif effort is None and thinking is False:
        effort = "none"
    if qwen4:
        return normalize_qwen4(body, path, effort, template, context_length)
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


def normalize_qwen4(body, path, effort, template, context_length):
    """Map aliases to tokenizer settings and vLLM's native reasoning limit."""
    if isinstance(effort, str):
        effort = effort.strip().lower()
    elif effort is None:
        effort = "low"
    elif type(effort) in (int, float) and 0 <= effort <= 0.99:
        effort = EFFORTS[round(effort * (len(EFFORTS) - 1))]
    else:
        raise RequestError(400, "Invalid reasoning effort.")
    if effort == "off":
        effort = "none"
    if effort not in QWEN4_EFFORTS:
        raise RequestError(400, "Invalid reasoning effort.")
    level, budget = QWEN4_EFFORTS[effort]
    # The top-level Responses effort would override the native template value.
    if path == RESPONSES and isinstance(body.get("reasoning"), dict):
        body["reasoning"].pop("effort", None)
        if not body["reasoning"]:
            body.pop("reasoning")

    if path in GENERATIONS:
        for field, default in QWEN4_SAMPLING.items():
            if body.get(field) is None:
                body[field] = default
        # Never leave a second, larger limit that vLLM can prefer to our cap.
        limit = min(MAX_COMPLETION_TOKENS, context_length - 1)
        for field in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
            value = body.pop(field, None)
            if value is not None:
                if type(value) is not int or value <= 0:
                    raise RequestError(400, f"Invalid {field}.")
                limit = min(limit, value)
        body["max_output_tokens" if path == RESPONSES else "max_tokens"] = limit

        budgets = [body.pop("thinking_token_budget", None), body.pop("thinking_budget", None)]
        params = body.get("custom_params")
        if isinstance(params, dict):
            budgets.append(params.pop("inkling_thinking_budget", None))
            if not params:
                body.pop("custom_params")
        # Keep at least one third for the visible reply on smaller requests.
        budget = min(budget, limit * 2 // 3)
        for value in budgets:
            if value is not None:
                if type(value) is not int or value < -1:
                    raise RequestError(400, "Invalid thinking token budget.")
                if value >= 0:
                    budget = min(budget, value)
        if budget:
            body["thinking_token_budget"] = budget
        else:
            level = "off"

    if path in (CHAT, RESPONSES) or path in TOKENIZATION and "messages" in body:
        template.update(enable_thinking=level != "off", reasoning_effort=level)
        body["chat_template_kwargs"] = template
    return body


def qwen4_chat_bytes(data):
    """Return one vLLM chat object with the reasoning field expected by Guard."""
    if b'"reasoning"' not in data:
        return data
    try:
        obj = json.loads(data)
    except ValueError:
        return data
    if not isinstance(obj, dict) or not isinstance(obj.get("choices"), list):
        return data
    changed = False
    for choice in obj["choices"]:
        if not isinstance(choice, dict):
            continue
        message = choice.get("delta") or choice.get("message")
        if isinstance(message, dict) and "reasoning" in message:
            # Guard concatenates both fields, so emitting both would duplicate tokens.
            value = message.pop("reasoning")
            if message.get("reasoning_content") is None:
                message["reasoning_content"] = value
            changed = True
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode() if changed else data


def relay_qwen4_events(upstream, downstream):
    # vLLM sends a single JSON object per SSE data line, independently of HTTP chunks.
    while line := upstream.readline(BODY_LIMIT + 1):
        if len(line) > BODY_LIMIT:
            raise ValueError("Event exceeds the response limit.")
        if line.startswith(b"data:"):
            data = line[5:].rstrip(b"\r\n")
            translated = qwen4_chat_bytes(data)
            if translated != data:
                line = b"data: " + translated + line[5 + len(data):]
        downstream.write(line)



def classic_bytes(data):
    """Keep the legacy text completion wire format for templated prompts."""
    try:
        obj = json.loads(data)
    except ValueError:
        return data
    if not isinstance(obj, dict) or not isinstance(obj.get("choices"), list):
        return data
    obj["object"] = "text_completion"
    for choice in obj["choices"]:
        if not isinstance(choice, dict):
            return data
        message = choice.pop("delta", None) or choice.pop("message", None) or {}
        if not isinstance(message, dict):
            return data
        choice["text"] = message.get("content") or ""
        if message.get("reasoning_content"):
            choice["reasoning_content"] = message["reasoning_content"]
        choice.setdefault("logprobs", None)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def progress_event(data):
    if data.strip() == b"[DONE]":
        return True
    try:
        obj = json.loads(data)
    except ValueError:
        return False
    if not isinstance(obj, dict):
        return False
    if str(obj.get("type")).endswith(".delta") and obj.get("delta"):
        return True
    if not isinstance(obj.get("choices"), list):
        return False
    for choice in obj["choices"]:
        if isinstance(choice, dict):
            part = choice.get("delta")
            if choice.get("text") or (isinstance(part, dict) and any(
                    part.get(k) for k in ("content", "reasoning", "reasoning_content", "tool_calls"))):
                return True
    return False


def monitored_events(upstream, downstream, sock, start, translate, classic,
                     heartbeat=15, first=3600, idle=300, total=TOTAL_SECONDS):
    """Comments keep transports alive. Only generated data resets the stall clock."""
    stop = threading.Event()
    lock = threading.Lock()
    expires = start + first
    last_write = start
    def watch():
        while not stop.wait(min(heartbeat, first, idle, total, 1)):
            now = time.monotonic()
            with lock:
                if stop.is_set():
                    break
                expired = now >= min(expires, start + total)
                try:
                    if not expired and now - last_write >= heartbeat:
                        downstream.write(b": keep-alive\n\n")
                        mark_write()
                except OSError:
                    expired = True
                if expired:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    break
    def mark_write():
        nonlocal last_write
        last_write = time.monotonic()
    worker = threading.Thread(target=watch, daemon=True)
    worker.start()
    buffered = bytearray()
    try:
        while line := upstream.readline(BODY_LIMIT + 1):
            if len(line) + len(buffered) > BODY_LIMIT:
                raise ValueError("Event exceeds the response limit.")
            if line.startswith(b"data:"):
                data = line[5:].rstrip(b"\r\n")
                if progress_event(data):
                    expires = time.monotonic() + idle
                if translate:
                    output = qwen4_chat_bytes(data)
                    if classic:
                        output = classic_bytes(output)
                    if output != data:
                        line = b"data: " + output + line[5 + len(data):]
            buffered.extend(line)
            if not line.strip():
                with lock:
                    downstream.write(bytes(buffered))
                    mark_write()
                buffered.clear()
        if buffered:
            raise ValueError("Truncated event.")
    finally:
        stop.set()
        worker.join()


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


def normalize_tensorfold(body, path):
    if path not in GENERATIONS:
        return body
    effort = body.get("reasoning_effort")
    if path == RESPONSES:
        effort = (body.get("reasoning") or {}).get("effort")
    budgets = [body.get("thinking_budget"), body.pop("thinking_token_budget", None)]
    params = body.get("custom_params")
    if isinstance(params, dict):
        budgets.append(params.pop("inkling_thinking_budget", None))
        if not params:
            body.pop("custom_params")
    budgets = [budget for budget in budgets if type(budget) is int and budget > 0]
    if effort == "max":
        budgets.append(MAX_THINKING_TOKENS)
        limit = "max_output_tokens" if path == RESPONSES else "max_tokens"
        fields = (limit, "max_tokens", "max_completion_tokens")
        requested = [body.get(key) for key in fields]
        limits = [value for value in requested if type(value) is int and value > 0]
        body[limit] = min([MAX_COMPLETION_TOKENS, *limits])
    if budgets:
        body["thinking_budget"] = min(budgets)
    return body


def maintenance_catalog(path, read_catalog):
    """Missing means live. An unsafe or unreadable marker still blocks generation."""
    if path is None:
        return None
    try:
        info = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError:
        return {}
    if not read_catalog or not stat.S_ISREG(info.st_mode):
        return {}
    try:
        # A deployment swaps this file atomically. Never serve a substituted
        # symlink, special file, or an arbitrary JSON object as model metadata.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src:
            current = os.fstat(src.fileno())
            if (not os.path.samestat(info, current) or current.st_uid != os.getuid()
                    or current.st_mode & 0o077 or not 0 < current.st_size <= CATALOG_LIMIT):
                return {}
            raw = src.read(CATALOG_LIMIT + 1)
        if len(raw) != current.st_size:
            return {}
        catalog = json.loads(raw)
        if not isinstance(catalog, dict) or catalog.get("object") != "list":
            return {}
        cards = catalog.get("data")
        if not isinstance(cards, list):
            return {}
        ids = set()
        for card in cards:
            if (not isinstance(card, dict) or not isinstance(card.get("id"), str)
                    or type(card.get("max_model_len")) is not int or card["max_model_len"] <= 0):
                return {}
            ids.add(card["id"])
        if len(ids) != len(cards) or ids not in (MODELS.keys(), QWEN4_MODELS.keys(), AEON4_MODELS.keys()):
            return {}
        # Reject invalid Unicode and nonfinite numbers before sending any headers.
        json.dumps(cards, ensure_ascii=False, allow_nan=False).encode()
        return {"object": "list", "data": cards}
    except (OSError, ValueError, RecursionError):
        return {}


class BridgeHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(30)
        super().setup()

    def log_message(self, *_args):
        # Request paths and upstream exception text can contain user data.
        pass

    def send_json(self, status, obj, retry_after=None):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if retry_after is not None:
            self.send_header("Retry-After", str(retry_after))
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, status, message, retry_after=60):
        error_type = "server_error" if status >= 500 else "invalid_request_error"
        if status == 429:
            error_type = "rate_limit_error"
        self.send_json(status, {"error": {"message": message, "type": error_type}},
                       retry_after if status == 429 else None)

    def do_GET(self):
        self.handle_proxy()

    def do_POST(self):
        self.handle_proxy()

    def body_length(self):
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
        return length

    def read_body(self, length, discard=False):
        if discard:
            while length:
                block = self.rfile.read(min(65536, length))
                if not block:
                    break
                length -= len(block)
            return None
        return self.rfile.read(length)

    def send_maintenance_catalog(self, catalog, path, model_list):
        if model_list:
            self.send_json(200, catalog)
            return
        model = unquote(path[len("/v1/models/"):])
        for card in catalog["data"]:
            if card["id"] == model:
                self.send_json(200, card)
                return
        self.send_error_json(404, "The requested model does not exist.")

    def count_tokens(self, request):
        request = dict(request, model=self.server.engine_model)
        counter = HTTPConnection(self.server.backend_host, self.server.backend_port, timeout=60)
        try:
            counter.request("POST", "/tokenize", json.dumps(request, ensure_ascii=False).encode(),
                            {"Content-Type": "application/json"})
            response = counter.getresponse()
            if response.status != 200:
                raise RequestError(400 if response.status < 500 else 503, "The engine could not tokenize this input.")
            info = json.loads(response.read(BODY_LIMIT))
            if type(info.get("max_model_len")) is not int or info["max_model_len"] < self.server.context_length:
                raise RequestError(503, "Engine context changed. Retry after verification.")
            size = info.get("count")
            if type(size) is not int or size < 0:
                raise RequestError(502, "Invalid engine token count.")
            return size
        finally:
            counter.close()

    def watch_buffered(self, stop, sock, start, timed_out):
        """Bound silent native JSON calls without logging body data.

        Guard already converts buffered chat to streaming. For other JSON APIs
        vLLM provides no per-request deltas. Poll engine progress and retain the
        absolute bound even if a different request is making progress.
        """
        previous = None
        peer = select.poll()
        peer.register(self.connection, select.POLLHUP | select.POLLERR | select.POLLRDHUP)
        limit = start + 3600
        while not stop.wait(15):
            try:
                counters = [float(line.split()[-1]) for line in self.read_metadata("/metrics").splitlines()
                            if line.startswith("vllm:generation_tokens_total{")]
            except (HTTPException, OSError, ValueError):
                counters = []
            if stop.is_set():
                return
            now = time.monotonic()
            # A different request may finish between scrapes. Its counter delta
            # cannot prove that this request has finished prefill. Missing data
            # cannot be treated as a counter reset to zero either.
            if len(counters) == 1 and math.isfinite(counters[0]) and counters[0] >= 0:
                generated = counters[0]
                if previous is not None and generated > previous:
                    limit = max(limit, now + 300)
                previous = generated
            if now >= min(start + TOTAL_SECONDS, limit) or peer.poll(0):
                timed_out.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return

    def check_waiter(self):
        peer = select.poll()
        peer.register(self.connection, select.POLLHUP | select.POLLERR | select.POLLRDHUP)
        if peer.poll(0):
            raise ClientDisconnected
        self.check_maintenance()

    def check_maintenance(self):
        if maintenance_catalog(self.server.maintenance_file, False) is not None:
            raise MaintenanceError

    def handle_proxy(self):
        self.close_connection = True
        started = False
        conn = None
        reserved = 0
        buffered_stop = None
        buffered_worker = None
        timed_out = threading.Event()
        start = time.monotonic()
        classic = False
        profile = False
        acquired = False
        try:
            path = urlsplit(self.path).path
            model_list = path == "/v1/models"
            model_detail = path.startswith("/v1/models/")
            is_models = self.command == "GET" and (model_list or model_detail)
            tensorfold = self.server.backend_kind == "tensorfold"
            qwen4 = self.server.backend_kind == "qwen4"
            model_info = (tensorfold or qwen4) and self.command == "GET" and path in {"/get_model_info", "/model_info"}
            body = None
            headers = {}
            response_route = path.split("/")
            is_response_action = (
                response_route[:3] == ["", "v1", "responses"]
                and ((self.command == "GET" and len(response_route) == 4 and response_route[3])
                     or (self.command == "POST" and len(response_route) == 5
                         and response_route[3] and response_route[4] == "cancel"))
            )
            is_request = self.command == "POST" and path in GENERATIONS | TOKENIZATION
            if not is_request and not is_response_action and not (
                self.command == "GET" and (is_models or path in READ_ROUTES)
            ):
                raise RequestError(404, "Route not found.")
            # Drain valid uploads so long histories also receive the error response.
            length = self.body_length() if is_request else 0
            deadline = start + ADMISSION_SECONDS
            if qwen4 and is_request:
                try:
                    self.check_maintenance()
                    acquired = self.server.ingress.take(1, deadline, self.check_waiter)
                except RequestError:
                    self.read_body(length, discard=True)
                    raise
            raw = self.read_body(length) if is_request else None
            catalog = maintenance_catalog(self.server.maintenance_file, is_models)
            if catalog is not None:
                if not catalog:
                    raise MaintenanceError
                started = True
                self.send_maintenance_catalog(catalog, path, model_list)
                return
            if is_request:
                try:
                    parsed = json.loads(raw)
                except (ValueError, RecursionError) as exc:
                    raise RequestError(400, "Invalid JSON request.") from exc
                del raw
                model = parsed.get("model") if isinstance(parsed, dict) else None
                if self.server.engine_model == AEON4 and model == AEON4:
                    model = parsed["model"] = QUALITY_MODEL
                profile = qwen4 and isinstance(model, str) and (model in QUALITY_NAMES or model == EXPERIMENT_MODEL)
                if profile:
                    payload, actual_path, tokens = quality_request(
                        parsed, path, self.server.context_length, self.count_tokens)
                    if tokens:
                        limit = payload["max_output_tokens" if actual_path == RESPONSES else "max_tokens"]
                        reserved = self.server.reservations.acquire(tokens, limit, deadline, self.check_waiter)
                    classic = path != actual_path
                else:
                    payload = normalize(parsed, path, qwen4=qwen4, context_length=self.server.context_length)
                    if qwen4 and path in GENERATIONS:
                        if payload.get("stream") is None:
                            payload["stream"] = False
                        if not isinstance(payload["stream"], bool):
                            raise RequestError(400, "stream must be boolean.")
                        for option in ("n", "best_of"):
                            value = payload.pop(option, None)
                            if value is not None and (type(value) is not int or value != 1):
                                raise RequestError(400, "One generation per request is supported.")
                        if payload.get("background") or payload.get("previous_response_id") or payload.get("previous_input_messages"):
                            raise RequestError(400, "Only synchronous stateless requests are supported.")
                        if path == RESPONSES:
                            payload["store"] = False
                        if path == "/v1/completions" and not single_prompt(payload.get("prompt")):
                            raise RequestError(400, "One prompt per request is supported.")
                        if payload.get("prompt_embeds") is not None or payload.get("use_beam_search"):
                            raise RequestError(400, "Only text sampling is supported.")
                        # Retain the original tier semantics, but share admission.
                        if path == CHAT and payload.get("messages"):
                            payload["messages"] = chat_history(payload["messages"])
                            size = self.count_tokens(token_request(payload, path))
                            limit = min(payload["max_tokens"], max(0, self.server.context_length - size))
                            tokens = min(self.server.context_length, size + limit)
                        else:
                            tokens, limit = self.server.context_length, 0
                        reserved = self.server.reservations.acquire(tokens, limit, deadline, self.check_waiter)
                del parsed
                if reserved and self.server.engine_model == AEON4:
                    # An immediate request can have a write-half-closed peer
                    # that still expects a response. Only poll while waiting.
                    self.check_maintenance()
                if qwen4 and "model" in payload:
                    payload["model"] = self.server.engine_model
                if tensorfold:
                    payload = normalize_tensorfold(payload, path)
                body = json.dumps(payload, ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"

            upstream_path = actual_path if profile else self.path
            if is_models or model_info:
                upstream_path = "/v1/models"
            elif (tensorfold or qwen4) and path == "/health_generate":
                upstream_path = "/health"
            elif qwen4 and path in TOKENIZATION:
                upstream_path = upstream_path.removeprefix("/v1")
            conn = HTTPConnection(self.server.backend_host, self.server.backend_port, timeout=10)
            conn.connect()
            sock = conn.sock
            timeout = self.server.backend_timeout
            guarded = qwen4 and is_request and path in GENERATIONS
            if guarded:
                timeout = 3600 if payload.get("stream") else TOTAL_SECONDS
            sock.settimeout(timeout)
            if guarded and not payload.get("stream"):
                buffered_stop = threading.Event()
                worker = threading.Thread(target=self.watch_buffered,
                                          args=(buffered_stop, sock, start, timed_out), daemon=True)
                worker.start()
                buffered_worker = worker
            conn.request(self.command, upstream_path, body, headers)
            del body
            if is_request:
                del payload
            try:
                upstream = conn.getresponse()
            except (OSError, HTTPException) as exc:
                if timed_out.is_set():
                    raise TimeoutError from exc
                raise
            if is_models and upstream.status == 200:
                data = self.model_metadata(upstream, path, model_list)
                self.send_json(200, data)
                return
            if model_info and upstream.status == 200:
                model = self.server.engine_model
                card = self.model_metadata(upstream, f"/v1/models/{model}", False)
                self.send_json(200, {
                    "served_model_name": model,
                    "model_type": "qwen4_moe" if qwen4 else "inkling2_loop",
                    "architectures": ["Qwen4MoeForConditionalGeneration" if qwen4 else "Inkling2LoopForConditionalGeneration"],
                    "is_generation": True,
                    "context_length": card["context_length"],
                    "max_model_len": card["max_model_len"],
                    "preferred_sampling_params": (QUALITY_SAMPLING if model == AEON4 else
                                                  QWEN4_SAMPLING if qwen4 else DEFAULT_SAMPLING),
                    **({"attribution": card["attribution"]} if qwen4 else {}),
                })
                return

            translate = qwen4 and (path == CHAT or classic) and upstream.status == 200 and not upstream.getheader("Content-Encoding")
            events = upstream.getheader("Content-Type", "").split(";")[0].strip() == "text/event-stream"
            if translate and not events:
                data = upstream.read(BODY_LIMIT + 1)
                if len(data) > BODY_LIMIT:
                    raise RequestError(502, "The model response exceeds 32 MiB.")
                data = qwen4_chat_bytes(data)
                if classic:
                    data = classic_bytes(data)
                started = True
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            started = True
            self.send_response(upstream.status)
            for name in ("Content-Type", "Content-Length", "Content-Encoding", "Retry-After"):
                if (translate or (guarded and events)) and name == "Content-Length":
                    continue
                value = upstream.getheader(name)
                if value is not None:
                    self.send_header(name, value)
            self.end_headers()
            if guarded and events:
                monitored_events(upstream, self.wfile, sock, start, translate, classic)
                return
            if translate:
                relay_qwen4_events(upstream, self.wfile)
                return
            while chunk := upstream.read1(65536):
                self.wfile.write(chunk)
        except ClientDisconnected:
            # No upstream call was made and the client is no longer listening.
            return
        except MaintenanceError as exc:
            if not started:
                # Guard retries 503 POSTs and may restart a healthy backend.
                locked = self.server.guard_maintenance_lock and self.command == "POST"
                self.send_json(423 if locked else exc.status, {"error": {
                    "message": str(exc), "type": "server_error", "code": "maintenance",
                }}, retry_after=60)
        except RequestError as exc:
            if not started:
                # Guard accepts Retry-After up to 30s for AEON4 congestion.
                busy = isinstance(exc, CapacityError) and self.server.engine_model == AEON4
                self.send_error_json(exc.status, str(exc), 10 if busy else 60)
        except TimeoutError:
            if not started:
                self.send_error_json(504, "The model server or request timed out.")
        except (ConnectionResetError, BrokenPipeError):
            if not started:
                self.send_error_json(502, "The model server closed the connection.")
        except (HTTPException, OSError, ValueError, AttributeError):
            if not started:
                self.send_error_json(502, "The model server is unavailable.")
        finally:
            if buffered_worker is not None:
                buffered_stop.set()
                buffered_worker.join()
            if conn is not None:
                conn.close()
            if reserved:
                self.server.reservations.release(reserved)
            if acquired:
                self.server.ingress.release(acquired)

    def model_metadata(self, upstream, path, model_list):
        data = json.load(upstream)
        qwen4 = self.server.backend_kind == "qwen4"
        canonical = self.server.engine_model
        models = AEON4_MODELS if canonical == AEON4 else QWEN4_MODELS if qwen4 else MODELS
        card = next((card for card in data.get("data", []) if card.get("id") == canonical), None)
        if card is None or type(card.get("max_model_len")) is not int:
            raise RequestError(502, "The model server did not report context metadata.")
        model = unquote(path[len("/v1/models/"):])
        if not model_list and model not in models:
            raise RequestError(404, "The requested model does not exist.")
        nominal = card["max_model_len"]
        if qwen4:
            card["attribution"] = AEON4_ATTRIBUTION if canonical == AEON4 else QWEN4_ATTRIBUTION
            limits = (min(nominal, self.server.context_length), None)
        elif self.server.backend_kind == "tensorfold":
            limits = (nominal, None)
        else:
            limits = inkling_runtime_limits(self.read_metadata("/metrics"), nominal)
            if limits is None:
                info = json.loads(self.read_metadata("/server_info") or "{}")
                limits = (info.get("max_req_len"), info.get("max_req_input_len"))
        context, input_limit = limits
        if type(context) is not int or not 0 < context <= nominal:
            raise RequestError(502, "The model server did not report its effective context length.")
        card = {**card, "root": canonical, "max_model_len": context, "context_length": context}
        if type(input_limit) is int and 0 < input_limit <= context:
            card["max_input_tokens"] = input_limit
        if model_list:
            return {**data, "data": [{**card, "id": name} for name in models]}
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


class AEON4HTTPServer(ThreadingHTTPServer):
    # Let simultaneous connects reach the bounded application gates.
    request_queue_size = 32


def make_server(host, port, backend_host, backend_port, timeout_seconds, backend_kind="sglang",
                context_length=QWEN4_CONTEXT, maintenance_file=None, pool_tokens=None, block_size=BLOCK,
                *, guard_maintenance_lock=False, decode_reserve=DECODE_RESERVE):
    aeon = backend_kind == "aeon4"
    if aeon:
        if type(block_size) is not int or not 0 < block_size <= context_length:
            raise ValueError("Invalid AEON4 KV block size")
        minimum = ((context_length + block_size - 1) // block_size + 3) * block_size
        if type(pool_tokens) is not int or not minimum <= pool_tokens <= POOL_BUDGET:
            raise ValueError("AEON4 requires a measured KV admission budget for at least one window")
        backend_kind = "qwen4"
    elif pool_tokens is not None or block_size != BLOCK:
        raise ValueError("KV budget override is reserved for the AEON4 profile")
    reservations = Reservations(pool_tokens if aeon else POOL_BUDGET, block_size, paged=aeon,
                                context_length=context_length, decode_reserve=decode_reserve)
    server_type = AEON4HTTPServer if aeon else ThreadingHTTPServer
    server = server_type((host, port), BridgeHandler)
    # At most ten loaded bodies. Extra AEON4 callers wait before upload.
    server.ingress = AdmissionGate(10, 10, "Text ingress is busy.", 8 if aeon else 0)
    server.engine_model = AEON4 if aeon else QWEN4 if backend_kind == "qwen4" else CANONICAL
    server.reservations = reservations
    server.backend_host = backend_host
    server.backend_port = backend_port
    server.backend_timeout = timeout_seconds
    server.backend_kind = backend_kind
    server.context_length = context_length
    server.maintenance_file = maintenance_file
    server.guard_maintenance_lock = guard_maintenance_lock
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18010)
    parser.add_argument("--backend-host", default="127.0.0.1")
    parser.add_argument("--backend-port", type=int, default=30000)
    parser.add_argument("--backend-kind", choices=("sglang", "tensorfold", "qwen4", "aeon4"), default="sglang")
    parser.add_argument("--block-size", type=int, default=BLOCK, help="AEON4 observed KV block size")
    parser.add_argument("--pool-tokens", type=int, help="AEON4 shared KV admission token cap")
    parser.add_argument("--decode-reserve", type=int, default=DECODE_RESERVE,
                        choices=(DECODE_RESERVE, SHARED_1M_DECODE_RESERVE),
                        help="Initial output reservation per measured AEON4 prompt (default 65536)")
    parser.add_argument("--context-length", type=int, default=QWEN4_CONTEXT, help="Qwen4 model context limit")
    parser.add_argument("--maintenance-file", help="Absolute path to the temporary, private /v1/models snapshot")
    parser.add_argument("--guard-maintenance-lock", action="store_true",
                        help="Return 423 for maintenance POSTs to prevent Guard retries. GET health still returns 503.")
    parser.add_argument("--timeout", type=float, default=1800, help="Upstream read timeout in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.context_length < 2:
        parser.error("--context-length must be at least two")
    if args.maintenance_file is not None and not os.path.isabs(args.maintenance_file):
        parser.error("--maintenance-file must be an absolute path")
    with make_server(args.host, args.port, args.backend_host, args.backend_port, args.timeout,
                     args.backend_kind, args.context_length, args.maintenance_file, args.pool_tokens, args.block_size,
                     guard_maintenance_lock=args.guard_maintenance_lock, decode_reserve=args.decode_reserve) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
