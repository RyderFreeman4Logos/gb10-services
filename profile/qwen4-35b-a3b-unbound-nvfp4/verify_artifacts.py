#!/usr/bin/env python3
"""Offline preflight for the GB10 Qwen4 NVFP4 profile. Never import model code."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

MODEL = "nokeepai/Qwen4-35B-A3B-Unbound-NVFP4"
REVISION = "2925ce097da1f7840a408eb57cc64f5460ef07f2"
# SHA256 of sorted JSON mapping fetch-nvfp4.py's selected names to [size, LFS SHA256 or Git blob ID].
MANIFEST = "128616c0a26b1412d318483de1222f6c05585c737e5f7c16000a15712c3e7d07"
IMAGE = "vllm/vllm-openai@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286"
ARM64 = "sha256:d835af2c76ac370346ada7d8e8e61152fbf0a401b03f7732be3039fb49951d67"
BUILD = "f247de72ba79b767ef778ec3b8ae042f77f56c13"
INDEX = "model.safetensors.index.json"


def require(ok, what):
    if not ok:
        raise ValueError(f"artifact mismatch: {what}")


def inspect_image():
    # The rootless Docker 29 containerd store reports the platform manifest
    # as Id when a platform is requested, and the parent index in RepoDigests.
    (image,) = json.loads(
        subprocess.check_output(
            [
                "/usr/bin/docker",
                "--host",
                f"unix:///run/user/{os.getuid()}/docker.sock",
                "image",
                "inspect",
                "--platform",
                "linux/arm64",
                IMAGE,
            ],
            timeout=45,
        )
    )
    require(IMAGE in image["RepoDigests"], "vLLM image index")
    require(image["Id"] == image["Descriptor"]["digest"] == ARM64, "ARM64 manifest")
    require((image["Os"], image["Architecture"]) == ("linux", "arm64"), "platform")
    require(image["Config"]["Labels"]["ai.vllm.build.commit"] == BUILD, "vLLM build")
    return {
        "image": IMAGE,
        "image_id": image["Id"],
        "arch": image["Architecture"],
        "build": BUILD,
    }


def manifest(state):
    meta = json.loads((state / "NVFP4.json").read_bytes())
    fetch = json.loads((state / "verified-nvfp4.json").read_bytes())
    require(meta["id"] == meta["modelId"] == fetch["model"] == MODEL, "source")
    require(meta["sha"] == fetch["revision"] == REVISION, "revision")
    root = Path.home() / "models/hf" / (MODEL.split("/")[1] + "-" + REVISION[:12])
    require(fetch["path"] == str(root), "download directory")
    files = {}
    for entry in meta["siblings"]:
        name = entry["rfilename"]
        if "/" not in name and not name.startswith(("sillytavern", ".git")):
            require(name not in files, "duplicate manifest entry")
            files[name] = [
                entry["size"],
                entry.get("lfs", {}).get("sha256") or entry["blobId"],
            ]
    require(
        hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        == MANIFEST,
        "pinned file list, sizes or digests",
    )
    require(sorted(fetch["files"]) == sorted(files), "fetch file list")
    require(fetch["bytes"] == sum(size for size, _ in files.values()), "fetch length")
    return root, files


def verify_file(path, size, expected):
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_size == size,
        path.name,
    )
    sha = hashlib.sha256()
    # Only small, non-LFS files use Git blob IDs.
    git = hashlib.sha1(f"blob {size}\0".encode()) if len(expected) == 40 else None
    with path.open("rb", buffering=0) as stream:
        buf = memoryview(bytearray(min(size, 4 << 20)))
        offset = 0
        while n := stream.readinto(buf):
            sha.update(buf[:n])
            if git:
                git.update(buf[:n])
            if path.suffix == ".safetensors":
                os.posix_fadvise(stream.fileno(), offset, n, os.POSIX_FADV_DONTNEED)
            offset += n
    require(offset == size and (git or sha).hexdigest() == expected, path.name)
    return sha.hexdigest()


def verify_model(root, files):
    # A mounted model directory can supply executable tokenizer modules.
    require(
        {p.name for p in root.iterdir()} == files.keys(), "model directory contents"
    )
    digests = {}
    for name, (size, expected) in files.items():
        if not name.endswith(".safetensors"):
            digests[name] = verify_file(root / name, size, expected)
    config = json.loads((root / "config.json").read_bytes())
    require(
        config["architectures"] == ["Qwen4MoeForConditionalGeneration"]
        and config["text_config"]["max_position_embeddings"] >= 1048576
        and config["quantization_config"]["quant_algo"] == "MIXED_PRECISION",
        "config",
    )
    require(
        json.loads((root / "tokenizer_config.json").read_bytes())["tokenizer_class"]
        == "Qwen4Tokenizer",
        "tokenizer",
    )
    lock = Path(__file__).with_name("weights.sha256").read_bytes()
    require(lock == (root / "SHA256SUMS.txt").read_bytes(), "weight checksums")
    shards = {
        name: sha for sha, name in (line.split() for line in lock.decode().splitlines())
    }
    index = json.loads((root / INDEX).read_bytes())
    weights = index["weight_map"]
    require(
        len(shards) == 11
        and set(weights.values()) == shards.keys()
        and len(weights) == 124267,
        "tensor index",
    )
    data_bytes = 0
    for name, expected in sorted(shards.items()):
        size, source_sha = files[name]
        require(expected == source_sha, name)
        path = root / name
        digests[name] = verify_file(path, size, expected)
        with path.open("rb") as stream:
            length = int.from_bytes(stream.read(8), "little")
            require(0 < length < min(size - 8, 64 << 20), f"{name} header")
            header = json.loads(stream.read(length))
        data_bytes += size - length - 8
        header.pop("__metadata__", None)
        require(
            header.keys() == {k for k, v in weights.items() if v == name},
            f"{name} index",
        )
        del header
        print(f"Verified {name}", flush=True)
    require(data_bytes == index["metadata"]["total_size"], "tensor bytes")
    return digests


def verify(state):
    receipt = state / "artifacts-ok.json"
    receipt.unlink(missing_ok=True)
    root, files = manifest(state)
    image = inspect_image()
    hashes = verify_model(root, files)
    result = {
        "ok": True,
        "checked_at": datetime.now(UTC).isoformat(),
        "model": MODEL,
        "revision": REVISION,
        "path": str(root),
        "bytes": sum(s for s, _ in files.values()),
        "sha256": hashes,
        "manifest_sha256": MANIFEST,
        **image,
    }
    with tempfile.NamedTemporaryFile("w", dir=state, delete=False) as out:
        json.dump(result, out, indent=2, sort_keys=True)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, receipt)
    print(f"Verified {len(hashes)} files and {image['image_id']}. Wrote {receipt}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state", type=Path, default=Path.home() / ".local/state/gb10-qwen4-20261213"
    )
    try:
        verify(parser.parse_args().state.expanduser())
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"Qwen4 preflight failed: {error}")
