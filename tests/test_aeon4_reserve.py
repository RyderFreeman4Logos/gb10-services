"""Offline coverage for the explicit AEON4 4 GiB reserve trial."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROFILES = Path(__file__).resolve().parents[1] / "profile"
QWEN = PROFILES / "qwen4-35b-a3b-unbound-nvfp4"
AEON = PROFILES / "aeon4-35b-a3b-liberated-nvfp4"
GIB = 1024**2


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReserveTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.q = load(QWEN / "qualify.py")
        bridge = MagicMock(AEON4="aeon4")
        with patch.dict(sys.modules, qualify=self.q, inkling_bridge=bridge):
            sys.modules["long_context"] = load(QWEN / "long_context.py")
            self.trial = load(AEON / "trial.py")
        self.trial.HERE = self.path
        self.host = self.enterContext(patch.object(self.q, "host"))
        self.drained = self.enterContext(
            patch.object(self.q, "drained", return_value=True)
        )
        self.trial.time = MagicMock()
        self.trial.time.monotonic.return_value = 0

    def test_memory_floor_is_scoped_and_thermal_checks_remain_active(self):
        floor = 4 * GIB
        self.host.return_value = (floor + 1, 60000, 60000)
        with self.assertRaisesRegex(RuntimeError, "5 GiB"):
            self.q.sample(self.path, "default")
        with self.q.shared_4g_reserve():
            self.assertEqual(self.q.sample(self.path, "probe")[1], floor + 1)
        for free in (floor, floor - 1):
            self.host.return_value = (free, 60000, 60000)
            with (
                self.subTest(free=free),
                self.assertRaisesRegex(RuntimeError, "4 GiB"),
                self.q.shared_4g_reserve(),
            ):
                self.q.sample(self.path, "context-1048576")
        self.host.return_value = (floor + 1, 60000, 60000)
        with self.assertRaisesRegex(RuntimeError, "5 GiB"):
            self.q.sample(self.path, "after-error")
        with self.q.shared_4g_reserve():
            for soc, gpu in ((93000, 60000), (91000, 91000)):
                self.host.return_value = (floor + 1, soc, gpu)
                with self.assertRaisesRegex(RuntimeError, "Temperature"):
                    self.q.sample(self.path, "hot")

    def test_4g_target_uses_median_without_weakening_the_floor(self):
        for typical, transient, ok in (
            (5108344, 5205632, True),
            (5 * GIB, 21 * GIB // 4, True),
            (5 * GIB + 1, 5 * GIB, False),
            (5108344, 4325375, False),
            (5108344, 21 * GIB // 4 + 1, False),
        ):
            readings = [(i, transient if i == 30 else typical) for i in range(61)]
            with (
                self.subTest(typical=typical, transient=transient),
                patch.object(self.q, "sample", side_effect=readings),
            ):
                result = self.trial.plateau(reserve_4g=True)
                self.assertEqual(result["median_kib"], typical)
                self.assertIs(result["accepted"], ok)

    def test_plateau_requires_full_idle_minute_with_all_readings_in_range(self):
        low, high = 4325376, 5505024
        for value, accepted in (
            (low, True),
            (high, True),
            (low - 1, False),
            (high + 1, False),
        ):
            # Include a two-second delay before the first drained sample.
            readings = [(t + 2, value if t == 20 else low) for t in range(61)]
            with (
                self.subTest(value=value),
                patch.object(self.q, "sample", side_effect=readings),
            ):
                result = self.trial.plateau(reserve_4g=True)
                self.assertIs(result["accepted"], accepted)
                self.assertEqual(result["seconds"], 60)
                self.assertEqual(result["n"], 61)
        with patch.object(self.q, "sample", side_effect=[(0, low), (60, low)]):
            self.assertFalse(self.trial.plateau(reserve_4g=True)["accepted"])
        self.drained.side_effect = [True, False]
        with (
            patch.object(self.q, "sample", return_value=(0, low)),
            self.assertRaisesRegex(RuntimeError, "traffic"),
        ):
            self.trial.plateau(reserve_4g=True)

    def test_shared_4g_rejects_insufficient_pool_before_warmup(self):
        self.trial.Path = lambda filename: self.path / filename
        self.q.probe = MagicMock()
        for tokens, block in ((1359360 - 2304, 2304), (1359360, 1088)):
            pool = {"ok": True, "pool_tokens": tokens, "block_size": block}
            (self.path / "pool.json").write_text(json.dumps(pool))
            with (
                self.subTest(tokens=tokens, block=block),
                patch.object(sys, "argv", ["trial.py", "--shared-4g"]),
                self.assertRaisesRegex(RuntimeError, "590 shared KV blocks"),
            ):
                self.trial.main()
        self.q.probe.assert_not_called()
        self.trial.bridge.make_server.assert_not_called()

    def test_shared_4g_runs_full_probe_and_restores_default(self):
        self.trial.Path = lambda filename: self.path / filename
        pool = {"ok": True, "pool_tokens": 1359360, "block_size": 2304}
        (self.path / "pool.json").write_text(json.dumps(pool))
        self.host.return_value = (4 * GIB + GIB // 2, 60000, 60000)
        self.q.time = MagicMock()
        self.q.time.time.return_value = 1
        self.q.time.monotonic.side_effect = range(1000)
        self.q.neighbors = MagicMock(return_value={})
        self.q.probe = MagicMock(
            side_effect=lambda path, n: self.q.sample(path, f"probe-{n}")
        )
        self.trial.check = MagicMock()
        long = self.trial.long_context
        long.probe = MagicMock(
            side_effect=lambda n: long.q.sample(self.path, f"context-{n}")
        )
        with patch.object(sys, "argv", ["trial.py", "--shared-4g"]):
            self.trial.main()
        self.assertEqual(self.q.probe.call_count, 2)
        make_server = self.trial.bridge.make_server
        self.assertEqual(make_server.call_args.args[6], 1048576)
        self.assertEqual(make_server.call_args.kwargs, {"decode_reserve": 16384})
        self.trial.check.assert_called_once()
        self.assertEqual(self.trial.check.call_args.args[2], "1048576")
        long.probe.assert_called_once_with(1048576)
        result = json.loads((self.path / "plateau.json").read_text())
        self.assertTrue(result["accepted"] and result["long"])
        self.assertEqual(result["tested_context"], 1048576)
        with self.assertRaisesRegex(RuntimeError, "5 GiB"):
            self.q.sample(self.path, "after-success")
        for args in ([], ["--shared"], ["--shared-1m"], ["--engine-upgrade"]):
            with (
                self.subTest(args=args),
                patch.object(sys, "argv", ["trial.py", *args]),
                self.assertRaisesRegex(RuntimeError, "5 GiB"),
            ):
                self.trial.main()
        self.host.return_value = (6 * GIB, 60000, 60000)
        with patch.object(sys, "argv", ["trial.py", "--shared-1m"]):
            self.trial.main()
        self.assertEqual(make_server.call_args.kwargs, {})
