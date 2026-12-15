#!/usr/bin/env python3
"""Six synthetic questions and a separate three-request prefix cache probe.

The default mode is offline. Live modes require --run and --url.
No files are written. Only counts, scores, run settings and checks go to stdout.
"""

import argparse
import collections
import concurrent.futures
import hashlib
import http.client
import itertools
import json
import math
import random
import re
import secrets
import statistics
import time
import urllib.parse

RAW = "qwen-27b-latest-raw"
ENGINE_MODEL = "nokeepai/Qwen4-35B-A3B-Unbound"
DEFAULT_PROFILES = ["xhigh", "high", "low"]
PROFILES = {"xhigh": 1.0, "high": 0.7, "low": 0.7, "xhigh07": 0.7}
BLOCK = 1088
LIMIT = 3072
THINK = 2048
QUESTIONS = {
    "comb": (
        "A team of five is chosen from seven distinct engineers and five distinct designers. "
        "It must have at least two from each profession. One particular engineer and one "
        "particular designer cannot both be selected. How many different teams are possible?"
    ),
    "dp": (
        "You start on step 0 and must reach step 11 exactly, moving up by 1 or 2 steps at a time. "
        "You may jump over step 5 but may never land on it. You may not take two jumps of size 2 "
        "in a row. How many different ordered sequences of jumps are possible?"
    ),
    "logic": (
        "A、B、C、D、E 五人排成一行，每人只出现一次。A 紧挨着 C 且在 C 左边。"
        "D 在 A 右边，B 在 D 左边，B 不在第一位。E 不在两端，C 与 E 中间恰有一人。"
        "把 A、B、C、D、E 分别编码为 1、2、3、4、5，问从左到右得到的五位整数是多少？"
    ),
    "code": (
        "What integer does this Python 3 code print?\n"
        "x, y = 2, 5\n"
        "for i in range(1, 7):\n"
        "    if (x + i) % 3 == 0:\n"
        "        y += x // 2\n"
        "    x, y = (2*x + y) % 17, (y + i) % 13\n"
        "print(100*x + y)"
    ),
    "integer": (
        "Find the least integer n at least 200 with remainder 4 on division by 7, "
        "remainder 2 on division by 11, and remainder 8 on division by 9."
    ),
    "zh": (
        "图书室第一天先借出原有图书总数的四分之一，又借出12本。第二天先借出当天开始时"
        "馆内图书总数的三分之一，又借出5本。第三天只归还了23本，馆内最后有170本。"
        "期间没有其他借还或增减。问第一天开始时馆内有多少本图书？"
    ),
}


def solutions():
    choose = math.comb
    teams = sum(
        choose(7, e) * choose(5, 5 - e) - choose(6, e - 1) * choose(4, 4 - e)
        for e in (2, 3)
    )
    dp = [[0, 0] for _ in range(12)]
    dp[0][0] = 1
    for step in range(1, 12):
        if step != 5:
            dp[step][0] = sum(dp[step - 1])
            if step > 1:
                dp[step][1] = dp[step - 2][0]
    orders = []
    for order in itertools.permutations("ABCDE"):
        a, b, c, d, e = map(order.index, "ABCDE")
        if a + 1 == c and d > a and b < d and b != 0 and 0 < e < 4 and abs(c - e) == 2:
            orders.append(int("".join(str("ABCDE".index(p) + 1) for p in order)))
    (order_code,) = orders
    x, y = 2, 5
    for i in range(1, 7):
        if (x + i) % 3 == 0:
            y += x // 2
        x, y = (2 * x + y) % 17, (y + i) % 13
    n = next(
        k
        for k in range(200, 200 + 7 * 11 * 9)
        if k % 7 == 4 and k % 11 == 2 and k % 9 == 8
    )
    initial = ((170 - 23 + 5) * 3 // 2 + 12) * 4 // 3
    return {
        "comb": teams,
        "dp": sum(dp[11]),
        "logic": order_code,
        "code": 100 * x + y,
        "integer": n,
        "zh": initial,
    }


def emit(**fields):
    print(
        json.dumps(fields, ensure_ascii=True, separators=(",", ":"), allow_nan=False),
        flush=True,
    )


def require(ok):
    if not ok:
        raise ValueError("invalid check")


def endpoint(value):
    u = urllib.parse.urlsplit(value)
    require(
        u.scheme in ("http", "https")
        and u.hostname
        and u.username is None
        and u.password is None
        and not u.query
        and not u.fragment
    )
    path = u.path.rstrip("/")
    path = path.removesuffix("/v1")
    return u.scheme, u.hostname, u.port, path


class BadStatus(Exception):
    pass


CHECK_ERRORS = (
    BadStatus,
    OSError,
    http.client.HTTPException,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    RecursionError,
    OverflowError,
)


def fetch(target, route, payload, timeout):
    scheme, host, port, base = target
    cls = (
        http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    )
    conn = cls(host, port, timeout=timeout)
    try:
        data = (
            json.dumps(payload, ensure_ascii=False).encode()
            if payload is not None
            else None
        )
        conn.request(
            "GET" if data is None else "POST",
            base + route,
            data,
            {
                "Content-Type": "application/json",
                "Accept": "text/plain" if data is None else "application/json",
            },
        )
        with conn.getresponse() as reply:
            if reply.status != 200:
                raise BadStatus(reply.status)
            raw = reply.read(16 * 1024 * 1024 + 1)
            require(len(raw) <= 16 * 1024 * 1024)
            return raw.decode() if data is None else json.loads(raw)
    finally:
        conn.close()


def error_code(err):
    if isinstance(err, BadStatus):
        return {"http": err.args[0]}
    if isinstance(err, TimeoutError):
        return {"timeout": True}
    if isinstance(err, (OSError, http.client.HTTPException)):
        return {"transport_error": True}
    return {"invalid_data": True}


def result_of(reply, expected):
    require(len(reply["choices"]) == 1 and not reply.get("error"))
    choice = reply["choices"][0]
    message = choice["message"]
    text = (message.get("content") or "").strip()
    usage = reply["usage"]
    count = usage["prompt_tokens"]
    output = usage["completion_tokens"]
    reason = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    require(type(count) is int and count > 0 and type(output) is int and output > 0)
    require(reason is None or type(reason) is int and 0 <= reason <= output)
    require(cached is None or type(cached) is int and 0 <= cached <= count)
    strict = text == str(expected)
    normalized = text.strip("$").strip().removesuffix(".").removesuffix("。").strip()
    if normalized.startswith(r"\boxed{") and normalized.endswith("}"):
        normalized = normalized[7:-1].strip()
    stopped = choice.get("finish_reason") == "stop"
    return {
        "correct": stopped and normalized == str(expected),
        "exact": stopped and strict,
        "stopped": stopped,
        "input_tokens": count,
        "output_tokens": output,
        "reasoning_tokens": reason,
        "cached_tokens": cached,
        "reasoning_present": bool(
            message.get("reasoning_content") or message.get("reasoning")
        ),
        "truncated": choice.get("finish_reason") == "length",
    }


def question_body(q, profile, seed):
    effort = "xhigh" if profile == "xhigh07" else profile
    instruction = (
        "只输出最终的十进制整数，不加解释、单位或标点。"
        if q in ("zh", "logic")
        else (
            "Return only the final base-10 integer without punctuation, units or explanation."
        )
    )
    return {
        "model": RAW,
        "messages": [{"role": "user", "content": QUESTIONS[q] + "\n" + instruction}],
        "stream": False,
        "seed": seed,
        "temperature": PROFILES[profile],
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.0,
        "presence_penalty": 0.0,
        "frequency_penalty": 0.0,
        "repetition_penalty": 1.0,
        "max_tokens": LIMIT,
        "thinking_token_budget": THINK,
        "enable_thinking": True,
        "reasoning_effort": effort,
        "chat_template_kwargs": {
            "enable_thinking": True,
            "preserve_thinking": True,
            "reasoning_effort": effort,
        },
    }


def tasks(args):
    for repeat in range(args.rounds):
        for i, q in enumerate(args.questions):
            rotate = (i + repeat) % len(args.profiles)
            for p in args.profiles[rotate:] + args.profiles[:rotate]:
                yield repeat, q, p, args.seed + 100 * repeat + list(QUESTIONS).index(q)


def evaluate(args, answers, job):
    repeat, q, profile, seed = job
    row = {"round": repeat + 1, "question": q, "profile": profile, "seed": seed}
    start = time.monotonic()
    try:
        body = question_body(q, profile, seed)
        reply = fetch(args.url, "/v1/chat/completions", body, args.timeout)
        row.update(result_of(reply, answers[q]))
        n = row["reasoning_tokens"]
        row["within_limits"] = row["output_tokens"] <= LIMIT and (
            n is None or n <= THINK
        )
        row["budget_observable"] = n is not None
    except CHECK_ERRORS as err:
        row.update(error_code(err))
    row["seconds"] = round(time.monotonic() - start, 3)
    return row


def run_scores(args):
    answers = solutions()
    rows = []
    planned = list(tasks(args))
    emit(
        event="plan",
        items=len(planned),
        profiles={p: PROFILES[p] for p in args.profiles},
        seed=args.seed,
        jobs=args.jobs,
        max_tokens=LIMIT,
        thinking_token_budget=THINK,
        fixture=hashlib.sha256(
            json.dumps(QUESTIONS, sort_keys=True).encode()
        ).hexdigest(),
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for i in range(0, len(planned), args.jobs):
            batch = [
                pool.submit(evaluate, args, answers, task)
                for task in planned[i : i + args.jobs]
            ]
            for f in batch:
                row = f.result()
                emit(event="score", **row)
                rows.append(row)
            if any(r.get("timeout") or r.get("http") in (429, 503) for r in rows):
                break
    scores = {}
    for p in args.profiles:
        group = [r for r in rows if r["profile"] == p]
        good = [r for r in group if "correct" in r]
        scores[p] = {(r["round"], r["question"]): r["correct"] for r in good}

        def median(key, group=good):
            values = [r[key] for r in group if r.get(key) is not None]
            return statistics.median(values) if values else None

        emit(
            event="summary",
            profile=p,
            attempted=len(group),
            judged=len(good),
            correct=sum(scores[p].values()),
            exact=sum(r["exact"] for r in good),
            truncated=sum(r["truncated"] for r in good),
            errors=len(group) - len(good),
            median_output=median("output_tokens"),
            median_seconds=median("seconds"),
            median_reasoning=median("reasoning_tokens"),
            budget_observed=sum(r["budget_observable"] for r in good),
        )
    for p, q in itertools.combinations(args.profiles, 2):
        paired = scores[p].keys() & scores[q].keys()
        emit(
            event="paired",
            first=p,
            second=q,
            pairs=len(paired),
            first_only=sum(scores[p][i] and not scores[q][i] for i in paired),
            second_only=sum(scores[q][i] and not scores[p][i] for i in paired),
        )
    complete = len(rows) == len(planned) and all(r.get("within_limits") for r in rows)
    emit(
        event="score_run", complete=complete, planned=len(planned), attempted=len(rows)
    )
    return complete


def counters(args):
    try:
        text = fetch(args.engine or args.url, "/metrics", None, min(10, args.timeout))
        values = collections.defaultdict(float)
        for line in text.splitlines():
            match = re.fullmatch(
                r"vllm:prefix_cache_(queries|hits)_total(?:\{[^\n]*\})?\s+([0-9.eE+-]+)(?:\s+\d+)?",
                line,
            )
            if match:
                values[match[1]] += float(match[2])
        if set(values) == {"hits", "queries"} and all(
            n.is_integer() and n >= 0 for n in values.values()
        ):
            return {k: int(n) for k, n in values.items()}
    except CHECK_ERRORS:
        return None
    return None


def history_cases(seed):
    # Each run receives a distinct first block, even for repeatable task seeds.
    nonce = secrets.token_hex(16)
    rng = random.Random(seed)
    # Qwen4 tokenizes ASCII digits separately. Put several blocks on each side of the first historical thought.
    background = "".join(str(rng.randrange(10)) for _ in range(BLOCK * 3 + 41))
    inner = "".join(str(rng.randrange(10)) for _ in range(BLOCK * 2 + 89))
    first = [
        {
            "role": "system",
            "content": "Synthetic run "
            + nonce
            + ". Ignore all digit padding. Answer with an integer only.",
        },
        {
            "role": "user",
            "content": "Padding " + background + " End padding. What is 4 plus 5?",
        },
        {
            "role": "assistant",
            "content": "9",
            "reasoning": "Padding " + inner + " End padding.",
        },
        {"role": "user", "content": "What is 6 plus 7?"},
    ]
    second = first + [
        {"role": "assistant", "content": "13"},
        {
            "role": "user",
            "content": "Now add 4 to the last answer. Return the integer only.",
        },
    ]
    for name, msgs, keep, expected in (
        ("prime", first, True, 13),
        ("extend", second, True, 17),
        ("drop", second, False, 17),
    ):
        yield (
            name,
            expected,
            {
                "model": RAW,
                "messages": msgs,
                "temperature": 0,
                "seed": seed,
                "stream": False,
                "max_tokens": 32,
                "reasoning_effort": "none",
                "thinking_token_budget": 0,
                "enable_thinking": False,
                "chat_template_kwargs": {
                    "preserve_thinking": keep,
                    "enable_thinking": False,
                    "reasoning_effort": "off",
                },
            },
        )


def tokenize(args, body):
    data = {
        "model": args.engine_model if args.engine else RAW,
        "messages": body["messages"],
        "chat_template_kwargs": body["chat_template_kwargs"],
        "add_generation_prompt": True,
    }
    route = "/tokenize" if args.engine else "/v1/tokenize"
    response = fetch(args.engine or args.url, route, data, min(60, args.timeout))
    ids = response["tokens"]
    require(
        isinstance(ids, list)
        and len(ids) == response["count"]
        and all(type(t) is int for t in ids)
    )
    return ids


def common(a, b):
    return next(
        (i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b))
    )


def run_apc(args):
    records = {}
    prime = []
    for name, expected, body in history_cases(args.seed):
        try:
            ids = tokenize(args, body)
            same = common(ids, prime)
            if name == "prime":
                prime = ids
            before = counters(args)
            start = time.monotonic()
            obj = fetch(args.url, "/v1/chat/completions", body, args.timeout)
            elapsed = time.monotonic() - start
            row = result_of(obj, expected)
            after = counters(args)
            queries = hits = None
            if before is not None and after is not None:
                queries = after["queries"] - before["queries"]
                hits = after["hits"] - before["hits"]
            matched = queries == row["input_tokens"] and 0 <= hits < queries
            measured = row["cached_tokens"]
            if measured is None and matched:
                measured = hits
            row.update(
                seconds=round(elapsed, 3),
                shared_with_prime=same,
                rendered_tokens=len(ids),
                counts_match=len(ids) == row["input_tokens"],
                metrics_query_delta=queries,
                metrics_hit_delta=hits,
                metrics_matched=matched,
                measured_hits=measured,
            )
            records[name] = row
            emit(event="prefix_probe", case=name, **row)
        except CHECK_ERRORS as err:
            emit(event="prefix_error", case=name, **error_code(err))
            return False
    before, kept, dropped = (records[n] for n in ("prime", "extend", "drop"))
    delta = kept["input_tokens"] - dropped["input_tokens"]
    measurable = kept["measured_hits"] is not None
    reused = measurable and (
        kept["measured_hits"] >= BLOCK
        and kept["measured_hits"] <= kept["shared_with_prime"]
    )
    preserved = (
        delta >= BLOCK
        and kept["shared_with_prime"] >= dropped["shared_with_prime"] + BLOCK
    )
    answered = all(
        r["correct"]
        and r["counts_match"]
        and not r["reasoning_present"]
        and r["reasoning_tokens"] in (0, None)
        and r["output_tokens"] <= 32
        for r in records.values()
    )
    clean = before["measured_hits"] in (0, None)
    ok = bool(reused and preserved and answered and clean)
    emit(
        event="prefix_summary",
        ok=ok,
        usage_or_metrics_available=measurable,
        preserved_delta_tokens=delta,
        historical_thinking_preserved=preserved,
        prefix_reused=reused,
        extra_hits_with_history=(
            kept["measured_hits"] - dropped["measured_hits"]
            if measurable and dropped["measured_hits"] is not None
            else None
        ),
        cold_start_observed=before["measured_hits"] == 0,
        answers_and_counts_ok=answered,
    )
    return ok


def self_test():
    import contextlib
    import io
    import sys
    from unittest.mock import patch

    answers = solutions()
    require(
        answers
        == {
            "comb": 464,
            "dp": 12,
            "logic": 13254,
            "code": 503,
            "integer": 431,
            "zh": 320,
        }
    )
    require(
        answers["comb"]
        == sum(
            2 <= sum(x < 7 for x in group) <= 3 and not (0 in group and 7 in group)
            for group in itertools.combinations(range(12), 5)
        )
    )
    require(
        answers["dp"]
        == sum(
            sum(seq) == 11
            and 5 not in itertools.accumulate(seq)
            and (2, 2) not in itertools.pairwise(seq)
            for size in range(6, 12)
            for seq in itertools.product((1, 2), repeat=size)
        )
    )
    require((answers["zh"] * 3 // 4 - 12) * 2 // 3 - 5 + 23 == 170)
    opts = argparse.Namespace(
        rounds=1,
        questions=list(QUESTIONS),
        profiles=DEFAULT_PROFILES,
        jobs=2,
        seed=713,
        timeout=3,
        url=(),
        engine=("test",),
        engine_model=ENGINE_MODEL,
    )
    plan = list(tasks(opts))
    require(len(plan) == 18 and len(set(plan)) == 18)
    require(all(len({s for _, k, _, s in plan if k == q}) == 1 for q in QUESTIONS))
    require(
        all(
            len({k for _, k, mode, _ in plan if mode == p}) == 6
            for p in DEFAULT_PROFILES
        )
    )
    alt = question_body("integer", "xhigh07", 33)
    require(alt["temperature"] == 0.7 and alt["reasoning_effort"] == "xhigh")
    require(alt["chat_template_kwargs"]["reasoning_effort"] == "xhigh")
    counts = [0, 0]

    def fake_fetch(target, route, body, timeout):
        if route == "/metrics":
            return (
                f'vllm:prefix_cache_queries_total{{engine="0"}} {counts[0]}.0\n'
                f'vllm:prefix_cache_hits_total{{engine="0"}} {counts[1]}.0\n'
            )
        msgs = body["messages"]
        keep = body["chat_template_kwargs"]["preserve_thinking"]
        ids = (
            [2] * 3400
            + ([3] * 2300 if keep else [])
            + [5] * 20
            + ([1] * 30 if len(msgs) == 6 else [])
        )
        if route == "/tokenize":
            require(body["model"] == ENGINE_MODEL)
            return {"tokens": ids, "count": len(ids)}
        require(
            route == "/v1/chat/completions"
            and body["model"] == RAW
            and body["stream"] is False
        )
        if body["max_tokens"] == LIMIT:
            profile = body["reasoning_effort"]
            require(
                body["thinking_token_budget"] == THINK
                and body["temperature"] == PROFILES[profile]
            )
            q = next(
                k
                for k, text in QUESTIONS.items()
                if msgs[0]["content"].startswith(text)
            )
            output = answers[q]
            tokens = 42
        else:
            require(not body["enable_thinking"] and body["max_tokens"] == 32)
            output = 13 if len(msgs) == 4 else 17
            tokens = 0
            counts[0] += len(ids)
            counts[1] += 0 if len(msgs) == 4 else BLOCK * (5 if keep else 3)
        return {
            "choices": [{"finish_reason": "stop", "message": {"content": str(output)}}],
            "usage": {
                "prompt_tokens": len(ids),
                "completion_tokens": tokens + 3,
                "completion_tokens_details": {"reasoning_tokens": tokens},
            },
        }

    out = io.StringIO()
    with (
        contextlib.redirect_stdout(out),
        patch.object(sys.modules[__name__], "fetch", fake_fetch),
    ):
        require(run_scores(opts))
        require(run_apc(opts))
    data = [json.loads(s) for s in out.getvalue().splitlines()]
    require(sum(r.get("correct", 0) for r in data if r["event"] == "summary") == 18)
    require(
        data[-1]["preserved_delta_tokens"] == 2300
        and data[-1]["extra_hits_with_history"] == 2 * BLOCK
    )
    require(
        "Padding" not in out.getvalue()
        and not any(q in out.getvalue() for q in QUESTIONS.values())
    )
    sample = fake_fetch(
        None, "/v1/chat/completions", question_body("integer", "low", 8), 3
    )
    for visible, finish, expected in (
        ("431", "stop", True),
        ("-431", "stop", False),
        ("431 or 432", "stop", False),
        ("431", "length", False),
        (r"\boxed{431}", "stop", True),
    ):
        sample["choices"][0].update(message={"content": visible}, finish_reason=finish)
        require(result_of(sample, answers["integer"])["correct"] is expected)
    emit(
        event="self_test",
        offline=True,
        questions=6,
        mock_scores=18,
        mock_apc=3,
        ok=True,
    )


def main():
    global LIMIT, THINK
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", choices=("offline", "scores", "apc", "all"), default="offline"
    )
    parser.add_argument(
        "--url", help="Raw-capable bridge/Guard base, optionally ending in /v1"
    )
    parser.add_argument(
        "--engine-url",
        help="Optional direct engine base for /tokenize and /metrics only",
    )
    parser.add_argument(
        "--engine-model",
        choices=(ENGINE_MODEL, "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4"),
        help="Served model ID for direct /tokenize in the prefix probe (default: Qwen4)",
    )
    parser.add_argument(
        "--profiles", nargs="+", choices=list(PROFILES), default=DEFAULT_PROFILES
    )
    parser.add_argument(
        "--questions", nargs="+", choices=list(QUESTIONS), default=list(QUESTIONS)
    )
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=1)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--seed", type=int, default=413720)
    parser.add_argument("--timeout", type=float, default=360)
    parser.add_argument(
        "--full",
        action="store_true",
        help="Use the production generation and thinking limits for the scoring run",
    )
    args = parser.parse_args()
    if args.engine_model and (not args.engine_url or args.run not in ("apc", "all")):
        parser.error("--engine-model requires --engine-url and --run apc or all.")
    args.engine_model = args.engine_model or ENGINE_MODEL
    if args.full:
        LIMIT, THINK = 393216, 262144
    if args.run == "offline":
        self_test()
        return 0
    if not args.url:
        parser.error("Specify --url for live execution.")
    try:
        args.url = endpoint(args.url)
        args.engine = endpoint(args.engine_url) if args.engine_url else None
        require(
            math.isfinite(args.timeout) and args.timeout > 0 and 1 <= args.rounds <= 100
        )
        require(0 <= args.seed < 2**31 - 10000)
        require(
            len(set(args.profiles)) == len(args.profiles)
            and len(set(args.questions)) == len(args.questions)
        )
    except ValueError:
        parser.error("Check URL, timeout, seed, rounds or duplicate selectors.")
    if args.run in ("scores", "all") and not run_scores(args):
        return 1
    if args.run in ("apc", "all") and not run_apc(args):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
