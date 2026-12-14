import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROFILE = Path(__file__).resolve().parents[1] / "profile/qwen4-35b-a3b-unbound-nvfp4"
spec = importlib.util.spec_from_file_location(
    "verify_scope", PROFILE / "verify_scope.py"
)
scope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)


class QwenScopeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.multiple(scope, CID=root / "cid", PROC=root / "proc", CGROUP=root)
        )
        cid = "d" * 64
        scope.CID.write_text(cid)
        scope.CID.chmod(0o600)
        self.unit = f"docker-{cid}.scope"
        self.group = f"/user.slice/user-{scope.UID}.slice/user@{scope.UID}.service/app.slice/{self.unit}"
        self.folder = root / self.group[1:]
        self.folder.mkdir(parents=True)
        self.proc = scope.PROC / "123" / "cgroup"
        self.proc.parent.mkdir(parents=True)
        self.proc.write_text("0::" + self.group)
        for name, value in (
            ("memory.max", scope.LIMIT),
            ("memory.current", 123456),
            ("memory.swap.max", 0),
            ("memory.swap.current", 0),
        ):
            (self.folder / name).write_text(str(value))
        self.docker = [
            cid,
            "/" + scope.NAME,
            True,
            123,
            "started",
            scope.IMAGE,
            "vllm",
            "qwen4-nvfp4",
            scope.ARGS,
            scope.LIMIT,
            scope.LIMIT,
        ]
        self.writes = []
        self.swap = "0"
        self.run = self.enterContext(
            patch.object(scope, "run", side_effect=self.command)
        )

    def command(self, *args):
        if args[0] == "/usr/bin/docker":
            self.assertEqual(args[-1], scope.NAME)
            return json.dumps(self.docker)
        if "set-property" in args:
            self.writes.append(args)
            return ""
        self.assertEqual(args[-1], self.unit)
        if "MemoryMax" in args:
            return str(scope.LIMIT)
        return self.group if "ControlGroup" in args else self.swap

    def test_docker_cid_publication_race(self):
        scope.CID.write_text("")
        with patch.object(
            scope.time, "sleep", side_effect=lambda _: scope.CID.write_text("d" * 64)
        ) as delay:
            scope.await_container()
        self.assertEqual(delay.call_count, 1)
        self.assertEqual(self.writes, [])

    def test_wait_never_admits_a_bad_identity(self):
        self.docker[2] = False
        with self.assertRaises(ValueError):
            scope.await_container(0)
        self.assertEqual(self.writes, [])

    def test_profile_matches_pinned_identity(self):
        drop = (PROFILE / "90-qwen4.conf.in").read_text()
        self.assertLess(
            drop.index("--await-container"),
            drop.index("llm_guard_proxy_publish_cgroup"),
        )
        self.assertIn("--entrypoint vllm " + scope.IMAGE, drop)
        self.assertIn(" ".join(scope.ARGS), drop)
        gib = scope.LIMIT // 2**30
        self.assertIn(f"--memory {gib}g --memory-swap {gib}g", drop)

    def test_aeon4_scope_is_distinct_from_old_qwen4(self):
        root = PROFILE.parent / "aeon4-35b-a3b-liberated-nvfp4"
        drop = (root / "95-aeon4.conf.in").read_text()
        self.assertIn("--entrypoint vllm " + scope.AEON_IMAGE, drop)
        self.assertIn(" ".join(scope.AEON_ARGS), drop)
        self.assertIn("profile=aeon4-nvfp4", drop)
        self.assertEqual(drop.count("verify_scope.py --aeon4 "), 2)
        with patch.multiple(scope, LABEL="aeon4-nvfp4", ARGS=scope.AEON_ARGS, IMAGE=scope.AEON_IMAGE):
            with self.assertRaises(ValueError):
                scope.verify(True)
            self.assertFalse(self.writes)
            self.docker[7:9] = [scope.LABEL, scope.ARGS]
            with self.assertRaises(ValueError):
                scope.verify(True)
            self.docker[5] = scope.IMAGE
            scope.verify(True)
        with self.assertRaises(ValueError):
            scope.verify(False)

    def test_bind_only_exact_scope_and_check_read_only(self):
        scope.verify(True)
        scope.verify(False)
        self.assertEqual(
            self.writes,
            [
                (
                    *scope.SYSTEMCTL,
                    "set-property",
                    "--runtime",
                    self.unit,
                    "MemorySwapMax=0",
                )
            ],
        )

    def test_refuse_foreign_or_untrusted_containers_before_binding(self):
        for i, bad in [
            (0, "1" * 64),
            (1, "/vllm-embedding"),
            (2, False),
            (3, 0),
            (5, "other"),
            (6, "other"),
            (7, None),
            (8, ["serve", "rerank"]),
            (9, 72 * 2**30),
            (10, -1),
        ]:
            with self.subTest(field=i):
                old = self.docker[i]
                self.docker[i] = bad
                with self.assertRaises(ValueError):
                    scope.verify(True)
                self.docker[i] = old
        self.assertEqual(self.writes, [])

    def test_kernel_limits_and_membership(self):
        for file in (
            self.proc,
            self.folder / "memory.max",
            self.folder / "memory.swap.max",
            self.folder / "memory.swap.current",
        ):
            old = file.read_text()
            file.write_text("1")
            with self.assertRaises(ValueError):
                scope.verify(False)
            file.write_text(old)
        self.swap = "infinity"
        with self.assertRaises(ValueError):
            scope.verify(True)

    def test_reject_out_of_range_memory(self):
        (self.folder / "memory.current").write_text(str(scope.LIMIT + 1))
        with self.assertRaises(ValueError):
            scope.verify(False)

    def test_refuse_replacement(self):
        def replace(*args):
            if "set-property" in args:
                self.docker[4] = "new start"
            return self.command(*args)

        self.run.side_effect = replace
        with self.assertRaisesRegex(ValueError, "generation"):
            scope.verify(True)

    def test_untrusted_cid(self):
        scope.CID.chmod(0o644)
        with self.assertRaises(ValueError):
            scope.verify(True)
        self.run.assert_not_called()
