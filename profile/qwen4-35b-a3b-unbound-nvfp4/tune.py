"""Choose the next allocation using this machine's warmed, drained plateau."""

import json
import sys
from pathlib import Path


def next_size(sample, kv, *, seeded=False):
    gib = 2**30
    low = sample["min_kib"] * 1024
    high = sample["max_kib"] * 1024
    median = sample["median_kib"] * 1024
    if not (
        sample["n"] >= 60
        and sample["seconds"] >= 60
        and 5 * gib <= low <= median <= high
        and high - low <= 1.5 * gib
    ):
        raise ValueError("Unsafe or unstable plateau")
    # Leave room for the first full-length prefill. Subsequent measurements
    # include that overhead. Cap step size even if UMA accounting changes.
    target = 6.25 if sample["long"] else 8
    diff = min(median - target * gib, low - 5.75 * gib, 16 * gib)
    step = gib // 8
    ceiling = (44 if sample["long"] else 40) * gib
    partial = sample.get("tested_context") == 262144 and not sample["long"]
    if partial:
        # The 0.35 upgrade verifies only 262k. Stay below the observed cold
        # compile limit and leave extra prefill headroom within the 5–7 GiB band.
        ceiling = (319 * gib // 8) if seeded else 38 * gib
        diff = min(median - 6.625 * gib, low - 6 * gib, 4 * gib)
    result = min(ceiling, int((kv + diff) // step) * step)
    if result < 10 * gib or (partial and result == kv) or (sample["long"] and result <= kv):
        raise ValueError("No safe, distinct next allocation")
    return result


if __name__ == "__main__":
    if sys.argv[3:] not in ([], ["--seeded"]):
        raise ValueError("Unexpected tuning options")
    print(next_size(json.loads(Path(sys.argv[1]).read_text()), int(sys.argv[2]),
                    seeded=sys.argv[3:] == ["--seeded"]))
