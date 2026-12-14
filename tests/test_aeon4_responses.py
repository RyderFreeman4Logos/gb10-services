"""Offline tests for the digest-pinned AEON Responses budget backport."""

import ast
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROFILE = Path(__file__).resolve().parents[1] / "profile/aeon4-35b-a3b-liberated-nvfp4"
SCRIPT = PROFILE / "patch_responses.py"
spec = importlib.util.spec_from_file_location("aeon_patch_responses", SCRIPT)
backport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backport)

# Minimal independent fixture. Never import a model, vLLM or patched source.
EXPECTED = b"""from vllm.sampling_params import (
    SamplingParams,
    StructuredOutputsParams,
    ThinkingTokenBudget,
)


class ResponsesRequest:
    ignore_eos: bool = False
    thinking_token_budget: ThinkingTokenBudget = None

    def to_sampling_params(self):
        return SamplingParams.from_optional(
            logit_bias=self.logit_bias,
            thinking_token_budget=self.thinking_token_budget,
            seed=self.seed,
        )
"""
SOURCE = b"".join(
    line for line in EXPECTED.splitlines(True) if b"thinking" not in line.lower()
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ResponsesPatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "source.py"
        self.dst = self.root / "output.py"
        self.src.write_bytes(SOURCE)

    def apply_fixture(self, source=SOURCE, expected=EXPECTED):
        with (
            patch.object(backport, "SOURCE_SHA256", digest(source)),
            patch.object(backport, "PATCHED_SHA256", digest(expected)),
        ):
            return backport.patch_responses(self.src, self.dst)

    def test_three_insertions_keep_existing_fields_and_are_repeatable(self):
        result = self.apply_fixture()
        self.assertTrue(result["ok"])
        self.assertEqual(result["insertions"], 3)
        self.assertEqual(result["source_sha256"], digest(SOURCE))
        self.assertEqual(result["patched_sha256"], digest(EXPECTED))
        self.assertEqual(self.src.read_bytes(), SOURCE)
        self.assertEqual(self.dst.read_bytes(), EXPECTED)
        ast.parse(self.dst.read_bytes())
        original = self.dst.stat()
        self.assertEqual(self.apply_fixture(), result)
        self.assertEqual(original.st_ino, self.dst.stat().st_ino)
        self.assertEqual(set(self.root.iterdir()), {self.src, self.dst})

    def test_unpinned_input_never_publishes_a_result(self):
        result = subprocess.run(
            [sys.executable, "-I", SCRIPT, self.src, self.dst],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertFalse(json.loads(result.stdout)["ok"])
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        self.assertFalse(self.dst.exists())

    def test_missing_or_duplicate_anchor_and_wrong_output_digest(self):
        for data in (SOURCE.replace(b"ignore_eos", b"other"), SOURCE + SOURCE):
            with self.subTest(size=len(data)):
                self.src.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "insertion point"):
                    self.apply_fixture(source=data)
                self.assertFalse(self.dst.exists())
        self.src.write_bytes(SOURCE)
        with self.assertRaisesRegex(ValueError, "patched SHA-256"):
            self.apply_fixture(expected=EXPECTED + b" ")
        self.assertFalse(self.dst.exists())

    def test_reject_existing_wrong_destination_and_links(self):
        self.dst.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            self.apply_fixture()
        self.assertEqual(self.dst.read_bytes(), b"unrelated")
        self.dst.unlink()
        self.dst.symlink_to(self.src)
        with self.assertRaises(OSError):
            self.apply_fixture()
        self.assertEqual(self.src.read_bytes(), SOURCE)
        self.dst.unlink()
        original = self.src.rename(self.root / "original")
        self.src.symlink_to(original)
        with self.assertRaises(OSError):
            self.apply_fixture()
        self.assertFalse(self.dst.exists())

    def test_in_place_patch_is_rejected(self):
        self.dst = self.src
        with self.assertRaises(ValueError):
            self.apply_fixture()
        self.assertEqual(self.src.read_bytes(), SOURCE)


if __name__ == "__main__":
    unittest.main()
