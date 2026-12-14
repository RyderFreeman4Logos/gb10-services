import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import gb10_thermal as t

HOT = (94000, 93200)
COLD = (81000, 81500)
ID = "1" * 64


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
        for i in range(30):
            self.g.sample(i, HOT if i % 4 else (97000, 91100))
        self.target.assert_not_called()
        self.assertEqual(self.cpu.read_text(), t.NORMAL)

    def test_limit_expires(self):
        self.heat()
        self.g.sample(23, HOT)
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
