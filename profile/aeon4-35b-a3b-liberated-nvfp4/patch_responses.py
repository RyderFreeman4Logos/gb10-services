#!/usr/bin/env python3
"""Backport thinking_token_budget to the pinned AEON Responses protocol.

Run with python3 -I patch_responses.py SRC DEST. Copy SRC from the unstarted
linux/arm64 image. Mount DEST read-only over MODULE. This tool reads source
as bytes and never imports or executes it.
"""

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

IMAGE = "ghcr.io/aeon-7/aeon-vllm-ultimate@sha256:f743480083e38451fa7e8c4601436142e65bc402bd5e5cd8f6481f8163b415b1"
MODULE = "/opt/venv/lib/python3.12/site-packages/vllm/entrypoints/openai/responses/protocol.py"
SOURCE_SHA256 = "094ca93053143933b765fb0e21d38d452eeaee5b7e288802685c673221de54b7"
PATCHED_SHA256 = "9c4566063013d615f93dd6731a543dd41f53919487634a755ffe0c7acc25d680"

# Preserve the existing validators and sampler. These are the same three
# bindings used by vLLM's ChatCompletionRequest in the pinned image.
INSERT_AFTER = (
    (b"    StructuredOutputsParams,\n", b"    ThinkingTokenBudget,\n"),
    (
        b"    ignore_eos: bool = False\n",
        b"    thinking_token_budget: ThinkingTokenBudget = None\n",
    ),
    (
        b"            logit_bias=self.logit_bias,\n",
        b"            thinking_token_budget=self.thinking_token_budget,\n",
    ),
)


def checked_bytes(path, expected):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected a regular file")
        data = stream.read(65537)
    if len(data) > 65536 or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("file SHA-256 mismatch")
    return data


def patch_responses(source, destination):
    data = checked_bytes(source, SOURCE_SHA256)
    for anchor, addition in INSERT_AFTER:
        if data.count(anchor) != 1:
            raise ValueError("missing or ambiguous insertion point")
        data = data.replace(anchor, anchor + addition)
    if hashlib.sha256(data).hexdigest() != PATCHED_SHA256:
        raise ValueError("patched SHA-256 mismatch")

    # Publish a fully written file without replacing unrelated paths. A repeat
    # run is valid only when the existing artifact has the exact patched hash.
    with tempfile.NamedTemporaryFile(dir=destination.parent) as stage:
        stage.write(data)
        stage.flush()
        os.fsync(stage.fileno())
        try:
            os.link(stage.name, destination)
        except FileExistsError:
            pass
        checked_bytes(destination, PATCHED_SHA256)
    return {
        "ok": True,
        "image": IMAGE,
        "module": MODULE,
        "source_sha256": SOURCE_SHA256,
        "patched_sha256": PATCHED_SHA256,
        "bytes": len(data),
        "insertions": len(INSERT_AFTER),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, metavar="SRC")
    parser.add_argument("destination", type=Path, metavar="DEST")
    args = parser.parse_args()
    try:
        result = patch_responses(args.source, args.destination)
    except (OSError, ValueError):
        result = {"ok": False, "error": "Responses protocol verification failed"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
