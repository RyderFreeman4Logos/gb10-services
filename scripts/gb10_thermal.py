#!/usr/bin/python3
"""Reversibly pace the rootless TensorFold producer during sustained SoC heat."""

import fcntl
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
            "{{.Id}} {{.State.Pid}}",
            NAME,
        ],
        text=True,
        timeout=3,
    )
    actual, pid = record.split()
    proc = Path("/proc") / str(int(pid))
    group = proc.joinpath("cgroup").read_text().strip()
    expected = "0::/" + str(cpu.parent.relative_to("/sys/fs/cgroup"))
    if (
        actual != cid
        or group != expected
        or proc.joinpath("comm").read_text().strip() != "tensorfold-nati"
    ):
        raise ValueError("text process identity changed")
    return cid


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
    def __init__(self):
        self.hot = self.cool = self.until = 0

    def sample(self, now, values):
        if self.until:
            self.cool = self.cool + 1 if values and max(values) <= 82000 else 0
            if values is None or self.cool >= 3 or now >= self.until:
                restore()
                self.until = self.cool = 0
            return
        self.hot = self.hot + 1 if values and min(values) >= 92000 else 0
        if self.hot >= 4:
            self.hot = 0
            print(f"sustained heat TSOC/TGPU (mC): {values}", flush=True)
            if pace(target()):
                self.until = now + 20
                print("temporary TensorFold CPU pacing active", flush=True)


def heartbeat():
    addr = os.environ.get("NOTIFY_SOCKET")
    if addr:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.sendto(
                b"WATCHDOG=1", "\0" + addr[1:] if addr.startswith("@") else addr
            )


def run():
    restore()
    guard = Guard()
    while True:
        heartbeat()
        try:
            guard.sample(time.monotonic(), temperatures())
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"thermal monitor unavailable: {type(exc).__name__}", flush=True)
            restore()
            guard = Guard()
            time.sleep(4)
        time.sleep(1)


if __name__ == "__main__":
    if sys.argv[1:] == ["--restore"]:
        restore()
    elif sys.argv[1:] == ["--check"]:
        print(temperatures(), control(target()).read_text().strip())
    elif not sys.argv[1:]:
        try:
            run()
        finally:
            restore()
    else:
        raise SystemExit("expected --check, --restore, or no arguments")
