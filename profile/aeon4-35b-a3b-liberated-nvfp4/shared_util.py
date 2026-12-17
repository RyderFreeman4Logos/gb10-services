"""Bound a repeat of the Shared trial using measured unified-memory headroom."""

import json
import math
import sys
from pathlib import Path


def tune(directory, current):
    sample = json.loads((directory / "plateau.json").read_bytes())
    gib = 1024**2  # measurements in KiB
    low, mid, high = (sample[k] / gib for k in ("min_kib", "median_kib", "max_kib"))
    if not (
        0.5 <= current <= 0.535
        and sample["tested_context"] == 524288
        and sample["accepted"] is False
        and sample["n"] >= 60
        and sample["seconds"] >= 60
        and 5 <= low <= mid <= high
        and high > 7
        and high - low <= 1.5
    ):
        raise ValueError("Not a stable excess-memory trial")
    # Respect the low across startup, long prefill, decode and plateau.
    rows = [
        line.split() for line in (directory / "memory.tsv").read_text().splitlines()
    ]
    if not {"startup", "context-524288", "plateau"} <= {row[1] for row in rows}:
        raise ValueError("Incomplete memory evidence")
    minimum = min(int(row[2]) for row in rows) / gib
    # Round down with 128 GiB as the upper bound on the driver's UMA size.
    change = min(mid - 6.5, low - 6, minimum - 5.75, 3)
    result = min(0.535, math.floor((current + change / 128) * 1000) / 1000)
    if result <= current:
        raise ValueError("No headroom for a larger allocation")
    return result


if __name__ == "__main__":
    print(tune(Path(sys.argv[1]), float(sys.argv[2])))
