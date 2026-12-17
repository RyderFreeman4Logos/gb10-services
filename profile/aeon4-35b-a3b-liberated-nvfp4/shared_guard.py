"""Verify the loaded 4 GiB Guardian policy and binding. Never log config data."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path


def validate(table, floor=4):
    expected = {
        "enabled": True,
        "target_label": "aeon-text",
        "kill_action": "cgroup-kill",
        "registration_file": "text-cgroup.v1",
        "cgroup_root": "/sys/fs/cgroup",
        "reserve_mib": 64,
        "poll_interval_secs": 3,
        "retry_interval_secs": 5,
        "mem_threshold_gib": floor,
    }
    if any(
        type(table.get(k)) is not type(v) or table[k] != v for k, v in expected.items()
    ):
        raise RuntimeError("Unexpected Guardian policy")


def guard_pid():
    return int(
        subprocess.check_output(
            [
                "systemctl",
                "--user",
                "show",
                "-p",
                "MainPID",
                "--value",
                "llm-guard-proxy.service",
            ],
            timeout=8,
        )
    )


def check(floor=4):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    source = Path.home() / ".config/llm-guard-proxy/config.toml"
    loaded = runtime / "credentials/llm-guard-proxy.service/llm-guard-config"
    pid = guard_pid()
    proc = Path("/proc", str(pid))
    if pid <= 1 or os.fsencode(loaded) not in (proc / "cmdline").read_bytes().split(
        b"\0"
    ):
        raise RuntimeError("Unexpected Guard credentials path")
    data = loaded.read_bytes()
    if not data or data != source.read_bytes():
        raise RuntimeError("Guard credential mismatch")
    validate(tomllib.loads(data.decode())["guardian"], floor)
    registration = runtime / "gb10-memory-guardian/text-cgroup.v1"
    groups = [
        line.split("=", 1)[1]
        for line in registration.read_text().splitlines()
        if line.startswith("control_group=")
    ]
    cid = (
        (
            Path.home()
            / ".local/state/gb10-vllm-cids/vllm-aeon-ultimate-uncensored-nvfp4.cid"
        )
        .read_text()
        .strip()
    )
    group = f"/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/app.slice/docker-{cid}.scope"
    if len(cid) != 64 or groups != [group]:
        raise RuntimeError("Guardian not bound to current text scope")
    path = Path("/sys/fs/cgroup" + group)
    if "populated 1" not in (path / "cgroup.events").read_text().splitlines():
        raise RuntimeError("Empty text cgroup")
    for fd in (proc / "fd").iterdir():
        try:
            if os.readlink(fd) == str(path / "cgroup.kill") and guard_pid() == pid:
                return pid
        except FileNotFoundError:
            continue
    raise RuntimeError("No live Guardian binding")


if __name__ == "__main__":
    if sys.argv[1:] != ["check"]:
        raise SystemExit(2)
    print("Verified 4 GiB Guardian and live text scope", check())
