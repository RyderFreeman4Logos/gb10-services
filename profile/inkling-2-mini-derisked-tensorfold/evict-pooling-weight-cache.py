#!/usr/bin/python3
"""Release clean pooling weight pages before the native CUDA allocation."""

import os
from pathlib import Path

home = Path.home()
embedding = home / ".cache/huggingface/hub/models--Qwen--Qwen3-Embedding-8B"
snapshot = embedding / "snapshots/1d8ad4ca9b3dd8059ad90a75d4983776a23d44af"
reranker = home / "models/querit-4b-vllm"

for directory, root, count in ((snapshot, embedding / "blobs", 4), (reranker, reranker, 2)):
    for index in range(1, count + 1):
        path = directory / f"model-{index:05d}-of-{count:05d}.safetensors"
        weight = path.resolve(strict=True)
        if not weight.is_relative_to(root.resolve()) or not weight.is_file():
            raise ValueError(f"Unexpected pooling weight location: {path}")
        with weight.open("rb") as file:
            os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
