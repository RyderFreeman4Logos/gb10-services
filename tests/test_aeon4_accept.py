"""Offline AEON4 release checks. No inference process or GB10 access required."""

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

PROFILES = Path(__file__).resolve().parents[1] / "profile"


def load_script(path):
    spec = importlib.util.spec_from_file_location(path.stem, PROFILES / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


accept = load_script(Path("aeon4-35b-a3b-liberated-nvfp4/accept.py"))
bridge = load_script(
    Path("inkling-2-mini-unbound-sglang/text-compat/inkling_bridge.py")
)


def metrics(**changes):
    fields = {
        "engine": "0",
        "block_size": 1088,
        "kv_cache_size_tokens": 2130423,
        "num_gpu_blocks": 1985,
        "enable_prefix_caching": True,
    }
    fields.update(changes)
    labels = ",".join(f'{k}="{v}"' for k, v in fields.items() if v is not None)
    return f"vllm:cache_config_info{{{labels}}} 1.0\n"


def model(name):
    return {
        "id": name,
        "root": bridge.AEON4,
        "context_length": 1048576,
        "max_model_len": 1048576,
    }


class CapacityTests(unittest.TestCase):
    def test_measured_blocks_and_ten_percent_reserve(self):
        for size, tokens, blocks in (
            (1088, 2130423, 1985),
            (128, 1800000, 12000),
            (512, 2300000, None),
            (1024, 2400000, "None"),
        ):
            with self.subTest(block_size=size):
                cap = accept.capacity(
                    metrics(
                        block_size=size,
                        kv_cache_size_tokens=tokens,
                        num_gpu_blocks=blocks,
                    )
                )
                usable = (
                    tokens
                    if not isinstance(blocks, int)
                    else min(tokens, blocks * size)
                )
                pool = cap["pool_tokens"]
                self.assertEqual(cap["effective_tokens"], usable)
                self.assertEqual(pool, min(1966080, usable * 9 // 10) // size * size)
                self.assertGreaterEqual(pool, 1048576 + 3 * size)
                self.assertEqual(pool % size, 0)

    def test_three_extra_blocks_after_safety_margin(self):
        block = 1088
        minimum = ((1048576 + block - 1) // block + 3) * block
        threshold = (minimum * 10 + 8) // 9
        cap = accept.capacity(metrics(kv_cache_size_tokens=threshold))
        self.assertEqual(cap["pool_tokens"], minimum)
        with self.assertRaisesRegex(accept.Failure, "insufficient"):
            accept.capacity(metrics(kv_cache_size_tokens=threshold - 1))

    def test_invalid_or_ambiguous_metrics(self):
        for text in (
            metrics() * 2,
            metrics(engine="1"),
            metrics(model_name="wrong"),
            metrics(enable_prefix_caching=False),
            metrics(block_size=0),
            metrics(kv_cache_size_tokens=0),
            metrics(num_gpu_blocks=50),
            metrics(num_gpu_blocks=0),
        ):
            with self.subTest(text=text), self.assertRaises(accept.Failure):
                accept.capacity(text)

    def test_thermal_thresholds(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for name in ("TGPU", "TSOC"):
                zone = base / ("thermal_zone_" + name)
                (zone / "device").mkdir(parents=True)
                (zone / "device/path").write_text("thermal." + name)
                (zone / "temp").write_text("90000")
            with patch.object(accept, "Path", return_value=base):
                self.assertEqual(accept.temperatures(), {"TSOC": 90000, "TGPU": 90000})
                (base / "thermal_zone_TGPU/temp").write_text("93000")
                with self.assertRaises(accept.Failure):
                    accept.temperatures()
                for name in ("TGPU", "TSOC"):
                    (base / ("thermal_zone_" + name) / "temp").write_text("91000")
                with self.assertRaises(accept.Failure):
                    accept.temperatures()


class StageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.baseline = Path(tmp.name) / "aeon4-sample.json"
        self.enterContext(patch.object(accept, "BASELINE", self.baseline))
        self.enterContext(
            patch.object(
                accept, "temperatures", return_value={"TSOC": 60000, "TGPU": 55000}
            )
        )
        self.api = self.enterContext(
            patch.object(accept, "api", side_effect=self.fake_api)
        )
        self.sleep = self.enterContext(patch.object(accept.time, "sleep"))
        self.config = metrics()
        self.start = "1.79727708027e+09"
        self.counts = {
            "drafts": 30,
            "draft_tokens": 30,
            "accepted_tokens": 12,
            "queries": 10000,
            "hits": 5000,
        }
        self.ids = {
            18012: {"qwen3-embedding-8b", "Qwen/Qwen3-Embedding-8B"},
            18013: {"Querit/Querit-4B", "Qwen/Qwen3-Reranker-8B", "qwen3-reranker-8b"},
        }
        self.ids[18010] = set(bridge.AEON4_MODELS)
        for port in (18005, 18009):
            self.ids[port] = (
                self.ids[18010].difference(bridge.LEGACY_RAW)
                | self.ids[18012]
                | self.ids[18013]
            )
        for port in (18011, 18014, 18015):
            self.ids[port] = (
                bridge.QUALITY_NAMES | {bridge.EXPERIMENT_MODEL}
            ).difference(bridge.LEGACY_RAW)
        self.rows = {
            port: [model(name) for name in sorted(ids)]
            for port, ids in self.ids.items()
        }
        self.rows[30001] = [
            {"id": bridge.AEON4, "root": "/models/aeon4", "max_model_len": 1048576}
        ]
        self.vector = [0.314159, -0.2]
        self.scores = [0.9, 0.1]

    def fake_api(self, port, path, body=None):
        if port == 30001 and path == "/metrics":
            return (
                self.config
                + f"process_start_time_seconds {self.start}\n"
                + "".join(
                    f'{accept.COUNTERS[k]}{{engine="0",model_name="{bridge.AEON4}"}} {v}.0\n'
                    for k, v in self.counts.items()
                )
            )
        if path == "/v1/models":
            return {"data": self.rows[port]}
        if path == "/health" and port in (18012, 18013):
            return ""
        if path == "/v1/embeddings" and port == 18009:
            return {"data": [{"embedding": self.vector}]}
        if path == "/v1/rerank" and port == 18009:
            return {
                "results": [
                    {"index": i, "relevance_score": v}
                    for i, v in enumerate(self.scores)
                ]
            }
        self.fail("unexpected endpoint")

    def invoke(self, stage, ok=True, *, shared=False, shared_1m=False):
        out = io.StringIO()
        args = ["--shared"] if shared else []
        if shared_1m:
            args.append("--shared-1m")
        with redirect_stdout(out):
            code = accept.main([*args, stage])
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        reply = json.loads(out.getvalue())
        self.assertEqual(code, 0 if ok else 1, reply)
        self.assertIs(reply["ok"], ok, reply)
        return reply

    def use_shared(self, context=524288):
        self.config = metrics(block_size=2304)
        self.counts.update(draft_tokens=90, accepted_tokens=40)
        self.rows[30001][0]["max_model_len"] = context
        for port in accept.PORTS:
            for row in self.rows[port]:
                if row["id"] in accept.TEXT | accept.RESERVED:
                    row.update(max_model_len=context, context_length=context)

    def test_shared_pool_block_and_context(self):
        self.invoke("pool", shared=True, ok=False)
        self.use_shared()
        self.invoke("pool", ok=False)
        self.config = metrics()
        self.assertEqual(
            self.invoke("pool", shared=True, ok=False)["error"], "shared_block_size"
        )
        minimum = (228 + 3) * 2304
        threshold = (minimum * 10 + 8) // 9
        self.config = metrics(block_size=2304, kv_cache_size_tokens=threshold)
        cap = self.invoke("pool", shared=True)
        self.assertEqual(cap["context"], 524288)
        self.assertEqual(cap["minimum_tokens"], minimum)
        self.assertEqual(cap["pool_tokens"], minimum)
        self.config = metrics(block_size=2304, kv_cache_size_tokens=threshold - 1)
        self.assertEqual(
            self.invoke("pool", shared=True, ok=False)["error"],
            "insufficient_kv_capacity",
        )

    def test_shared_1m_pool_uses_full_reservation(self):
        self.assertEqual(
            self.invoke("pool", shared_1m=True, ok=False)["error"], "shared_block_size"
        )
        self.use_shared()
        self.invoke("pool", shared_1m=True, ok=False)
        self.use_shared(1048576)
        self.invoke("pool", shared=True, shared_1m=True, ok=False)
        minimum = (456 + 3) * 2304
        threshold = (minimum * 10 + 8) // 9
        self.config = metrics(block_size=2304, kv_cache_size_tokens=threshold)
        cap = self.invoke("pool", shared_1m=True)
        self.assertEqual(cap["context"], 1048576)
        self.assertEqual(cap["minimum_tokens"], minimum)
        self.assertEqual(cap["pool_tokens"], minimum)
        self.config = metrics(block_size=2304, kv_cache_size_tokens=threshold - 1)
        self.assertEqual(
            self.invoke("pool", shared_1m=True, ok=False)["error"],
            "insufficient_kv_capacity",
        )

    def test_shared_1m_rejects_mtp_baseline_and_requires_draft_progress(self):
        self.config = metrics(block_size=2304)
        self.invoke("sample")
        self.use_shared(1048576)
        self.assertEqual(
            self.invoke("post", shared_1m=True, ok=False)["error"], "changed_shared"
        )
        before = self.invoke("sample", shared_1m=True)["counts"]
        self.counts = {key: value * 2 for key, value in before.items()}
        self.assertEqual(self.invoke("post", shared_1m=True)["delta"], before)
        self.invoke("post", ok=False)
        for change in (
            {"draft_tokens": 120, "accepted_tokens": 50},
            {"draft_tokens": 271},
            {"accepted_tokens": 40},
            {"hits": 5000},
        ):
            with self.subTest(change=change), patch.dict(self.counts, change):
                self.invoke("post", shared_1m=True, ok=False)

    def test_shared_1m_guard_only_retries_matching_512k_catalog(self):
        self.use_shared(1048576)
        stale = {"max_model_len": 524288, "context_length": 524288}
        with patch.dict(self.rows[18010][0], stale):
            self.invoke("public", shared_1m=True, ok=False)
        card = next(r for r in self.rows[18009] if r["id"] == accept.ROOT)
        with patch.dict(card, stale, root=accept.PREVIOUS):
            self.invoke("public", shared_1m=True, ok=False)
        self.sleep.assert_not_called()
        with (
            patch.dict(card, stale),
            patch.object(accept.time, "monotonic", side_effect=[0, 76]),
        ):
            self.assertEqual(
                self.invoke("public", shared_1m=True, ok=False)["error"],
                "context_18009",
            )
        card.update(stale)
        self.sleep.side_effect = lambda _: card.update(
            max_model_len=1048576, context_length=1048576
        )
        self.assertEqual(len(self.invoke("public", shared_1m=True)["catalog"]), 6)
        self.sleep.assert_called_once_with(3)

    def test_shared_requires_multi_token_delta_and_cache_progress(self):
        self.use_shared()
        sample = self.invoke("sample", shared=True)
        self.assertNotIn("shared_1m", sample)
        before = sample["counts"]
        delta = {
            "drafts": 3,
            "draft_tokens": 18,
            "accepted_tokens": 5,
            "queries": 20,
            "hits": 4,
        }
        for change, ok in (
            ({}, True),
            ({"draft_tokens": 4, "accepted_tokens": 1}, True),
            ({"draft_tokens": 3, "accepted_tokens": 1}, False),
            ({"draft_tokens": 19}, False),
            ({"accepted_tokens": 19}, False),
            ({"accepted_tokens": 0}, False),
            ({"hits": 0}, False),
            ({"hits": 21}, False),
            ({"queries": 0}, False),
        ):
            with self.subTest(change=change):
                progress = delta | change
                self.counts = {k: v + progress[k] for k, v in before.items()}
                reply = self.invoke("post", shared=True, ok=ok)
                if ok:
                    self.assertEqual(reply["delta"], progress)

    def test_shared_idle_baseline_and_invalid_totals(self):
        self.use_shared()
        for tokens in (29, 181):
            with patch.dict(self.counts, draft_tokens=tokens, accepted_tokens=1):
                self.invoke("sample", shared=True, ok=False)
        with patch.dict(self.counts, {key: 0 for key in self.counts}):
            self.invoke("sample", shared=True)
        self.assertEqual(self.invoke("post", shared=True)["delta"], self.counts)
        with patch.dict(self.counts, draft_tokens=30, accepted_tokens=10):
            self.invoke("public", shared=True, ok=False)

    def test_shared_guard_refresh_and_expiry(self):
        self.use_shared()
        current = self.rows[18009]
        stale = [model(row["id"]) for row in current]
        self.rows[18009] = stale
        self.sleep.side_effect = lambda _: self.rows.update({18009: current})
        reply = self.invoke("public", shared=True)
        self.assertEqual(len(reply["catalog"]), 6)
        self.sleep.assert_called_once_with(3)
        self.rows[18009] = stale
        with patch.object(accept.time, "monotonic", side_effect=[0, 76]):
            self.assertEqual(
                self.invoke("public", shared=True, ok=False)["error"], "context_18009"
            )

    def test_shared_never_retries_wrong_routes_or_stale_bridge(self):
        self.use_shared()
        for port in accept.PORTS:
            cards = [row for row in self.rows[port] if row["id"] in accept.TEXT]
            card = cards[0]
            cards[1].update(context_length=1048576, max_model_len=1048576)
            for change in (
                {"root": accept.PREVIOUS},
                {"root": "foreign"},
                {"max_model_len": 1048576},
                {"context_length": 262144, "max_model_len": 262144},
            ):
                with self.subTest(port=port, change=change), patch.dict(card, change):
                    self.invoke("public", shared=True, ok=False)
            cards[1].update(context_length=524288, max_model_len=524288)
        with patch.dict(
            self.rows[18010][0], context_length=1048576, max_model_len=1048576
        ):
            self.invoke("public", shared=True, ok=False)
        self.sleep.assert_not_called()

    def test_pool_sample_and_post(self):
        self.assertEqual(self.invoke("pool")["block_size"], 1088)
        self.assertFalse(self.baseline.exists())
        self.invoke("post", ok=False)
        self.invoke("sample")
        self.assertEqual(json.loads(self.baseline.read_bytes())["counts"], self.counts)
        old = self.counts
        self.counts = {k: 2 * v for k, v in old.items()}
        self.assertEqual(self.invoke("post")["delta"], old)
        self.assertTrue(
            all(
                len(c.args) == 2 and c.args[0] == 30001 for c in self.api.call_args_list
            )
        )

    def test_require_progress_from_same_engine(self):
        self.invoke("sample")
        old = self.counts
        for key in old:
            with self.subTest(stalled=key):
                self.counts = {k: v if k == key else v * 2 for k, v in old.items()}
                self.invoke("post", ok=False)
        self.counts = {k: v * 2 for k, v in old.items()}
        self.config = metrics(num_gpu_blocks=1984)
        self.invoke("post", ok=False)
        self.config = metrics()
        self.start = "1.79727709999e+09"
        self.invoke("post", ok=False)

    def test_invalid_mtp_and_prefix_counters(self):
        for change in (
            {"accepted_tokens": 31},
            {"draft_tokens": 60},
            {"hits": 10001},
            {"queries": -1},
        ):
            with self.subTest(change=change), patch.dict(self.counts, change):
                self.invoke("sample", ok=False)
        self.counts.pop("accepted_tokens")
        self.invoke("sample", ok=False)
        self.assertFalse(self.baseline.exists())

    def test_engine_must_match(self):
        for change in (
            {"max_model_len": 262144},
            {"id": "wrong"},
            {"root": "/models/qwen4"},
        ):
            with self.subTest(change=change), patch.dict(self.rows[30001][0], change):
                self.invoke("pool", ok=False)

    def test_six_catalogs_and_neighbors(self):
        result = self.invoke("public")
        self.assertEqual(
            result["catalog"],
            {
                "18005": 42,
                "18009": 42,
                "18010": 40,
                "18011": 19,
                "18014": 19,
                "18015": 19,
            },
        )
        self.assertEqual(
            result["neighbors"], {"embedding_dimensions": 2, "rerank_results": 2}
        )
        self.assertNotIn("0.314159", json.dumps(result))
        self.assertEqual(
            [c.args[1] for c in self.api.call_args_list if len(c.args) == 3],
            ["/v1/embeddings", "/v1/rerank"],
        )

    def test_catalog_must_preserve_routes_and_visibility(self):
        for port in accept.PORTS:
            with self.subTest(port=port):
                rows = self.rows[port]
                for variant in (rows[1:], rows + [rows[0]], rows + [model("aeon")]):
                    with patch.dict(self.rows, {port: variant}):
                        self.invoke("public", ok=False)
                card = next(row for row in rows if row["id"] == bridge.EXPERIMENT_MODEL)
                for change in (
                    {"context_length": 1000},
                    {"max_model_len": 1000},
                    {"root": "foreign"},
                ):
                    with patch.dict(card, change):
                        self.invoke("public", ok=False)
        self.sleep.assert_not_called()

    def test_only_wait_for_cached_previous_catalog(self):
        current = self.rows[18005]
        previous = [
            {**x, "root": accept.PREVIOUS} for x in current if x["id"] != bridge.AEON4
        ]
        self.rows[18005] = previous
        self.sleep.side_effect = lambda _: self.rows.update({18005: current})
        self.invoke("public")
        self.sleep.assert_called_once_with(3)
        self.rows[18005] = previous
        with patch.object(accept.time, "monotonic", side_effect=[0, 76]):
            self.invoke("public", ok=False)

    def test_neighbors_must_be_healthy(self):
        self.scores.reverse()
        self.invoke("public", ok=False)
        self.scores.reverse()
        self.vector = [float("nan")]
        self.invoke("public", ok=False)
        self.vector = [0, 0]
        self.invoke("public", ok=False)

    def test_unsafe_detail_never_printed(self):
        self.api.side_effect = ValueError("private response")
        self.assertEqual(self.invoke("pool", ok=False)["error"], "ValueError")
        self.assertNotIn("private", json.dumps(self.invoke("private", ok=False)))
