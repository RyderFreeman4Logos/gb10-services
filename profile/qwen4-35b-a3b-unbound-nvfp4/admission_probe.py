"""Run synthetic capacity checks against a drained, local staging bridge."""

import argparse
import concurrent.futures
import json
import threading
import time
import urllib.error
from pathlib import Path

import qualify as q

ROUTE = "http://127.0.0.1:38010/v1/chat/completions"


def pressure(repeat, cap, *, paged=False):
    start = threading.Barrier(8, timeout=15)

    def query(i):
        text = f"Synthetic batch {i}. " + "archive " * repeat
        body = {
            "model": "qwen-27b-latest-raw",
            "temperature": 0,
            "enable_thinking": False,
            "messages": [
                {
                    "role": "user",
                    "content": text + "What is 7+8? Return one integer only.",
                }
            ],
            "max_tokens": cap,
        }
        start.wait()
        try:
            answer = q.api(ROUTE, body, timeout=180)
        except urllib.error.HTTPError as error:
            if error.code == 429 and error.headers.get("Retry-After"):
                return {"status": 429}
            raise
        choice = answer["choices"][0]
        return {
            "status": 200,
            "correct": "15" in (choice["message"].get("content") or ""),
            "finished": choice["finish_reason"] == "stop",
            "usage": answer["usage"],
        }

    measurements = []
    started = time.monotonic()
    if not q.drained():
        raise RuntimeError("Busy engine")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        pending = [pool.submit(query, i) for i in range(8)]
        while True:
            _, free = q.sample(Path("."), "pressure")
            measurements.append(free)
            if all(f.done() for f in pending):
                break
            time.sleep(0.5)
        results = [f.result() for f in pending]
    successes = [r for r in results if r["status"] == 200]
    summary = {
        "cap": cap,
        "successes": len(successes),
        "limited": len(results) - len(successes),
        "stopped": sum(r["finished"] for r in successes),
        "correct": sum(r["correct"] for r in successes),
        "prompt_tokens": [r["usage"]["prompt_tokens"] for r in successes],
        "elapsed": time.monotonic() - started,
        "minimum_kib": min(measurements),
    }
    print(json.dumps(summary), flush=True)
    if not successes or summary["stopped"] != len(successes):
        raise RuntimeError("Missing or truncated answer")
    if (cap == 64 or paged) and len(successes) != 8:
        raise RuntimeError("Unexpected limit at normal load")
    if cap == 393216 and not paged and not summary["limited"]:
        raise RuntimeError("Overcommit test did not exercise pressure")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--paged", action="store_true")
    args = parser.parse_args()
    pressure(4096, 64)
    pressure(16384, 393216, paged=args.paged)
    print(json.dumps(q.neighbors()))
