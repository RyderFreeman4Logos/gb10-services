"""Offline checks of the transfer and acceptance boundaries for the GB10 profile."""

import importlib.util
import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profile" / "qwen4-35b-a3b-unbound-nvfp4"
GIB = 2**30


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tune = load_module("tune", PROFILE / "tune.py")
qualify = load_module("qualify", PROFILE / "qualify.py")
thermal = load_module("thermal", ROOT / "scripts/gb10_thermal.py")
artifacts = load_module("artifacts", PROFILE / "verify_artifacts.py")


class DeploymentTests(unittest.TestCase):
    def test_thermal_identity_matches_actual_launch(self):
        drop = (PROFILE / "90-qwen4.conf.in").read_text()
        start = drop.split("ExecStart=/usr/bin/docker ", 1)[1].split(
            "\nExecStartPost", 1
        )[0]
        args = shlex.split(start.replace(chr(92) + "\n", " "))
        self.assertEqual(
            args[args.index("--label") + 1], "ai.nokeep.gb10.profile=qwen4-nvfp4"
        )
        self.assertEqual(args[args.index("--entrypoint") + 1], "vllm")
        at = args.index(artifacts.IMAGE)
        self.assertEqual(args[at + 1 : at + 5], thermal.QWEN4_ARGS)
        self.assertEqual(args[at + 4], qualify.MODEL)
        self.assertNotIn("--quantization", args)
        self.assertEqual(
            json.loads(args[args.index("--engram-config") + 1]), {"disk_offload": True}
        )
        self.assertEqual(int(args[args.index("--max-model-len") + 1]), qualify.CONTEXT)
        self.assertGreaterEqual(qualify.CONTEXT, 262144 + 50000)
        self.assertIn("127.0.0.1:30001:8000", args)
        self.assertIn(
            f"--context-length {qualify.CONTEXT}",
            (PROFILE / "90-qwen4-bridge.conf").read_text(),
        )
        self.assertEqual(
            args[args.index("--memory") + 1], args[args.index("--memory-swap") + 1]
        )
        self.assertIn("llm_guard_proxy_publish_cgroup_registration.sh", drop)
        subprocess.run(["bash", "-n", PROFILE / "cutover.sh"], check=True)

    @staticmethod
    def plateau(free, long=True):
        return {
            "min_kib": (free - 0.1) * 2**20,
            "max_kib": (free + 0.1) * 2**20,
            "median_kib": free * 2**20,
            "long": long,
            "n": 61,
            "seconds": 60.01,
        }

    def test_retune_caps_increments_and_preserves_room(self):
        self.assertEqual(tune.next_size(self.plateau(32, False), 16 * GIB), 32 * GIB)
        self.assertEqual(tune.next_size(self.plateau(9), 32 * GIB), 34.75 * GIB)
        self.assertEqual(tune.next_size(self.plateau(6, False), 16 * GIB), 14 * GIB)
        self.assertEqual(tune.next_size(self.plateau(10), 40 * GIB), 43.75 * GIB)
        self.assertEqual(tune.next_size(self.plateau(15), 40 * GIB), 44 * GIB)
        with self.assertRaises(ValueError):
            tune.next_size(self.plateau(10), 44 * GIB)
        for patch_ in (
            {"seconds": 59},
            {"n": 45},
            {"max_kib": 12 * 2**20},
            {"min_kib": 5 * 2**20 - 1},
        ):
            with self.assertRaises(ValueError):
                tune.next_size({**self.plateau(9), **patch_}, 32 * GIB)

    def test_thermal_and_memory_floor_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            for sample in [
                (5242879, 60000, 60000),
                (6200000, 93000, 84000),
                (6200000, 91000, 91000),
            ]:
                with (
                    patch.object(qualify, "host", return_value=sample),
                    self.assertRaises(RuntimeError),
                ):
                    qualify.sample(Path(d), "test")

    def test_drain_requires_both_metrics_for_all_labels(self):
        for lines, result in [
            ([], False),
            (["running 0"], False),
            (["running 0", "waiting 0"], True),
            (["running 0", "waiting 0", "running 1"], False),
        ]:
            with patch.object(qualify.urllib.request, "urlopen") as urlopen:
                text = "\n".join(
                    "vllm:num_requests_" + x.replace(" ", '{engine="0"} ')
                    for x in lines
                )
                urlopen.return_value.__enter__.return_value.read.return_value = (
                    text.encode()
                )
                self.assertEqual(qualify.drained(), result)

    def test_short_or_partial_sample_never_passes(self):
        for long, free, accepts in [
            (False, 6, False),
            (True, 6, True),
            (True, 7.1, False),
        ]:
            with (
                tempfile.TemporaryDirectory() as d,
                patch.object(
                    qualify,
                    "api",
                    return_value={
                        "data": [
                            {"id": qualify.MODEL, "max_model_len": qualify.CONTEXT}
                        ]
                    },
                ),
                patch.object(qualify, "drained", return_value=True),
                patch.object(qualify, "probe") as probe,
                patch.object(qualify, "check_isolated_bridge") as bridge,
                patch.object(qualify.time, "monotonic", return_value=0),
                patch.object(qualify.time, "sleep"),
                patch.object(
                    qualify,
                    "sample",
                    side_effect=[(s, int(free * 2**20)) for s in range(-1, 61)],
                ),
            ):
                qualify.measure(Path(d), long)
                self.assertEqual(probe.call_count, 2 if long else 1)
                self.assertEqual(bridge.call_count, int(long))
                if long:
                    probe.assert_called_with(Path(d), 262144)
                result = json.loads((Path(d) / "plateau.json").read_text())
                self.assertEqual(result["accepted"], accepts)
                self.assertGreaterEqual(result["seconds"], 60)
