#!/usr/bin/env python3
"""Verify the pinned AEON4 snapshot offline. No model imports or service calls."""

import argparse
import hashlib
import json
import math
import os
import stat
import sys
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

MODEL = "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4"
REVISION = "143463c67b3bdce6f350287525394b31481279a2"
LOCK = Path(__file__).with_name("artifacts.lock.json")
# The Hub revision supplies LFS SHA-256 values and Git blob IDs. For Git blobs
# the lock also records SHA-256 computed after checking the blob ID.
MANIFEST = "6e73b1dfe88e817350ec7208ec413506c75ff7ace713397f2f01ae9135399283"
INDEX = "model.safetensors.index.json"
WIDTHS = {"BF16": 2, "F32": 4, "F8_E4M3": 1, "U8": 1, "I64": 8}
CHUNK = 4 << 20


class Mismatch(ValueError):
    """Use only fixed labels and pinned public filenames in diagnostics."""


def require(ok, reason):
    if not ok:
        raise Mismatch(reason)


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)


def read_lock():
    data = LOCK.read_bytes()
    require(hashlib.sha256(data).hexdigest() == MANIFEST, "manifest SHA-256")
    doc = decode(data)
    require(
        doc["model"] == MODEL
        and doc["revision"] == REVISION
        and doc["indexed_tensors"] == 124586
        and len(doc["files"]) == 34,
        "manifest identity",
    )
    return doc


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def inventory(directories, files):
    # Check the complete mount, including assets. Extra Python modules, links,
    # FIFOs and partial downloads must never enter the model loader.
    paths = {name: os.path.split(name) for name in files}
    for folder, fd in directories.items():
        expected = {leaf for parent, leaf in paths.values() if parent == folder}
        if not folder:
            expected.add("assets")
        require(set(os.listdir(fd)) == expected, "snapshot contents")
    result = {}
    for name, (parent, leaf) in paths.items():
        info = os.stat(leaf, dir_fd=directories[parent], follow_symlinks=False)
        require(
            stat.S_ISREG(info.st_mode) and info.st_size == files[name]["size"],
            f"file type or size: {name}",
        )
        result[name] = fingerprint(info)
    return result


def read_verified(fd, name, spec, original):
    """Hash one regular file and retain only its metadata for parsing."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(os.path.basename(name), flags, dir_fd=fd), "rb") as f:
        require(fingerprint(os.fstat(f.fileno())) == original, "file changed")
        size = spec["size"]
        sha = hashlib.sha256()
        shard = name.endswith(".safetensors")
        if shard:
            prefix = f.read(8)
            length = int.from_bytes(prefix, "little")
            require(0 < length <= min(64 << 20, size - 8), f"header size: {name}")
            sha.update(prefix)
            data = f.read(length)
            require(len(data) == length and data.startswith(b"{"), "invalid header")
        else:
            data = f.read(size)
            if "git_blob_sha1" in spec:
                git = hashlib.sha1(f"blob {size}\0".encode() + data).hexdigest()
                require(git == spec["git_blob_sha1"], f"Git blob ID: {name}")
        sha.update(data)
        offset = f.tell()
        # Align the first partial chunk after the variable-size header so
        # DONTNEED can drop whole pages on a unified-memory GB10.
        released = 0
        while offset < size:
            block = f.read(min(CHUNK - offset % CHUNK, size - offset))
            require(block, f"short read: {name}")
            sha.update(block)
            offset += len(block)
            os.posix_fadvise(
                f.fileno(), released, offset - released, os.POSIX_FADV_DONTNEED
            )
            released = offset
        require(
            offset == size and sha.hexdigest() == spec["sha256"], f"SHA-256: {name}"
        )
        require(fingerprint(os.fstat(f.fileno())) == original, "file changed")
    return data


def check_config(config, quant, tokenizer):
    q = config["quantization_config"]
    text = config["text_config"]
    layers = q["quantized_layers"]
    require(
        config["architectures"] == ["Qwen4MoeForConditionalGeneration"]
        and config["model_type"] == "qwen4_moe"
        and text["max_position_embeddings"] == 1048576
        and text["dtype"] == "bfloat16"
        and text["split_ngram_parts"] == 128
        and tokenizer["tokenizer_class"] == "Qwen4Tokenizer",
        "Qwen4 configuration",
    )
    require(
        q["quant_method"] == "modelopt"
        and q["quant_algo"] == quant["quant_algo"] == "MIXED_PRECISION"
        and layers == quant["quantized_layers"]
        and q["ignore"] == quant["exclude_modules"]
        and quant["kv_cache_quant_algo"] is None
        and Counter(item["quant_algo"] for item in layers.values())
        == {"NVFP4": 40, "FP8_PER_CHANNEL_PER_TOKEN": 320},
        "ModelOpt configuration",
    )
    return {
        key + ".weight"
        for key, item in layers.items()
        if item["quant_algo"] == "FP8_PER_CHANNEL_PER_TOKEN"
    }


def check_shard(name, data, size, weights, fp8):
    header = decode(data)
    metadata = header.pop("__metadata__", {})
    require(
        isinstance(metadata, dict)
        and all(isinstance(v, str) for v in metadata.values())
        and header,
        "safetensors metadata",
    )
    offsets = []
    for key, entry in header.items():
        require(weights.pop(key, None) == name, f"tensor index: {name}")
        dtype, shape = entry["dtype"], entry["shape"]
        start, end = entry["data_offsets"]
        require(
            dtype in WIDTHS
            and isinstance(shape, list)
            and all(type(n) is int and n >= 0 for n in shape)
            and type(start) is type(end) is int
            and end - start == WIDTHS[dtype] * math.prod(shape),
            f"tensor format: {name}",
        )
        if name.startswith("model-ngram-"):
            # 160,003,584 padded rows divided among 128 logical PLE shards.
            require(dtype == "BF16" and shape == [1250028, 128], "PLE layout")
        elif key in fp8:
            require(dtype == "F8_E4M3", "FP8 projection")
            fp8.remove(key)
        elif ".mlp.experts." in key and key.endswith(".weight"):
            require(dtype == "U8", "packed NVFP4 expert")
        offsets.append((start, end))
    cursor = 0
    for start, end in sorted(offsets):
        require(start == cursor, f"tensor gap or overlap: {name}")
        cursor = end
    require(cursor + 8 + len(data) == size, f"tensor coverage: {name}")
    return cursor


def verify_model(root, lock):
    files = lock["files"]
    shards = {name for name in files if name.endswith(".safetensors")}
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        base = os.open(root, flags)
        stack.callback(os.close, base)
        assets = os.open("assets", flags, dir_fd=base)
        stack.callback(os.close, assets)
        directories = {"": base, "assets": assets}
        initial = inventory(directories, files)

        def read(name):
            fd = directories[os.path.dirname(name)]
            return read_verified(fd, name, files[name], initial[name])

        docs = {}
        for name in sorted(files.keys() - shards):
            data = read(name)
            if name in {
                INDEX,
                "config.json",
                "hf_quant_config.json",
                "tokenizer_config.json",
            }:
                docs[name] = decode(data)
            del data
        fp8 = check_config(
            docs["config.json"],
            docs["hf_quant_config.json"]["quantization"],
            docs["tokenizer_config.json"],
        )
        index = docs[INDEX]
        weights = index["weight_map"]
        count = len(weights)
        # This revision's total_size includes the length fields and JSON headers.
        shard_bytes = sum(files[name]["size"] for name in shards)
        require(
            count == lock["indexed_tensors"]
            and set(weights.values()) == shards
            and index["metadata"]["total_size"] == shard_bytes,
            "index totals",
        )
        payload = 0
        for name in sorted(shards):
            payload += check_shard(name, read(name), files[name]["size"], weights, fp8)
        require(not weights and not fp8, "unmatched tensors")
        require(inventory(directories, files) == initial, "snapshot changed")
        for folder, fd in directories.items():
            current = os.stat(root / folder, follow_symlinks=False)
            require(os.path.samestat(current, os.fstat(fd)), "directory changed")

    return {
        "ok": True,
        "model": MODEL,
        "revision": REVISION,
        "manifest_sha256": MANIFEST,
        "index_sha256": files[INDEX]["sha256"],
        "files": len(files),
        "bytes": sum(item["size"] for item in files.values()),
        "shards": len(shards),
        "indexed_tensors": count,
        "shard_bytes": shard_bytes,
        "payload_bytes": payload,
        "header_bytes": shard_bytes - payload,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_dir", type=Path)
    args = parser.parse_args()
    try:
        summary = verify_model(args.model_dir, read_lock())
    except Mismatch as exc:
        summary = {"ok": False, "error": str(exc)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        summary = {"ok": False, "error": "invalid or unreadable snapshot"}
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
