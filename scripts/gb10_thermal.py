#!/usr/bin/python3
"""Reversibly pace the rootless TensorFold, Qwen4 or AEON4 text server during SoC heat."""

import fcntl
import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

NAME = "vllm-aeon-ultimate-uncensored-nvfp4"
CIDFILE = Path.home() / ".local/state/gb10-vllm-cids" / (NAME + ".cid")
PROC = Path("/proc")
# Docker retains the launch arguments even when vLLM rewrites its process title.
# Request only the identity fields and the four arguments that select the model.
INSPECT = (
    "[{{json .Id}},{{json .Name}},{{.State.Pid}},{{json .Path}},"
    '{{json (index .Config.Labels "ai.nokeep.gb10.profile")}},'
    "{{if and .Args (ge (len .Args) 4)}}{{json (slice .Args 0 4)}}{{else}}null{{end}}]"
)
QWEN4_ARGS = [
    "serve",
    "/models/qwen4",
    "--served-model-name",
    "nokeepai/Qwen4-35B-A3B-Unbound",
]
AEON4_ARGS = [
    "serve",
    "/models/aeon4",
    "--served-model-name",
    "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4",
]
UID = os.getuid()
RUNTIME = Path(f"/run/user/{UID}")
SCOPE = Path(f"/sys/fs/cgroup/user.slice/user-{UID}.slice/user@{UID}.service/app.slice")
LEASE = RUNTIME / "gb10-thermal.cid"
NORMAL = "max 100000"
LIMIT = "20000 100000"  # 20 ms per 100 ms for the entire text container.


def control(cid):
    if not re.fullmatch("[0-9a-f]{64}", cid):
        raise ValueError("invalid container id")
    return SCOPE / f"docker-{cid}.scope/cpu.max"


def target():
    cid = CIDFILE.read_text().strip()
    cpu = control(cid)
    # Both the live container name and its main process must match this scope.
    record = subprocess.check_output(
        [
            "/usr/bin/docker",
            "-H",
            f"unix://{RUNTIME}/docker.sock",
            "inspect",
            "--type",
            "container",
            "--format",
            INSPECT,
            NAME,
        ],
        text=True,
        timeout=3,
    )
    actual, name, pid, entrypoint, profile, args = json.loads(record)
    if actual != cid or name != "/" + NAME or type(pid) is not int or pid <= 0:
        raise ValueError("text container identity changed")
    proc = PROC / str(pid)
    group = proc.joinpath("cgroup").read_text().strip()
    expected = "0::/" + str(cpu.parent.relative_to("/sys/fs/cgroup"))
    if group != expected:
        raise ValueError("text container scope changed")
    if profile == "qwen4-nvfp4" and entrypoint == "vllm" and args == QWEN4_ARGS:
        return cid
    if profile == "aeon4-nvfp4" and entrypoint == "vllm" and args == AEON4_ARGS:
        return cid
    if not profile and proc.joinpath("comm").read_text().strip() == "tensorfold-nati":
        return cid
    raise ValueError("text process identity changed")


def temperatures():
    values = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            name = (zone / "device/path").read_text().strip().split(".")[-1]
        except FileNotFoundError:
            continue
        if name in {"TSOC", "TGPU"}:
            value = int((zone / "temp").read_text())
            if not 0 < value < 130000 or name in values:
                raise ValueError("invalid thermal reading")
            values[name] = value
    if len(values) != 2:
        raise ValueError("expected TSOC and TGPU")
    return values["TSOC"], values["TGPU"]


@contextmanager
def lease_lock():
    with LEASE.with_suffix(".lock").open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX)
        yield


@lease_lock()
def restore():
    if not LEASE.exists():
        return
    try:
        cpu = control(LEASE.read_text().strip())
        if cpu.read_text().strip() == LIMIT:
            cpu.write_text(NORMAL + "\n")
            print("restored text CPU quota", flush=True)
    except FileNotFoundError:
        pass  # A replacement container gets a new immutable scope id.
    LEASE.unlink(missing_ok=True)


@lease_lock()
def pace(cid):
    if LEASE.exists():
        return False
    cpu = control(cid)
    if cpu.read_text().strip() != NORMAL:
        return False
    temp = LEASE.with_suffix(".tmp")
    temp.write_text(cid)
    temp.replace(LEASE)
    if cpu.read_text().strip() != NORMAL:
        LEASE.unlink()
        return False
    cpu.write_text(LIMIT + "\n")
    return True


class Guard:
    def __init__(self, *, early=False):
        self.early = early
        self.hot_since = None
        self.cool = self.until = 0

    def sample(self, now, values):
        if self.until:
            cool_target = 79000 if self.early else 82000
            self.cool = self.cool + 1 if values and max(values) <= cool_target else 0
            if (
                values is None
                or self.cool >= (6 if self.early else 3)
                or now >= self.until
            ):
                restore()
                self.until = self.cool = 0
            return
        # On long Shared prefills a one-second rise can exceed the
        # qualification cutoff before the normal two-second debounce.
        if values is None or min(values) < (83000 if self.early else 88000):
            self.hot_since = None
        elif not self.early and self.hot_since is None:
            self.hot_since = now
        elif self.early or now - self.hot_since >= 2:
            self.hot_since = None
            print(f"sustained heat TSOC/TGPU (mC): {values}", flush=True)
            if pace(target()):
                self.until = now + 20
                print("temporary text container CPU pacing active", flush=True)


def heartbeat():
    addr = os.environ.get("NOTIFY_SOCKET")
    if addr:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.sendto(
                b"WATCHDOG=1", "\0" + addr[1:] if addr.startswith("@") else addr
            )


def run(*, early=False):
    restore()
    guard = Guard(early=early)
    while True:
        heartbeat()
        try:
            guard.sample(time.monotonic(), temperatures())
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"thermal monitor unavailable: {type(exc).__name__}", flush=True)
            restore()
            guard = Guard(early=early)
            time.sleep(4)
        time.sleep(0.5 if early else 1)


if __name__ == "__main__":
    if sys.argv[1:] == ["--restore"]:
        restore()
    elif sys.argv[1:] == ["--check"]:
        print(temperatures(), control(target()).read_text().strip())
    elif sys.argv[1:] in ([], ["--shared"]):
        try:
            run(early=sys.argv[1:] == ["--shared"])
        finally:
            restore()
    else:
        raise SystemExit("expected --check, --restore, --shared, or no arguments")
