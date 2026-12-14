"""Exercise the AEON4 verifier with synthetic safetensors and no model runtime."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROFILE = Path(__file__).resolve().parents[1] / "profile/aeon4-35b-a3b-liberated-nvfp4"
SCRIPT = PROFILE / "verify_artifacts.py"
spec = importlib.util.spec_from_file_location("aeon_artifacts", SCRIPT)
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)
SHARD = "model-q-model.safetensors"


def encoded(obj):
    return json.dumps(obj).encode()


def file_info(data):
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def snapshot(root):
    """Preserve the layer counts, using one byte per synthetic FP8 matrix."""
    layers = {
        f"layer.{i}": {"quant_algo": "FP8_PER_CHANNEL_PER_TOKEN"} for i in range(320)
    }
    header = {
        key + ".weight": {
            "dtype": "F8_E4M3",
            "shape": [1, 1],
            "data_offsets": [i, i + 1],
        }
        for i, key in enumerate(layers)
    }
    layers.update({f"moe.{i}": {"quant_algo": "NVFP4"} for i in range(40)})
    q = {
        "quant_algo": "MIXED_PRECISION",
        "quant_method": "modelopt",
        "quantized_layers": layers,
        "ignore": [],
    }
    config = {
        "architectures": ["Qwen4MoeForConditionalGeneration"],
        "model_type": "qwen4_moe",
        "text_config": {
            "dtype": "bfloat16",
            "max_position_embeddings": 1048576,
            "split_ngram_parts": 128,
        },
        "quantization_config": q,
    }
    quant = {
        "quant_algo": "MIXED_PRECISION",
        "quantized_layers": layers,
        "exclude_modules": [],
        "kv_cache_quant_algo": None,
    }
    raw = encoded(header)
    shard = len(raw).to_bytes(8, "little") + raw + bytes(len(header))
    index = {
        "metadata": {"total_size": len(shard)},
        "weight_map": dict.fromkeys(header, SHARD),
    }
    data = {
        SHARD: shard,
        "config.json": encoded(config),
        "hf_quant_config.json": encoded({"quantization": quant}),
        "tokenizer_config.json": encoded({"tokenizer_class": "Qwen4Tokenizer"}),
        "tokenization_qwen4.py": b"raise AssertionError('not importable')",
        verify.INDEX: encoded(index),
        "assets/art.jpg": b"art",
    }
    (root / "assets").mkdir()
    files = {}
    for name, content in data.items():
        (root / name).write_bytes(content)
        files[name] = file_info(content)
    files["assets/art.jpg"]["git_blob_sha1"] = hashlib.sha1(b"blob 3\0art").hexdigest()
    return {"files": files, "indexed_tensors": len(header)}


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lock = snapshot(self.root)

    def test_release_lock(self):
        doc = verify.read_lock()
        files = doc["files"]
        self.assertEqual(doc["revision"], "143463c67b3bdce6f350287525394b31481279a2")
        self.assertEqual(doc["indexed_tensors"], 124586)
        self.assertEqual(sum(x["size"] for x in files.values()), 65959256619)
        shards = [n for n in files if n.endswith(".safetensors")]
        self.assertEqual(len(shards), 15)
        self.assertEqual(sum(files[n]["size"] for n in shards), 65939149824)
        self.assertEqual(
            files[verify.INDEX]["sha256"],
            "d09f0aabd37bb2fc7a669e53004cb320cfdd463cb6b29b7ce58b097543365cd9",
        )
        with (
            patch.object(verify, "LOCK", self.root / verify.INDEX),
            self.assertRaisesRegex(verify.Mismatch, "manifest SHA-256"),
        ):
            verify.read_lock()

    def test_complete_snapshot_and_bounded_reads(self):
        with patch.object(verify, "CHUNK", 31):
            result = verify.verify_model(self.root, self.lock)
        self.assertTrue(result["ok"])
        self.assertEqual(result["indexed_tensors"], 320)
        self.assertEqual(result["payload_bytes"], 320)
        self.assertEqual(
            result["header_bytes"] + 320, (self.root / SHARD).stat().st_size
        )
        self.assertFalse((self.root / "__pycache__").exists())

    def test_same_size_mutation_in_every_file(self):
        for name in self.lock["files"]:
            with self.subTest(name=name):
                path = self.root / name
                data = path.read_bytes()
                path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
                with self.assertRaises(verify.Mismatch):
                    verify.verify_model(self.root, self.lock)
                path.write_bytes(data)

    def test_index_and_quantization_must_agree_with_files(self):
        for name in [verify.INDEX, "hf_quant_config.json"]:
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes()
                data = json.loads(original)
                if name == verify.INDEX:
                    mapping = data["weight_map"]
                    mapping["absent"] = mapping.pop("layer.0.weight")
                else:
                    data["quantization"]["kv_cache_quant_algo"] = "FP8"
                path.write_bytes(encoded(data))
                self.lock["files"][name] = file_info(path.read_bytes())
                with self.assertRaises(verify.Mismatch):
                    verify.verify_model(self.root, self.lock)
                path.write_bytes(original)
                self.lock["files"][name] = file_info(original)

    def test_reject_links_extra_files_and_nonregular_entries(self):
        path = self.root / "assets/art.jpg"
        extra = self.root / "extra"
        extra.write_bytes(path.read_bytes())
        with self.assertRaises(verify.Mismatch):
            verify.verify_model(self.root, self.lock)
        extra.unlink()
        path.unlink()
        path.symlink_to(self.root / "config.json")
        with self.assertRaises(verify.Mismatch):
            verify.verify_model(self.root, self.lock)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(verify.Mismatch):
            verify.verify_model(self.root, self.lock)
        path.unlink()
        path.parent.rmdir()
        path.parent.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            verify.verify_model(self.root, self.lock)

    def test_header_offsets_shapes_and_dtype(self):
        def check(first, second, dtype="U8", shape=(1,), size=2):
            raw = encoded(
                {
                    "a": {"dtype": dtype, "shape": shape, "data_offsets": first},
                    "b": {"dtype": "U8", "shape": [1], "data_offsets": second},
                }
            )
            names = dict.fromkeys(("a", "b"), SHARD)
            return verify.check_shard(SHARD, raw, len(raw) + 8 + size, names, set())

        self.assertEqual(check([1, 2], [0, 1]), 2)
        for options in [
            {"first": [0, 1], "second": [0, 1]},
            {"first": [0, 1], "second": [2, 3]},
            {"dtype": "unknown"},
            {"dtype": "BF16"},
            {"shape": [False]},
            {"size": 3},
        ]:
            with self.subTest(options=options), self.assertRaises(verify.Mismatch):
                check(**({"first": [0, 1], "second": [1, 2]} | options))
        with self.assertRaisesRegex(verify.Mismatch, "duplicate"):
            verify.decode(b'{"weight_map":{"a":1,"a":2}}')

    def test_quantized_roles_and_ple_rows(self):
        def check(shard, key, dtype, shape, fp8=False):
            size = verify.WIDTHS[dtype] * shape[0] * shape[1]
            raw = encoded(
                {key: {"dtype": dtype, "shape": shape, "data_offsets": [0, size]}}
            )
            remaining = {key} if fp8 else set()
            value = verify.check_shard(
                shard, raw, len(raw) + 8 + size, {key: shard}, remaining
            )
            self.assertFalse(remaining)
            self.assertEqual(value, size)

        ple = "model-ngram-extra.safetensors"
        expert = "test.mlp.experts.0.down_proj.weight"
        check(ple, "shard_127.weight", "BF16", [1250028, 128])
        check(SHARD, expert, "U8", [2048, 256])
        check(SHARD, "attn.weight", "F8_E4M3", [2048, 4096], True)
        for args in [
            (ple, "shard_127.weight", "BF16", [1250027, 128]),
            (ple, "shard_127.weight", "F8_E4M3", [1250028, 128]),
            (SHARD, expert, "F8_E4M3", [2048, 256]),
            (SHARD, "attn.weight", "BF16", [2048, 4096], True),
        ]:
            with self.subTest(args=args), self.assertRaises(verify.Mismatch):
                check(*args)

    def test_inventory_change_after_hashing_fails_closed(self):
        original = verify.read_verified

        def replace_after_last_hash(fd, name, spec, identity):
            data = original(fd, name, spec, identity)
            if name == SHARD:
                path = self.root / "assets/art.jpg"
                replacement = self.root / "replacement"
                replacement.write_bytes(b"bad")
                replacement.replace(path)
            return data

        with (
            patch.object(verify, "read_verified", side_effect=replace_after_last_hash),
            self.assertRaisesRegex(verify.Mismatch, "snapshot"),
        ):
            verify.verify_model(self.root, self.lock)

    def test_cli_rejects_incomplete_snapshot_without_disclosing_contents(self):
        (self.root / "private-name").write_bytes(b"private-data")
        run = subprocess.run(
            [sys.executable, "-I", SCRIPT, self.root],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(run.returncode, 1)
        self.assertEqual(
            json.loads(run.stdout), {"ok": False, "error": "snapshot contents"}
        )
        self.assertEqual(run.stderr, "")


if __name__ == "__main__":
    unittest.main()
