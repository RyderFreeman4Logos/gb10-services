import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import gb10_thermal as t

HOT = (94000, 93200)
COLD = (81000, 81500)
ID = "1" * 64


class TargetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.enterContext(patch.multiple(t, CIDFILE=root / "target.cid", PROC=root))
        t.CIDFILE.write_text(ID)
        self.proc = root / "123"
        self.proc.mkdir()
        self.group = "0::/" + str(t.control(ID).parent.relative_to("/sys/fs/cgroup"))
        (self.proc / "cgroup").write_text(self.group + "\n")
        (self.proc / "comm").write_text("VLLM::APIServer\n")
        self.inspect = self.enterContext(patch.object(t.subprocess, "check_output"))
        self.args = [
            "serve",
            "/models/qwen4",
            "--served-model-name",
            "nokeepai/Qwen4-35B-A3B-Unbound",
        ]
        self.container = [ID, "/" + t.NAME, 123, "vllm", "qwen4-nvfp4", self.args]

    def test_qwen4_with_rewritten_process_title(self):
        self.inspect.return_value = json.dumps(self.container)
        self.assertEqual(t.target(), ID)
        cmd = self.inspect.call_args.args[0]
        self.assertEqual(cmd[-1], t.NAME)
        self.assertIn("ai.nokeep.gb10.profile", cmd[-2])

    def test_aeon4_only_matches_exact_text_argv(self):
        self.container[4] = "aeon4-nvfp4"
        self.inspect.return_value = json.dumps(self.container)
        with self.assertRaises(ValueError):
            t.target()
        self.container[5] = [
            "serve",
            "/models/aeon4",
            "--served-model-name",
            "AEON-7/AEON4-35B-A3B-LIBERATED-NVFP4",
        ]
        self.inspect.return_value = json.dumps(self.container)
        self.assertEqual(t.target(), ID)
        self.container[4] = "qwen4-nvfp4"
        self.inspect.return_value = json.dumps(self.container)
        with self.assertRaises(ValueError):
            t.target()

    def test_original_tensorfold(self):
        (self.proc / "comm").write_text("tensorfold-nati\n")
        self.container[3:] = [
            "/opt/nvidia/nvidia_entrypoint.sh",
            None,
            ["tensorfold-native", "serve", "/models/inkling", "--name"],
        ]
        self.inspect.return_value = json.dumps(self.container)
        self.assertEqual(t.target(), ID)

    def test_reject_wrong_container_profile_and_invocation(self):
        for index, bad in [
            (0, "2" * 64),
            (1, "/vllm-embedding"),
            (1, "/querit-4b-vllm"),
            (2, 0),
            (3, "other/vllm"),
            (4, None),
            (4, "other"),
            (5, None),
            (5, ["bench", *self.args[1:]]),
            (5, ["serve", "/models/embedding", *self.args[2:]]),
            (5, [*self.args[:3], "reranker"]),
        ]:
            with self.subTest(index=index, value=bad):
                record = self.container.copy()
                record[index] = bad
                self.inspect.return_value = json.dumps(record)
                with self.assertRaises(ValueError):
                    t.target()

    def test_reject_pid_in_other_scope(self):
        self.inspect.return_value = json.dumps(self.container)
        (self.proc / "cgroup").write_text(self.group.replace(ID, "2" * 64))
        with self.assertRaises(ValueError):
            t.target()


class ThermalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        p = patch.multiple(t, LEASE=root / "lease", SCOPE=root)
        p.start()
        self.addCleanup(p.stop)
        self.cpu = t.control(ID)
        self.cpu.parent.mkdir()
        self.cpu.write_text(t.NORMAL)
        self.g = t.Guard()
        q = patch.object(t, "target", return_value=ID)
        self.target = q.start()
        self.addCleanup(q.stop)

    def heat(self):
        for i in range(4):
            self.g.sample(i, HOT)
        self.assertEqual(self.cpu.read_text().strip(), t.LIMIT)

    def test_shared_paces_on_the_first_dual_reading_and_cools_for_six(self):
        g = t.Guard(early=True)
        g.sample(0, (82000, 85000))
        self.target.assert_not_called()
        g.sample(0.5, (83000, 83000))
        self.assertEqual(self.cpu.read_text().strip(), t.LIMIT)
        for i in range(1, 6):
            g.sample(0.5 + i / 2, (78500, 79000))
        self.assertTrue(t.LEASE.exists())
        g.sample(3.5, (79000, 79000))
        self.assertFalse(t.LEASE.exists())
        self.assertEqual(self.cpu.read_text().strip(), t.NORMAL)

    def test_shared_restores_on_timeout_or_lost_sensor(self):
        for when, sample in [(20, HOT), (0.5, None)]:
            g = t.Guard(early=True)
            g.sample(0, (88100, 88100))
            self.assertTrue(t.LEASE.exists())
            g.sample(when, sample)
            self.assertFalse(t.LEASE.exists())
            self.assertEqual(self.cpu.read_text().strip(), t.NORMAL)

    def test_hysteresis(self):
        self.heat()
        for i in range(4, 6):
            self.g.sample(i, COLD)
        self.assertTrue(t.LEASE.exists())
        self.g.sample(6, (81500, 83000))
        for i in range(7, 10):
            self.g.sample(i, COLD)
        self.assertEqual(self.cpu.read_text().strip(), t.NORMAL)
        self.assertFalse(t.LEASE.exists())

    def test_single_sensor_and_spikes(self):
        for i, sample in enumerate([(97000, 87999), HOT, (87999, 97000), HOT, None]):
            self.g.sample(i, sample)
        self.target.assert_not_called()
        self.assertEqual(self.cpu.read_text(), t.NORMAL)

    def test_threshold_uses_elapsed_seconds(self):
        for at in (0, 1, 1.99):
            self.g.sample(at, (88000, 88000))
        self.target.assert_not_called()
        self.g.sample(2, (88000, 88000))
        self.assertEqual(self.cpu.read_text().strip(), t.LIMIT)

    def test_limit_expires(self):
        self.heat()
        self.g.sample(21, HOT)
        self.assertEqual(self.cpu.read_text().strip(), t.LIMIT)
        self.g.sample(22, HOT)
        self.assertEqual(self.cpu.read_text().strip(), t.NORMAL)

    def test_sensor_lost(self):
        self.heat()
        self.g.sample(5, None)
        self.assertEqual(self.cpu.read_text().strip(), t.NORMAL)

    def test_external_changes_preserved(self):
        self.cpu.write_text("15000 100000")
        self.assertFalse(t.pace(ID))
        self.cpu.write_text(t.NORMAL)
        self.heat()
        self.cpu.write_text("22000 100000")
        t.restore()
        self.assertEqual(self.cpu.read_text(), "22000 100000")

    def test_interrupted_and_removed(self):
        self.heat()
        t.restore()
        t.restore()
        self.assertEqual(self.cpu.read_text().strip(), t.NORMAL)
        self.g = t.Guard()
        self.heat()
        self.cpu.unlink()
        t.restore()
        self.assertFalse(t.LEASE.exists())

    def test_valid_id_required(self):
        for invalid in ["..", ID[:12], "", ID + "0", "/etc", "0" * 63 + "g"]:
            with self.assertRaises(ValueError):
                t.control(invalid)

    def test_hot_but_identity_changed(self):
        self.target.side_effect = ValueError
        with self.assertRaises(ValueError):
            for i in range(4):
                self.g.sample(i, HOT)
        self.assertEqual(self.cpu.read_text(), t.NORMAL)

    def test_existing_lease_not_overwritten(self):
        t.LEASE.write_text("2" * 64)
        self.assertFalse(t.pace(ID))
        self.assertEqual(t.LEASE.read_text(), "2" * 64)
        self.assertEqual(self.cpu.read_text(), t.NORMAL)
