"""Run only on the isolated, drained Qwen4 engine in a private evidence directory."""

import json
import random
import subprocess
import time
from pathlib import Path

import qualify as q

run = Path(".")


def tok(text):
    key = "messages" if isinstance(text, list) else "prompt"
    args = (
        {"chat_template_kwargs": {"reasoning_effort": "off", "enable_thinking": False}}
        if key == "messages"
        else {}
    )
    return q.api(
        q.ENGINE + "/tokenize",
        dict(model=q.MODEL, **{key: text}, add_special_tokens=False, **args),
    )["tokens"]


def probe(n):
    answer = "738196"
    template = tok(
        [
            {
                "role": "user",
                "content": "Read this test archive.\n\n"
                + "PLACEHOLDER"
                + "\n\nWhat is the verification number in the entry labelled KESTREL? Return only its digits.",
            }
        ]
    )
    needle = tok("\nThe verification number for KESTREL is " + answer + ".\n")
    marker = tok("PLACEHOLDER")
    idx = next(
        i for i in range(len(template)) if template[i : i + len(marker)] == marker
    )
    count = n - 256
    pad = count - len(template) + len(marker) - len(needle)
    randomizer = random.Random(n)
    block = tok(
        " Archived test record. The item in the inventory is assigned to a local branch.\n"
    )

    def filler(length):
        out = []
        while len(out) < length:
            out.extend(block)
            out.extend(randomizer.choices(range(1000, 9999), k=12))
        return out[:length]

    tokens = (
        template[:idx]
        + filler(pad // 3)
        + needle
        + filler(pad - pad // 3)
        + template[idx + len(marker) :]
    )
    if len(tokens) != count:
        raise RuntimeError("Malformed probe")
    phase = "context-" + str(n)
    q.record(run, phase=phase, started=True)
    args = {
        "model": q.MODEL,
        "prompt": tokens,
        "temperature": 0,
        "add_special_tokens": False,
        "max_tokens": 256,
    }
    start = time.monotonic()
    with (run / "long.input").open("x+") as f:
        Path(f.name).unlink()
        json.dump(args, f)
        f.seek(0)
        with subprocess.Popen(
            [
                "curl",
                "-fsS",
                "--max-time",
                "3200",
                "--noproxy",
                "*",
                "-H",
                "Content-Type: application/json",
                "--data-binary",
                "@-",
                q.ENGINE + "/v1/completions",
            ],
            stdin=f,
            stdout=subprocess.PIPE,
        ) as proc:
            try:
                while True:
                    q.sample(run, phase)
                    try:
                        data = proc.communicate(timeout=1)[0]
                        break
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if proc.poll() is None:
                    proc.terminate()
            if proc.returncode:
                raise RuntimeError(proc.returncode)
    result = json.loads(data)
    usage = result["usage"]
    ok = answer in result["choices"][0]["text"]
    q.record(
        run,
        phase=phase,
        input=usage["prompt_tokens"],
        out=usage["completion_tokens"],
        recall=ok,
        seconds=time.monotonic() - start,
    )
    if usage["prompt_tokens"] != count or not ok:
        raise RuntimeError("Recall or input size mismatch")


if __name__ == "__main__":
    m = q.api(q.ENGINE + "/v1/models")["data"][0]
    if not q.drained() or m["max_model_len"] != 1048576:
        raise RuntimeError("Expected an idle 1M engine")
    q.record(run, phase="neighbors", **q.neighbors())
    for n in (262144, 524288, 1048576):
        probe(n)
    start = time.monotonic()
    samples = []
    while True:
        if not q.drained():
            raise RuntimeError("not idle")
        now, free = q.sample(run, "plateau")
        samples.append(free)
        if now - start >= 60:
            break
        time.sleep(1)
    q.record(
        run,
        phase="plateau",
        min_kib=min(samples),
        max_kib=max(samples),
        n=len(samples),
        seconds=now - start,
    )
    if min(samples) < 5 * 1024**2 or max(samples) > 7 * 1024**2:
        raise RuntimeError("Memory plateau outside 5 to 7 GiB")
    q.record(run, phase="neighbors-after", **q.neighbors())
