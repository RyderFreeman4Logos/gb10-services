"""Synthetic checks inside a private staging directory. Run with the Qwen4 probe files beside this file."""

import json
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import inkling_bridge as bridge
import long_context
import qualify as q

ROOT = Path(__file__).resolve().parent
HERE = Path(".")


def plateau(tested_context=1048576, *, reserve_4g=False):
    low, high = 5 * q.GIB_KIB, 7 * q.GIB_KIB
    if reserve_4g:
        # Enforce the safety floor on every sample. Judge spare capacity
        # by its median, with a separate ceiling for brief increases.
        low, high = 33 * q.GIB_KIB // 8, 21 * q.GIB_KIB // 4
    values = []
    start = time.monotonic()
    while True:
        if not q.drained():
            raise RuntimeError("Unexpected traffic during private trial")
        now, free = q.sample(HERE, "plateau")
        if reserve_4g and not values:
            # Count the full minute from the first idle memory observation.
            start = now
        values.append(free)
        if now - start >= 60:
            break
        time.sleep(1)
    median = statistics.median(values)
    return {
        "n": len(values),
        "seconds": now - start,
        "min_kib": min(values),
        "max_kib": max(values),
        "median_kib": median,
        "long": tested_context == 1048576,
        "tested_context": tested_context,
        "accepted": len(values) >= 60
        and low <= min(values) <= max(values) <= high
        and (not reserve_4g or median <= 5 * q.GIB_KIB),
    }


def check(command, *options):
    with (
        open(command + ".jsonl", "x") as result,
        subprocess.Popen(
            [sys.executable, "-B", ROOT / (command + ".py"), *options], stdout=result
        ) as proc,
    ):
        try:
            while proc.poll() is None:
                q.sample(HERE, command)
                time.sleep(1)
            if proc.returncode:
                raise RuntimeError(command + " failed")
        finally:
            if proc.poll() is None:
                proc.kill()


def main():
    if sys.argv[1:] == ["--shared-4g"]:
        with q.shared_4g_reserve():
            run(reserve_4g=True)
    else:
        run()


def run(*, reserve_4g=False):
    full = reserve_4g or sys.argv[1:] == ["--shared-1m"]
    shared = full or sys.argv[1:] == ["--shared"]
    upgrading = shared or sys.argv[1:] == ["--engine-upgrade"]
    q.MODEL = bridge.AEON4
    q.CONTEXT = 524288 if shared and not full else 1048576
    if not q.drained():
        raise RuntimeError("Expected a drained text engine")
    meta = json.loads(Path("pool.json").read_text())
    if not meta["ok"]:
        raise RuntimeError("Missing capacity evidence")
    if reserve_4g and (meta["pool_tokens"] < 1359360 or meta["block_size"] != 2304):
        raise RuntimeError("Expected at least 590 shared KV blocks of 2304 tokens")
    for _ in range(2):
        q.probe(HERE, 8192)
    port = 38010
    endpoint = f"http://127.0.0.1:{port}"
    with bridge.make_server(
        "127.0.0.1",
        port,
        "127.0.0.1",
        30001,
        1800,
        "aeon4",
        q.CONTEXT,
        None,
        meta["pool_tokens"],
        meta["block_size"],
        **({"decode_reserve": 16384} if reserve_4g else {}),
    ) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            check(
                "check-quality",
                endpoint,
                str(q.CONTEXT),
                "--timeout",
                "300",
                "--require-model",
                q.MODEL,
                *(
                    [
                        "--tests",
                        "models",
                        "chat",
                        "raw",
                        "tiny",
                        "responses-tiny",
                        "sse",
                    ]
                    if upgrading
                    else []
                ),
            )
            if not upgrading:
                check("admission_probe", "--paged")
        finally:
            server.shutdown()
            worker.join()
    q.record(HERE, phase="neighbors", **q.neighbors())
    # Check one long input on an engine update. No concurrency or throughput runs.
    probes = (262144,) if upgrading else (262144, 524288, q.CONTEXT)
    if shared:
        probes = (q.CONTEXT,)
    for n in probes:
        long_context.probe(n)
    result = plateau(n, reserve_4g=reserve_4g)
    q.record(HERE, phase="plateau", **result)
    Path("plateau.json").write_text(json.dumps(result))
    q.record(HERE, phase="neighbors-after", **q.neighbors())


if __name__ == "__main__":
    main()
