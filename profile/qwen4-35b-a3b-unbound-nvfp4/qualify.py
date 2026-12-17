"""Content-free measurements for the isolated candidate and the final route."""

import argparse
import importlib.util
import json
import random
import re
import statistics
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

MODEL = "nokeepai/Qwen4-35B-A3B-Unbound"
ENGINE = "http://127.0.0.1:30001"
GUARD = "http://100.105.4.92:18009"
BRIDGE = "http://100.105.4.92:18010"
CONTEXT = 1048576
GIB_KIB = 1024**2
_SHARED_4G = ContextVar("shared_4g_reserve", default=False)


@contextmanager
def shared_4g_reserve():
    """Allow less than 5 GiB only in the explicit shared trial above 4 GiB."""
    token = _SHARED_4G.set(True)
    try:
        yield
    finally:
        _SHARED_4G.reset(token)


def api(path, body=None, timeout=10):
    req = urllib.request.Request(
        path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        req, timeout=timeout
    ) as response:
        return json.load(response)


def host():
    free = int(
        re.search(
            r"^MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text(), re.MULTILINE
        )[1]
    )
    sensors = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            sensor = (zone / "device/path").read_text().strip().split(".")[-1]
        except FileNotFoundError:
            continue
        if sensor in ("TSOC", "TGPU"):
            sensors[sensor] = int((zone / "temp").read_text())
    return free, sensors["TSOC"], sensors["TGPU"]


def record(path, **obj):
    with (path / "checks.jsonl").open("a") as dst:
        print(json.dumps({"at": time.time(), **obj}), file=dst, flush=True)


def sample(path, phase):
    now = time.monotonic()
    free, soc, gpu = host()
    with (path / "memory.tsv").open("a") as dst:
        print(time.time(), phase, free, soc, gpu, sep="\t", file=dst)
    if _SHARED_4G.get():
        # Guardian's stop threshold includes equality.
        if free <= 4 * GIB_KIB:
            raise RuntimeError("Available memory at or below 4 GiB")
    elif free < 5 * GIB_KIB:
        raise RuntimeError("Less than 5 GiB available")
    if max(soc, gpu) >= 93000 or min(soc, gpu) >= 91000:
        raise RuntimeError("Temperature guard reached")
    return now, free


def drained():
    with urllib.request.urlopen(ENGINE + "/metrics", timeout=5) as handle:
        data = handle.read().decode()
    values = re.findall(
        r"^vllm:num_requests_(running|waiting)(?:\{[^\n]*?\})?\s+([0-9.eE+-]+)",
        data,
        re.MULTILINE,
    )
    return {k for k, _ in values} == {"running", "waiting"} and not any(
        float(v) for _, v in values
    )


def probe(run, tokens):
    # These are generated test token IDs. Do not read real requests or responses.
    rng = random.Random(570002)
    body = {
        "model": MODEL,
        "prompt": rng.choices(range(1000, 24000), k=tokens),
        "max_tokens": 16,
        "temperature": 0,
        "ignore_eos": True,
        "add_special_tokens": False,
    }
    name = f"probe-{tokens}"
    record(run, phase=name, status="started")
    with (
        (run / "request.tmp").open("w+") as src,
        (run / "response.tmp").open("w+") as dst,
    ):
        Path(src.name).unlink()
        Path(dst.name).unlink()
        json.dump(body, src)
        src.seek(0)
        with subprocess.Popen(
            [
                "curl",
                "--silent",
                "--show-error",
                "--fail",
                "--noproxy",
                "*",
                "--max-time",
                "2400",
                "-H",
                "Content-Type: application/json",
                "--data-binary",
                "@-",
                ENGINE + "/v1/completions",
            ],
            stdin=src,
            stdout=dst,
        ) as proc:
            try:
                while True:
                    sample(run, name)
                    try:
                        rc = proc.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if proc.poll() is None:
                    proc.terminate()
            if rc:
                raise RuntimeError(f"Long probe client exited {rc}")
        dst.seek(0)
        result = json.load(dst)
    usage = result["usage"]
    actual, output = usage["prompt_tokens"], usage["completion_tokens"]
    record(
        run,
        phase=name,
        input_tokens=actual,
        output_tokens=output,
        finish=result["choices"][0]["finish_reason"],
    )
    if actual != tokens or output != 16 or not result["choices"][0].get("text"):
        raise RuntimeError("Unexpected long-context usage or missing text")


def measure(run, long):
    card = next(m for m in api(ENGINE + "/v1/models")["data"] if m["id"] == MODEL)
    if card["max_model_len"] != CONTEXT:
        raise RuntimeError("Engine context mismatch")
    record(run, phase="metadata", model=MODEL, max_model_len=card["max_model_len"])
    sample(run, "ready")
    probe(run, 8192)
    if long:
        probe(run, 262144)
        check_isolated_bridge(run)
    for _ in range(60):
        if drained():
            break
        sample(run, "draining")
        time.sleep(1)
    else:
        raise RuntimeError("Not drained")
    samples = []
    started = time.monotonic()
    while True:
        now, free = sample(run, "plateau")
        samples.append(free)
        if now - started >= 60:
            break
        time.sleep(1)
    if not drained():
        raise RuntimeError("Not idle at end of measurement")
    result = {
        "min_kib": min(samples),
        "max_kib": max(samples),
        "median_kib": statistics.median(samples),
        "n": len(samples),
        "seconds": now - started,
        "long": long,
        "accepted": long
        and len(samples) >= 60
        and now - started >= 60
        and min(samples) >= 5 * GIB_KIB
        and max(samples) <= 7 * GIB_KIB,
    }
    record(run, phase="plateau", **result)
    (run / "plateau.json").write_text(json.dumps(result, indent=2))


def chat(endpoint, model):
    reply = api(
        endpoint + "/v1/chat/completions",
        {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": "How many days are in one week? Answer with one digit.",
                }
            ],
            "temperature": 0,
            "max_tokens": 160,
            "stream": False,
        },
        timeout=150,
    )
    choice = reply["choices"][0]
    text = choice["message"].get("content") or ""
    if "7" not in text or choice["finish_reason"] != "stop":
        raise RuntimeError(f"Missing synthetic answer on {model}")
    return {
        "model": model,
        "content_chars": len(text),
        "finish": choice["finish_reason"],
    }


def neighbors():
    embedding = api(
        GUARD + "/v1/embeddings",
        {"model": "qwen3-embedding-8b", "input": "Synthetic lookup"},
        35,
    )
    ranking = api(
        GUARD + "/v1/rerank",
        {
            "model": "Querit/Querit-4B",
            "query": "day",
            "documents": ["morning and afternoon", "a wooden chair"],
        },
        35,
    )
    dim = len(embedding["data"][0]["embedding"])
    if dim < 1 or len(ranking["results"]) != 2:
        raise RuntimeError("Embedding or reranker failed")
    return {"embedding_dimensions": dim, "rerank_results": 2}


def check_isolated_bridge(run):
    """Exercise production alias translation while the real entrance is closed."""
    spec = importlib.util.spec_from_file_location(
        "bridge", Path(__file__).with_name("inkling_bridge.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with module.make_server(
        "127.0.0.1", 0, "127.0.0.1", 30001, 150, "qwen4", CONTEXT
    ) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            ids = {m["id"] for m in api(url + "/v1/models")["data"]}
            if ids != set(module.QWEN4_MODELS):
                raise RuntimeError("Missing Qwen4 or legacy aliases")
            for model in (MODEL + "-none", "abliterated-qwen-latest-27b-medium"):
                record(run, phase="isolated_alias", **chat(url, model))
                sample(run, "alias")
        finally:
            server.shutdown()
            worker.join()


def check_routes(run):
    for label, url in [("bridge", BRIDGE), ("guard", GUARD)]:
        ids = {r["id"] for r in api(url + "/v1/models")["data"]}
        original = set((run / f"{label}.before").read_text().splitlines())
        if not (original | {MODEL, MODEL + "-max"}) <= ids:
            raise RuntimeError(f"{label} lost models")
        record(run, phase=label, models=sorted(ids))
    for model in [
        MODEL + "-none",
        "abliterated-qwen-latest-27b-none",
        "nokeepai/Inkling-2-Mini-Unbound-max",
    ]:
        record(run, phase="guard_probe", **chat(GUARD, model))
    record(run, phase="pooling", **neighbors())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["short", "long", "live", "neighbors"])
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    if args.stage == "live":
        check_routes(args.run)
    elif args.stage == "neighbors":
        record(args.run, phase="pooling", **neighbors())
    else:
        measure(args.run, args.stage == "long")
