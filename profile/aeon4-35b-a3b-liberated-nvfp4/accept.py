#!/usr/bin/env python3
"""AEON4 rollout gates. Run sample and post from the same private trial directory."""

import http.client
import json
import math
import re
import sys
import tempfile
import time
from pathlib import Path

PREVIOUS = "nokeepai/Qwen4-35B-A3B-Unbound"
ROOT = "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4"
CONTEXT = 1_048_576
SHARED_CONTEXT = 524_288
SHARED_WINDOWS = {"--shared": SHARED_CONTEXT, "--shared-1m": CONTEXT}
SHARED_BLOCK = 2304
SHARED_DRAFT_LIMIT = 6
POOL_LIMIT = 1_966_080
ENGINE = 30001
BASELINE = Path("aeon4-sample.json")
PORTS = (18005, 18009, 18010, 18011, 18014, 18015)
SUFFIXES = ("", "-none", "-minimal", "-low", "-medium", "-high", "-xhigh", "-max")
RESERVED = {"aeon", "aeon-ultimate", "abliterated-qwen-latest-27b-nvfp4"}
QUALITY = {
    "qwen-27b-latest",
    "qwen-27b-latest-raw",
    "abliterated-qwen-27b-latest-nvfp4",
} | {
    stem + suffix
    for stem in ("abliterated-qwen-latest-27b", "abliterated-qwen-27b-latest")
    for suffix in SUFFIXES
}
TEXT = (
    QUALITY
    | {ROOT, "inkling-2-mini-uncensored"}
    | {
        stem + suffix
        for stem in (
            PREVIOUS,
            "nokeepai/Inkling-2-Mini-Unbound",
        )
        for suffix in SUFFIXES
    }
)
NEIGHBORS = {
    18012: {"qwen3-embedding-8b", "Qwen/Qwen3-Embedding-8B"},
    18013: {"Querit/Querit-4B", "Qwen/Qwen3-Reranker-8B", "qwen3-reranker-8b"},
}
COUNTERS = {
    "drafts": "vllm:spec_decode_num_drafts_total",
    "draft_tokens": "vllm:spec_decode_num_draft_tokens_total",
    "accepted_tokens": "vllm:spec_decode_num_accepted_tokens_total",
    "queries": "vllm:prefix_cache_queries_total",
    "hits": "vllm:prefix_cache_hits_total",
}


class Failure(Exception):
    """Only local, content-free failure descriptions may be published."""


def require(condition, reason):
    if not condition:
        raise Failure(reason)


def api(port, path, body=None):
    host = "127.0.0.1" if port == ENGINE else "100.105.4.92"
    conn = http.client.HTTPConnection(host, port, timeout=35 if body else 8)
    try:
        if body is None:
            conn.request("GET", path)
        else:
            conn.request(
                "POST", path, json.dumps(body), {"Content-Type": "application/json"}
            )
        response = conn.getresponse()
        require(response.status == 200, f"http_{port}_{response.status}")
        data = response.read(8 * 1024**2 + 1)
        require(len(data) <= 8 * 1024**2, f"oversize_{port}")
        if path in ("/metrics", "/health"):
            return data.decode()
        return json.loads(data)
    finally:
        conn.close()


def models(port):
    rows = api(port, "/v1/models")["data"]
    cards = {row["id"]: row for row in rows}
    require(len(cards) == len(rows), f"duplicate_model_{port}")
    return cards


def temperatures():
    values = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            sensor = (zone / "device/path").read_text().strip().split(".")[-1]
        except FileNotFoundError:
            continue
        if sensor in ("TSOC", "TGPU"):
            values[sensor] = int((zone / "temp").read_text())
    require(set(values) == {"TSOC", "TGPU"}, "thermal_sensors")
    require(
        0 < min(values.values()) < 91000 and max(values.values()) < 93000,
        "thermal_limit",
    )
    return values


def metric(text, name):
    """Expect exactly one series from this single-engine deployment."""
    rows = re.findall(
        rf"^{re.escape(name)}(?:\{{([^\n]*)\}})?[ \t]+([0-9.eE+-]+)[ \t]*$",
        text,
        re.MULTILINE,
    )
    require(len(rows) == 1, f"series_{name}")
    raw, number = rows[0]
    labels = re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', raw)
    fields = dict(labels)
    require(len(fields) == len(labels), f"labels_{name}")
    if name.startswith("vllm:"):
        require(
            fields.get("engine") == "0" and fields.get("model_name", ROOT) == ROOT,
            f"identity_{name}",
        )
    value = float(number)
    require(math.isfinite(value) and 0 <= value < 2**53, f"value_{name}")
    return fields, value


def capacity(text, *, shared_context=None):
    fields, value = metric(text, "vllm:cache_config_info")
    require(
        value == 1 and fields.get("enable_prefix_caching") == "True", "prefix_caching"
    )
    block = int(fields["block_size"])
    tokens = int(fields["kv_cache_size_tokens"])
    require(block > 0 and tokens > 0, "kv_config")
    if shared_context is not None:
        require(block == SHARED_BLOCK, "shared_block_size")
    blocks = fields.get("num_gpu_blocks")
    blocks = None if blocks in (None, "None") else int(blocks)
    effective = tokens if blocks is None else min(tokens, blocks * block)
    # Deduct the safety margin before rounding down. Never round the cap up.
    pool = min(POOL_LIMIT, effective * 9 // 10) // block * block
    context = CONTEXT if shared_context is None else shared_context
    minimum = ((context + block - 1) // block + 3) * block
    require(pool >= minimum, "insufficient_kv_capacity")
    return {
        "block_size": block,
        "kv_cache_size_tokens": tokens,
        "num_gpu_blocks": blocks,
        "effective_tokens": effective,
        "pool_tokens": pool,
        "minimum_tokens": minimum,
        "prefix_caching": True,
    }


def check_counts(counts, progress=False, *, shared=False):
    minimum = 1 if progress else 0
    for key in COUNTERS:
        require(type(counts[key]) is int and counts[key] >= minimum, f"counter_{key}")
    if shared:
        drafts, tokens = counts["drafts"], counts["draft_tokens"]
        require(
            counts["accepted_tokens"] <= tokens
            and drafts <= tokens <= SHARED_DRAFT_LIMIT * drafts,
            "dflash2_counts",
        )
        # Allow an idle baseline and shortened drafts. The trial must show
        # multi-token drafting in its own delta, independent of earlier work.
        if progress:
            require(tokens > drafts, "dflash2_progress")
    else:
        require(
            counts["accepted_tokens"] <= counts["draft_tokens"] == counts["drafts"],
            "mtp1_counts",
        )
    require(counts["hits"] <= counts["queries"], "prefix_counts")


def counters(text, *, shared=False):
    counts = {}
    for key, name in COUNTERS.items():
        _, value = metric(text, name)
        require(value.is_integer(), f"integer_{key}")
        counts[key] = int(value)
    check_counts(counts, shared=shared)
    return counts


def snapshot(stage, *, shared_context=None):
    context = CONTEXT if shared_context is None else shared_context
    cards = models(ENGINE)
    require(cards.keys() == {ROOT}, "engine_model")
    card = cards[ROOT]
    require(card["root"] in ("/models/aeon4", ROOT), "engine_root")
    require(
        card["max_model_len"] == context
        and card.get("context_length", context) == context,
        "engine_context",
    )
    text = api(ENGINE, "/metrics")
    result = {
        "root": ROOT,
        "context": context,
        **capacity(text, shared_context=shared_context),
    }
    if shared_context == CONTEXT:
        result["shared_1m"] = True
    if stage != "pool":
        _, started = metric(text, "process_start_time_seconds")
        require(started > 0, "process_start")
        result.update(
            process_start=started,
            counts=counters(text, shared=shared_context is not None),
        )
    return result


def compare(before, after, *, shared=False):
    # MTP and the larger shared profile now advertise the same window.
    require(
        before.get("shared_1m", False) is after.get("shared_1m", False),
        "changed_shared",
    )
    for key in after.keys() - {"counts"}:
        require(before[key] == after[key], f"changed_{key}")
    check_counts(before["counts"], shared=shared)
    delta = {k: after["counts"][k] - before["counts"][k] for k in COUNTERS}
    check_counts(delta, progress=True, shared=shared)
    return delta


def public_catalog(port, deadline, *, shared_context=None):
    context = CONTEXT if shared_context is None else shared_context
    if port == 18010:
        required = TEXT | RESERVED
    elif port in (18005, 18009):
        required = TEXT | NEIGHBORS[18012] | NEIGHBORS[18013]
    else:
        required = QUALITY
    # A Guard refresh can trail the bridge by up to one 60 s cache interval.
    # Never retry misrouting or an exposure of reserved aliases.
    while True:
        cards = models(port)
        if port == 18010 or cards.keys() not in (required, required - {ROOT}):
            break
        roots = {cards[name].get("root") for name in cards.keys() & TEXT}
        if shared_context is not None:
            # Same AEON4 route, different window. Only retry complete catalogs
            # with matching pairs of current or previously advertised lengths.
            if cards.keys() != required or roots != {ROOT}:
                break
            lengths = {
                (cards[name].get("max_model_len"), cards[name].get("context_length"))
                for name in required & TEXT
            }
            previous = SHARED_CONTEXT if context == CONTEXT else CONTEXT
            if (previous, previous) not in lengths or not lengths <= {
                (context, context),
                (previous, previous),
            }:
                break
        elif PREVIOUS not in roots or not roots <= {ROOT, PREVIOUS}:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(3)
    require(cards.keys() == required, f"catalog_{port}")
    for name in required & (TEXT | RESERVED):
        card = cards[name]
        require(card.get("root") == ROOT, f"root_{port}")
        require(
            card.get("max_model_len") == card.get("context_length") == context,
            f"context_{port}",
        )
    return len(cards)


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def neighbors():
    for port, names in NEIGHBORS.items():
        api(port, "/health")
        require(models(port).keys() == names, f"neighbor_{port}")
    # Same synthetic probes as gb10_service_ready.sh. Never persist returned data.
    vectors = api(
        18009,
        "/v1/embeddings",
        {"model": "qwen3-embedding-8b", "input": "health check"},
    )["data"]
    require(len(vectors) == 1, "embedding_count")
    vector = vectors[0]["embedding"]
    require(
        isinstance(vector, list) and any(vector) and all(map(finite, vector)),
        "embedding",
    )
    rows = api(
        18009,
        "/v1/rerank",
        {
            "model": "Querit/Querit-4B",
            "query": "What is the capital of France?",
            "documents": [
                "Paris is the capital of France.",
                "Quantum chromodynamics describes quarks and gluons.",
            ],
        },
    )["results"]
    require(
        len(rows) == 2
        and all(
            type(row["index"]) is int and row["index"] == i
            for i, row in enumerate(rows)
        ),
        "rerank_order",
    )
    scores = [row["relevance_score"] for row in rows]
    require(
        all(map(finite, scores)) and 1 >= scores[0] > scores[1] >= 0, "rerank_scores"
    )
    return {"embedding_dimensions": len(vector), "rerank_results": len(rows)}


def run(stage, *, shared_context=None):
    shared = shared_context is not None
    result = snapshot(stage, shared_context=shared_context)
    temp = temperatures()
    if stage == "sample":
        with tempfile.NamedTemporaryFile(
            dir=BASELINE.parent, mode="w", delete=False
        ) as f:
            json.dump(result, f)
        Path(f.name).replace(BASELINE)
    elif stage == "post":
        result["delta"] = compare(
            json.loads(BASELINE.read_bytes()), result, shared=shared
        )
    elif stage == "public":
        check_counts(result["counts"], progress=True, shared=shared)
        deadline = time.monotonic() + 75
        result["catalog"] = {
            port: public_catalog(port, deadline, shared_context=shared_context)
            for port in PORTS
        }
        result["neighbors"] = neighbors()
        temp = temperatures()
    return {**result, "temperature_mC": temp}


def main(args):
    shared_context = SHARED_WINDOWS.get(args[0]) if args else None
    if shared_context is not None:
        args = args[1:]
    if len(args) != 1 or args[0] not in ("pool", "sample", "post", "public"):
        print(json.dumps({"ok": False, "error": "stage"}))
        return 1
    stage = args[0]
    try:
        output = {
            "ok": True,
            "stage": stage,
            **run(stage, shared_context=shared_context),
        }
    except Failure as exc:
        output = {"ok": False, "stage": stage, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        # Server errors, invalid responses and paths can contain private values.
        output = {"ok": False, "stage": stage, "error": type(exc).__name__}
    print(json.dumps(output, allow_nan=False))
    return int(not output["ok"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
