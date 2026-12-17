"""Checks for the scoped Shared policy and inherited fallback."""

import importlib.util
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profile/aeon4-35b-a3b-liberated-nvfp4"
spec = importlib.util.spec_from_file_location(
    "shared_guard", PROFILE / "shared_guard.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class SharedPolicy(unittest.TestCase):
    def test_only_threshold_changes(self):
        base = ROOT / "profile/qwen4-35b-a3b-unbound-nvfp4/llm-guard-proxy/config.toml"
        policy = tomllib.loads(base.read_text())["guardian"]
        guard.validate(policy, 5)
        with self.assertRaises(RuntimeError):
            guard.validate(policy)
        candidate = dict(policy, mem_threshold_gib=4)
        guard.validate(candidate)
        for key, value in (
            ("enabled", 1),
            ("target_label", "other"),
            ("reserve_mib", 0),
            ("mem_threshold_gib", 3),
            ("poll_interval_secs", 30),
            ("kill_action", "other"),
            ("registration_file", "other"),
        ):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                guard.validate({**candidate, key: value})

    def test_forward_and_restore_headroom(self):
        code = (PROFILE / "cutover.sh").read_text()
        self.assertIn("if ((full)); then restore_gib=74; fi", code)
        self.assertIn('released "$restore_gib" && life start', code)
        self.assertIn("if ((reserve4)); then released 75", code)
        self.assertIn("only the $overlay pair", code)
