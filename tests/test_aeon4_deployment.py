"""Check what will actually ship, including identity and rollback dependencies."""

import contextlib
import importlib.util
import io
import json
import sys
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch as mock_patch

from scripts import gb10_thermal as thermal

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profile/aeon4-35b-a3b-liberated-nvfp4"


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DeploymentTests(unittest.TestCase):
    def test_staged_tokenizer_selection_keeps_generation_on_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            stage = Path(temp) / "release"
            subprocess.run([PROFILE / "stage.sh", stage], check=True)
            probe = module(stage / "compare-quality.py")
            aeon = json.loads((stage / "artifacts.lock.json").read_text())["model"]
            cli = ["probe", "--run", "apc", "--url", "http://guard:18009"]
            direct = ["--engine-url", "http://engine:30001"]
            select = ["--engine-model", aeon]

            def exercise(options):
                _, _, body = next(probe.history_cases(1))
                reply = {"tokens": [1], "count": 1}
                with mock_patch.object(probe, "fetch", return_value=reply) as fetch:
                    probe.tokenize(options, body)
                    target, route, payload, _ = fetch.call_args.args
                    sent.append((target[1], route, payload["model"]))
                self.assertEqual(options.url[1], "guard")
                self.assertEqual(body["model"], "qwen-27b-latest-raw")
                return True

            sent = []
            with mock_patch.object(probe, "run_apc", exercise):
                for flags in ([], direct, direct + select):
                    with mock_patch.object(sys, "argv", cli + flags):
                        self.assertEqual(probe.main(), 0)
                with mock_patch.object(sys, "argv", cli + select):
                    with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                        probe.main()
            self.assertEqual(sent, [
                ("guard", "/v1/tokenize", probe.RAW),
                ("engine", "/tokenize", probe.ENGINE_MODEL),
                ("engine", "/tokenize", aeon),
            ])

    def test_private_bundle_and_engine_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            stage = Path(temp) / "release"
            subprocess.run([PROFILE / "stage.sh", stage], check=True)
            self.assertEqual(stage.stat().st_mode & 0o777, 0o700)
            staged = {p.name for p in stage.iterdir()}
            self.assertTrue(
                {
                    "verify_scope.py",
                    "verify_artifacts.py",
                    "artifacts.lock.json",
                    "admission_probe.py",
                    "accept.py",
                    "tune.py",
                    "long_context.py",
                    "trial.py",
                    "check-quality.py",
                    "inkling_bridge.py",
                    "qualify.py",
                    "gb10_thermal.py",
                    "patch_responses.py",
                }
                <= staged
            )
            self.assertFalse(any(p.endswith(".toml") for p in staged))
            self.assertNotEqual(
                subprocess.run([PROFILE / "stage.sh", stage], check=False).returncode, 0
            )
            scope = module(stage / "verify_scope.py")
            patch = module(stage / "patch_responses.py")
            text = (stage / "95-aeon4.conf.in").read_text()
            start = text.split("ExecStart=/usr/bin/docker ", 1)[1].split(
                "\nExecStartPost=", 1
            )[0]
            args = shlex.split(start.replace(chr(92) + "\n", " "))
            self.assertEqual(patch.IMAGE, scope.AEON_IMAGE)
            self.assertEqual(
                args[args.index(scope.AEON_IMAGE) + 1 :][:4], thermal.AEON4_ARGS
            )
            self.assertEqual(thermal.AEON4_ARGS, scope.AEON_ARGS)
            self.assertIn("ai.nokeep.gb10.profile=aeon4-nvfp4", args)
            self.assertTrue(any("dst=" + patch.MODULE + ",readonly" in x for x in args))
            for flag, value in (
                ("--max-model-len", "1048576"),
                ("--max-num-seqs", "8"),
                ("--moe-backend", "flashinfer_cutlass"),
                ("--tool-call-parser", "qwen4"),
                ("--reasoning-parser", "qwen4"),
                ("--attention-config.indexer_kv_dtype", "bf16"),
                ("--speculative-config", '{"method":"mtp","num_speculative_tokens":1}'),
                ("--override-generation-config", '{"repetition_penalty":1.0}'),
                ("--memory", "71g"),
                ("--memory-swap", "71g"),
                ("--memory-swappiness", "0"),
                ("--kv-cache-memory-bytes", "@KV_BYTES@"),
            ):
                self.assertEqual(args.count(flag), 1)
                self.assertEqual(args[args.index(flag) + 1], value)
            self.assertIn("--enable-prefix-caching", args)
            self.assertIn("AEON_PLE_FILE_DIR=/ple", args)
            self.assertNotIn("--engram-config", args)
            self.assertFalse(any("POPULATE=1" in x for x in args))

    def test_upgrade_pins_engine_and_native_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            stage = Path(temp) / "release"
            subprocess.run([PROFILE / "stage.sh", stage], check=True)
            template = (stage / "96-aeon4-v035.conf.in").read_text()
            old = module(stage / "verify_scope.py")
            new = module(stage / "verify_scope_035.py")
            self.assertNotEqual(old.AEON_IMAGE, new.AEON_IMAGE)
            self.assertEqual(
                new.AEON_IMAGE,
                "ghcr.io/aeon-7/aeon-vllm-ultimate@sha256:b6fefb133ea668ced7fdd276c5950cb0da07722870d95e53a2941d1540a9b95e",
            )
            self.assertEqual(
                (stage / "verify_scope.py")
                .read_text()
                .replace(old.AEON_IMAGE, new.AEON_IMAGE),
                (stage / "verify_scope_035.py").read_text(),
            )
            self.assertNotIn("responses.py", template)
            self.assertNotIn("/ple", template)
            self.assertEqual(template.count("aeon4-v035/verify_scope.py"), 2)
            start = template.split("ExecStart=/usr/bin/docker ", 1)[1].split(
                "\nExecStartPost=", 1
            )[0]
            args = shlex.split(start.replace(chr(92) + "\n", " "))
            self.assertEqual(args[args.index(new.AEON_IMAGE) + 1 :][:4], old.AEON_ARGS)
            for folder in (".nv/ComputeCache", ".triton/cache", ".tilelang/cache"):
                self.assertIn(
                    f"type=bind,src=%h/.cache/gb10-aeon4-jit-035-b6fefb13/{folder},dst=/root/{folder}",
                    args,
                )
            for opt in (
                "AEON_TARGET_LMHEAD_FP8=0",
                "AEON_DRAFT_LMHEAD_FP8=0",
                "AEON_PLE_FILE_DIR=",
                "MAX_JOBS=1",
                "CMAKE_BUILD_PARALLEL_LEVEL=1",
                "VLLM_TRITON_JIT_WARMUP_NUM_THREADS=1",
                "FLASHINFER_NVCC_THREADS=1",
                "CUTE_DSL_CACHE_DIR=/root/.cache/cute_dsl",
                "TORCHINDUCTOR_CACHE_DIR=/root/.cache/torchinductor",
                "OMP_NUM_THREADS=2",
                "--enable-prefix-caching",
            ):
                self.assertIn(opt, args)
            for key, expected in (
                ("--max-model-len", "1048576"),
                ("--max-num-seqs", "8"),
                ("--attention-config.indexer_kv_dtype", "bf16"),
                ("--dtype", "bfloat16"),
                ("--kv-cache-dtype", "auto"),
                ("--memory", "71g"),
                ("--memory-swap", "71g"),
                ("--engram-config", '{"disk_offload":true}'),
                ("--speculative-config", '{"method":"mtp","num_speculative_tokens":1}'),
            ):
                self.assertEqual(args.count(key), 1)
                self.assertEqual(args[args.index(key) + 1], expected)

    def test_upgrade_tuning_keeps_cold_start_and_partial_prefill_headroom(self):
        tune = module(PROFILE.parent / "qwen4-35b-a3b-unbound-nvfp4/tune.py")
        gib = 2**30
        def sample(free):
            return dict(n=61, seconds=60, long=False, tested_context=262144,
                        min_kib=free * 2**20, max_kib=free * 2**20, median_kib=free * 2**20)
        self.assertEqual(tune.next_size(sample(9), 34 * gib), 36.375 * gib)
        self.assertEqual(tune.next_size(sample(14), 35 * gib), 38 * gib)
        self.assertEqual(tune.next_size(sample(9), 38 * gib, seeded=True), 39.875 * gib)
        self.assertLess(tune.next_size(sample(5.5), 34 * gib), 34 * gib)
        with self.assertRaises(ValueError):
            tune.next_size(sample(4.9), 34 * gib)

    def test_plateau_rejects_busy_or_outside_envelope(self):
        import sys
        from unittest.mock import patch

        with patch.dict(
            sys.modules,
            {"qualify": object(), "inkling_bridge": object(), "long_context": object()},
        ):
            trial = module(PROFILE / "trial.py")
        for kib, ok in (
            (5 * 1024**2 - 1, False),
            (6 * 1024**2, True),
            (7 * 1024**2 + 1, False),
        ):
            with patch.object(trial, "q") as q, patch.object(trial, "time") as clock:
                clock.monotonic.return_value = 0
                q.GIB_KIB = 1024**2
                q.sample.side_effect = [(n, kib) for n in range(61)]
                self.assertEqual(trial.plateau()["accepted"], ok)
                q.drained.return_value = False
                with self.assertRaises(RuntimeError):
                    trial.plateau()

    def test_responses_probe_needs_measurable_budget_and_final_answer(self):
        quality = module(
            PROFILE.parent / "qwen4-35b-a3b-unbound-nvfp4/check-quality.py"
        )
        name = "responses-tiny"
        self.assertIn(name, quality.CASES)
        endpoint, request = quality.build_case(name, "forced", "raw")
        self.assertEqual(endpoint, "/responses")
        self.assertEqual(request["model"], "raw")
        self.assertEqual(request["thinking_token_budget"], 8)
        self.assertTrue(request["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(request["reasoning"]["effort"], "xhigh")
        self.assertGreater(request["max_output_tokens"], 8)
        for thinking, answer, ok in (
            (8, "83", True),
            (9, "83", False),
            (0, "83", False),
            (8, "", False),
        ):
            row = {
                "test": name,
                "reasoning_tokens": thinking,
                "output_tokens": 12,
                "finished": True,
            }
            quality.score(row, answer)
            self.assertEqual(row["ok"], ok)
