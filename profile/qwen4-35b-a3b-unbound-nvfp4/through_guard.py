"""Exercise parsing, the request ceiling and long first-delta survival on the live Guard."""

import http.client
import json
import signal
import time
from pathlib import Path

import qualify as q


def log(**d):
    print(json.dumps(dict(s=round(time.monotonic() - started, 2), **d)), flush=True)


def poll(*_):
    q.sample(Path("."), "long-sse")
    if time.monotonic() - started > 1800:
        raise TimeoutError("long probe time limit")


if __name__ == "__main__":
    started = time.monotonic()
    signal.signal(signal.SIGALRM, poll)
    signal.setitimer(signal.ITIMER_REAL, 2, 2)
    try:
        # Over half a million tokens with a distinct item in the middle and no real data.
        chunk = " section" * 98 + " inventory record."
        body = {
            "model": "abliterated-qwen-latest-27b-none",
            "messages": [
                {
                    "role": "user",
                    "content": "Track the unique archive entry in this new register.\n"
                    + chunk * 3780
                    + "\nThe unique key for AMBER is 562397.\n"
                    + chunk * 3780
                    + "\nWhich number is the unique key for AMBER? Reply with just its digits.",
                }
            ],
            "stream": True,
            "stream_options": {"include_usage": True},
            "reasoning_effort": "none",
            "max_tokens": 1,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "thinking_token_budget": 0,
        }
        data = json.dumps(body).encode()
        log(size=len(data))
        conn = http.client.HTTPConnection("100.105.4.92", 18009, timeout=1600)
        conn.request(
            "POST",
            "/v1/chat/completions",
            data,
            {"Content-Type": "application/json", "Accept": "text/event-stream"},
        )
        r = conn.getresponse()
        log(headers=r.status)
        if r.status != 200:
            raise RuntimeError("status")
        last = 0
        interval = 0
        first = None
        pings = 0
        seen = 0
        usage = {}
        answer = ""
        finish = None
        done = False
        for line in r:
            stamp = time.monotonic() - started
            interval = max(interval, stamp - last)
            last = stamp
            if line.startswith(b":"):
                pings += 1
                if pings <= 2 or pings % 10 == 0:
                    log(heartbeat=pings)
            if not line.startswith(b"data:"):
                continue
            if line[5:].strip() == b"[DONE]":
                done = True
                break
            o = json.loads(line[5:])
            if "error" in o:
                log(error=True)
                break
            if o.get("usage"):
                usage = o["usage"]
            for choice in o.get("choices") or []:
                delta = choice.get("delta") or {}
                thought = delta.get("reasoning_content") or delta.get("reasoning") or ""
                content = delta.get("content") or ""
                if (thought or content) and first is None:
                    first = stamp
                    log(first=True)
                seen += len(thought)
                answer += content
                finish = choice.get("finish_reason") or finish
        good = "562397" in answer
        log(
            heartbeat=pings,
            max_gap=round(interval, 1),
            reason_chars=seen,
            answer_chars=len(answer),
            correct=good,
            finish=finish,
            done=done,
            usage=usage,
        )
        if not (done and finish == "stop" and good and seen and first and first > 180):
            raise SystemExit(1)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
