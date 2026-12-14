"""Bind or verify the no-swap limit on just the reviewed rootless Qwen4 scope."""

import argparse
import json
import os
import re
import stat
import subprocess
import time
from pathlib import Path

UID = os.getuid()
NAME = "vllm-aeon-ultimate-uncensored-nvfp4"
CID = Path.home() / ".local/state/gb10-vllm-cids" / (NAME + ".cid")
IMAGE = "vllm/vllm-openai@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286"
ARGS = [
    "serve",
    "/models/qwen4",
    "--served-model-name",
    "nokeepai/Qwen4-35B-A3B-Unbound",
]
LABEL = "qwen4-nvfp4"
AEON_IMAGE = "ghcr.io/aeon-7/aeon-vllm-ultimate@sha256:f743480083e38451fa7e8c4601436142e65bc402bd5e5cd8f6481f8163b415b1"
AEON_ARGS = [
    "serve",
    "/models/aeon4",
    "--served-model-name",
    "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4",
]
LIMIT = 71 * 2**30
PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
SYSTEMCTL = ("/usr/bin/systemctl", "--user")
FORMAT = (
    "[{{json .Id}},{{json .Name}},{{.State.Running}},{{.State.Pid}},{{json .State.StartedAt}},"
    '{{json .Config.Image}},{{json .Path}},{{json (index .Config.Labels "ai.nokeep.gb10.profile")}},'
    "{{json (slice .Args 0 4)}},{{.HostConfig.Memory}},{{.HostConfig.MemorySwap}}]"
)


def run(*args):
    return subprocess.check_output(args, text=True, timeout=10).strip()


def identity():
    with os.fdopen(os.open(CID, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        meta = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_uid != UID
            or meta.st_nlink != 1
            or meta.st_mode & 0o077
            or meta.st_size not in (64, 65)
        ):
            raise ValueError("unsafe private text CID file")
        raw = f.read(66)
    if not re.fullmatch(r"[0-9a-f]{64}\n?", raw):
        raise ValueError("invalid text CID")
    cid = raw.rstrip()
    record = json.loads(
        run(
            "/usr/bin/docker",
            "-H",
            f"unix:///run/user/{UID}/docker.sock",
            "inspect",
            "--type",
            "container",
            "--format",
            FORMAT,
            NAME,
        )
    )
    actual, name, running, pid, started, *profile = record
    if (
        actual != cid
        or name != "/" + NAME
        or running is not True
        or type(pid) is not int
        or pid <= 1
        or not started
        or profile != [IMAGE, "vllm", LABEL, ARGS, LIMIT, LIMIT]
    ):
        raise ValueError("Qwen4 Docker identity or memory limit changed")
    unit = f"docker-{cid}.scope"
    group = f"/user.slice/user-{UID}.slice/user@{UID}.service/app.slice/{unit}"
    folder = CGROUP / group[1:]
    if (
        (PROC / str(pid) / "cgroup").read_text().strip() != "0::" + group
        or run(*SYSTEMCTL, "show", "-p", "ControlGroup", "--value", unit) != group
        or run(*SYSTEMCTL, "show", "-p", "MemoryMax", "--value", unit) != str(LIMIT)
        or (folder / "memory.max").read_text().strip() != str(LIMIT)
    ):
        raise ValueError("Qwen4 process scope or cgroup memory limit changed")
    return unit, folder, pid, started, meta.st_ino, folder.stat().st_ino


def await_container(timeout=20):
    """Docker creates its CID file before publishing the ID and live scope."""
    limit = time.monotonic() + timeout
    while True:
        try:
            identity()
            return
        except (OSError, ValueError, subprocess.SubprocessError):
            if time.monotonic() >= limit:
                raise
            time.sleep(0.2)


def verify(bind):
    generation = identity()
    unit, folder = generation[:2]
    if bind:
        run(*SYSTEMCTL, "set-property", "--runtime", unit, "MemorySwapMax=0")
    if (
        run(*SYSTEMCTL, "show", "-p", "MemorySwapMax", "--value", unit) != "0"
        or (folder / "memory.swap.max").read_text().strip() != "0"
        or (folder / "memory.swap.current").read_text().strip() != "0"
    ):
        raise ValueError("Qwen4 swap limit or current swap usage is nonzero")
    current = int((folder / "memory.current").read_text())
    if not 0 <= current <= LIMIT:
        raise ValueError("Qwen4 memory usage outside scope limit")
    if identity() != generation:
        raise ValueError("Qwen4 generation changed during verification")
    print(
        f"Qwen4 scope verified memory.max={LIMIT} memory.current={current} "
        "memory.swap.max=0 memory.swap.current=0"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--aeon4", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--bind", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--await-container", action="store_true")
    args = parser.parse_args()
    if args.aeon4:
        LABEL, ARGS, IMAGE = "aeon4-nvfp4", AEON_ARGS, AEON_IMAGE
    if args.await_container:
        await_container()
    else:
        verify(args.bind)
