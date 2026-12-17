"""The shared recipe must reach the actual service and keep its memory limits."""

import importlib.util
import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

P = Path(__file__).resolve().parents[1] / "profile/aeon4-35b-a3b-liberated-nvfp4"
spec = importlib.util.spec_from_file_location("shared_util", P / "shared_util.py")
shared_util = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared_util)


class Shared(unittest.TestCase):
    def test_rendered_dflash_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory) / "shared"
            subprocess.run([P / "stage.sh", release], check=True)
            subprocess.run(
                ["sha256sum", "-c", "--quiet", "release.sha256"],
                cwd=release,
                check=True,
            )
            self.assertTrue((release / "shared_util.py").is_file())
            raw = (release / "97-aeon4-shared.conf.in").read_text()
            config = raw.replace("@UTIL@", "0.50").replace("@RESTART@", "no")
            self.assertNotIn("@", config.replace("ultimate@sha256:", "ultimate:"))
            args = shlex.split(
                config.split("ExecStart=/usr/bin/docker ", 1)[1]
                .split("\nExecStartPost=", 1)[0]
                .replace(chr(92) + "\n", " ")
            )
            self.assertNotIn("--kv-cache-memory-bytes", args)
            for key, val in {
                "--max-model-len": "524288",
                "--max-num-seqs": "32",
                "--block-size": "2304",
                "--max-num-batched-tokens": "16384",
                "--gpu-memory-utilization": "0.50",
                "--memory": "71g",
                "--memory-swap": "71g",
                "--memory-swappiness": "0",
                "--attention-config.indexer_kv_dtype": "bf16",
                "--kv-cache-dtype": "auto",
                "--dtype": "bfloat16",
                "--moe-backend": "flashinfer_cutlass",
            }.items():
                self.assertEqual(args.count(key), 1)
                self.assertEqual(args[args.index(key) + 1], val)
            for flag in (
                "--enable-prefix-caching",
                "--async-scheduling",
                "AEON_PLE_FILE_DIR=",
                "AEON_DRAFT_LMHEAD_FP8=1",
                "AEON_TARGET_LMHEAD_FP8=1",
                "MAX_JOBS=1",
            ):
                self.assertIn(flag, args)
            self.assertEqual(
                json.loads(args[args.index("--engram-config") + 1]),
                {"disk_offload": True},
            )
            self.assertEqual(
                json.loads(args[args.index("--speculative-config") + 1]),
                {
                    "method": "dflash",
                    "model": "/draft",
                    "num_speculative_tokens": 6,
                    "num_speculative_tokens_per_batch_size": [
                        [1, 1, 6],
                        [2, 2, 5],
                        [3, 3, 4],
                        [4, 24, 3],
                        [25, 64, 2],
                    ],
                    "quantization": "fp8",
                },
            )
            self.assertIn(
                "type=bind,src=%h/models/hf/Qwen4-35B-A3B-DFlash2-c5a9152602aa,dst=/draft,readonly",
                args,
            )
            self.assertIn("aeon4-shared/verify_scope.py --aeon4 --bind", config)

    def test_shared_retry_needs_headroom_throughout_warmup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            plateau = {
                "tested_context": 524288,
                "accepted": False,
                "min_kib": 9 * 1024**2,
                "max_kib": 10 * 1024**2,
                "median_kib": 9.5 * 1024**2,
                "n": 61,
                "seconds": 60.4,
            }
            (path / "plateau.json").write_text(json.dumps(plateau))
            base = "1 context-524288 9400000\n2 plateau 9700000\n"

            def trial(kib):
                (path / "memory.tsv").write_text(f"0 startup {kib}\n" + base)
                return shared_util.tune(path, 0.50)

            self.assertEqual(trial(9400000), 0.523)
            self.assertLess(trial(6500000), 0.505)
            with self.assertRaises(ValueError):
                trial(5800000)
            (path / "memory.tsv").write_text(base)
            with self.assertRaises(ValueError):
                shared_util.tune(path, 0.50)
            for key, val in (
                ("tested_context", 262144),
                ("seconds", 59),
                ("n", 59),
                ("accepted", True),
                ("min_kib", 4 * 1024**2),
            ):
                (path / "plateau.json").write_text(json.dumps({**plateau, key: val}))
                with self.assertRaises(ValueError):
                    trial(9000000)
