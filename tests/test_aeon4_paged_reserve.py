"""Exercise bridge admission without opening sockets or contacting a tokenizer."""

import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch

BRIDGE = (
    Path(__file__).resolve().parents[1]
    / "profile/inkling-2-mini-unbound-sglang/text-compat/inkling_bridge.py"
)
spec = importlib.util.spec_from_file_location("inkling_bridge", BRIDGE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

CONTEXT = 1_048_576
POOL = 1_359_360
LOCAL = ("127.0.0.1", 0, "127.0.0.1", 30001, 2)


class PagedReserveTests(unittest.TestCase):
    def setUp(self):
        self.aeon = self.enterContext(patch.object(bridge, "AEON4HTTPServer"))
        self.legacy = self.enterContext(patch.object(bridge, "ThreadingHTTPServer"))

    def test_long_inputs_preserve_xhigh_and_raw_budgets(self):
        server = bridge.make_server(
            *LOCAL, "aeon4", CONTEXT, None, POOL, 2304, decode_reserve=16384
        )
        gate = server.reservations
        for path in (bridge.CHAT, bridge.RESPONSES):
            for model, output, thinking in (
                (bridge.QUALITY_MODEL, 393216, 262144),
                (bridge.EXPERIMENT_MODEL, 131072, 87381),
            ):
                for size, weight, slots in (
                    (200000, 221184, 6),
                    (250000, 271872, 5),
                    (300000, 322560, 4),
                ):
                    with self.subTest(path=path, model=model, size=size):
                        body = {"model": model, "max_tokens": 131072}
                        if path == bridge.CHAT:
                            body["messages"] = [{"role": "user", "content": "test"}]
                        else:
                            body["input"] = "test"
                        payload, _, tokens = bridge.quality_request(
                            body, path, CONTEXT, lambda _, size=size: size
                        )
                        key = (
                            "max_tokens" if path == bridge.CHAT else "max_output_tokens"
                        )
                        self.assertEqual(payload[key], output)
                        self.assertEqual(payload["thinking_token_budget"], thinking)
                        self.assertEqual(
                            payload["chat_template_kwargs"]["reasoning_effort"], "xhigh"
                        )
                        self.assertEqual(tokens, size + output)
                        held = [gate.acquire(tokens, output) for _ in range(slots)]
                        self.assertEqual(held, [weight] * slots)
                        with self.assertRaises(bridge.CapacityError):
                            gate.acquire(tokens, output)
                        for charge in held:
                            gate.release(charge)
                        self.assertEqual((gate.available, gate.slots), (POOL, 8))

    def test_unknown_inputs_and_small_outputs_keep_full_charge(self):
        gate = bridge.make_server(
            *LOCAL, "aeon4", CONTEXT, None, POOL, 2304, decode_reserve=16384
        ).reservations
        for tokens, output, expected in (
            (CONTEXT, 0, 1055232),
            (CONTEXT, 256, 1055232),
            (2304, 128, 3 * 2304),
            (2305, 128, 4 * 2304),
            (23040, 16384, 12 * 2304),
            (23041, 16385, 12 * 2304),
        ):
            weight = gate.acquire(tokens, output)
            self.assertEqual(weight, expected)
            gate.release(weight)

    def test_bad_profiles_fail_before_binding(self):
        for kind, context, pool, block in (
            ("aeon4", CONTEXT, POOL - 1, 2304),
            ("aeon4", CONTEXT, bridge.POOL_BUDGET + 1, 2304),
            ("aeon4", CONTEXT, POOL, 1088),
            ("aeon4", 524288, POOL, 2304),
            ("qwen4", CONTEXT, None, bridge.BLOCK),
            ("tensorfold", CONTEXT, None, bridge.BLOCK),
            ("sglang", CONTEXT, None, bridge.BLOCK),
        ):
            with (
                self.subTest(kind=kind, context=context, pool=pool, block=block),
                self.assertRaises(ValueError),
            ):
                bridge.make_server(
                    *LOCAL, kind, context, None, pool, block, decode_reserve=16384
                )
        for value in (0, 16383, 16385, 32768, 16384.0, 65536.0, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bridge.make_server(
                    *LOCAL, "aeon4", CONTEXT, None, POOL, 2304, decode_reserve=value
                )
        self.legacy.assert_not_called()
        self.aeon.assert_not_called()

    def test_cli_and_previous_maintenance_profile(self):
        args = [
            "inkling_bridge.py",
            "--backend-kind",
            "aeon4",
            "--context-length",
            str(CONTEXT),
            "--block-size",
            "2304",
            "--pool-tokens",
            str(POOL),
        ]
        for flags, expected in (
            (["--decode-reserve", "16384"], 322560),
            (["--decode-reserve", "65536"], 370944),
            ([], 370944),
        ):
            with self.subTest(flags=flags), patch("sys.argv", [*args, *flags]):
                bridge.main()
                gate = self.aeon.return_value.reservations
                self.assertEqual(gate.acquire(693216, 393216), expected)
        with (
            patch("sys.argv", [*args, "--decode-reserve", "4096"]),
            patch("sys.stderr", io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            bridge.main()
        marker = "/private/maintenance.json"
        with patch(
            "sys.argv",
            [
                *args[:-1],
                "1320192",
                "--guard-maintenance-lock",
                "--maintenance-file",
                marker,
            ],
        ):
            bridge.main()
        server = self.aeon.return_value
        self.assertIs(server.guard_maintenance_lock, True)
        self.assertEqual(server.maintenance_file, marker)
        self.assertEqual(server.reservations.acquire(693216, 393216), 370944)
