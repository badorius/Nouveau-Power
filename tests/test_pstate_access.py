"""Fixture tests for the administrator command that enables P-State writes."""

import importlib.util
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).parents[1] / "packaging" / "systemd" / "pstate-access.py"
GPU = "0000:01:00.0"
SECOND = "0000:02:00.0"
TABLE = "07: core 405 MHz memory 838 MHz\n0e: core 925 MHz memory 4000 MHz\nAC: core 405 MHz memory 680 MHz\n"


class PStateAccessTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("pstate_access", SCRIPT)
        self.access = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.access)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.pci = self.base / "pci"
        self.dri = self.base / "dri"
        self.driver = self.base / "drivers" / "nouveau"
        for path in (self.pci, self.dri, self.driver, self.base / "system"):
            path.mkdir(parents=True)
        self.dropin = self.base / "system" / "unit.d" / "50-nouveau-pstate.conf"
        paths = patch.multiple(self.access, PCI_DEVICES=self.pci, DEBUG_DRI=self.dri, DROPIN=self.dropin)
        paths.start()
        self.addCleanup(paths.stop)
        self.add_gpu(GPU)

    def add_gpu(self, address, directory=None):
        device = self.pci / address
        device.mkdir()
        (device / "driver").symlink_to(self.driver)
        (device / "class").write_text("0x030000\n")
        debug = self.dri / (directory or address)
        debug.mkdir()
        (debug / "pstate").write_text(TABLE)
        if directory:
            (device / "drm" / f"card{directory}").mkdir(parents=True)
            (debug / "name").write_text(f"nouveau dev={address} unique={address}\n")

    def run_command(self, *args, uid=0, failure=None):
        with patch.object(self.access.os, "geteuid", return_value=uid), \
                patch.object(self.access.subprocess, "run", side_effect=failure) as systemctl, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
            result = self.access.main(args)
        return result, [call.args[0][1] for call in systemctl.call_args_list], errors.getvalue()

    def test_enable_and_disable(self):
        self.assertEqual(self.run_command("enable"), (0, ["daemon-reload", "stop"], ""))
        self.assertEqual(self.dropin.read_text().splitlines()[1:],
                         ["[Service]", f"ReadWritePaths=-{self.dri / GPU / 'pstate'}"])
        self.assertEqual(self.dropin.stat().st_mode & 0o777, 0o644)
        self.assertEqual([path.name for path in self.dropin.parent.iterdir()], [self.dropin.name])
        self.assertEqual((self.dri / GPU / "pstate").read_text(), TABLE)
        self.assertEqual(self.run_command("enable")[0], 0)
        self.assertEqual(self.run_command("disable"), (0, ["daemon-reload", "stop"], ""))
        self.assertFalse(self.dropin.parent.exists())
        self.assertEqual(self.run_command("disable")[0], 0)

    def test_several_gpus_require_explicit_selection(self):
        self.add_gpu(SECOND)
        result, calls, errors = self.run_command("enable")
        self.assertEqual((result, calls), (1, []))
        self.assertIn(SECOND, errors)
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.run_command("enable", "--gpu", GPU, "--gpu", SECOND)[0], 0)
        self.assertEqual(self.dropin.read_text().count("ReadWritePaths=-"), 2)

    def test_rejects_unknown_numbered_and_symlinked_targets(self):
        self.add_gpu(SECOND, directory="1")
        linked = "0000:03:00.0"
        self.add_gpu(linked)
        pstate = self.dri / linked / "pstate"
        pstate.unlink()
        pstate.symlink_to(self.dri / GPU / "pstate")
        for address in ("0000:09:00.0", "../" + GPU, SECOND, linked):
            with self.subTest(address=address):
                result, calls, _ = self.run_command("enable", "--gpu", address)
                self.assertEqual((result, calls), (1, []))
                self.assertFalse(self.dropin.exists())

    def test_preserves_other_administrator_configuration(self):
        self.dropin.parent.mkdir()
        other = self.dropin.with_name("local.conf")
        other.write_text("# local\n")
        self.assertEqual(self.run_command("enable")[0], 0)
        self.assertEqual(self.run_command("disable")[0], 0)
        self.assertEqual(other.read_text(), "# local\n")
        self.dropin.write_text("# written by hand\n")
        for command in ("enable", "disable"):
            result, calls, _ = self.run_command(command)
            self.assertEqual((result, calls), (1, []))
            self.assertEqual(self.dropin.read_text(), "# written by hand\n")

    def test_requires_administrator_and_reports_systemctl_failure(self):
        self.assertEqual(self.run_command("enable", uid=1000)[:2], (1, []))
        self.assertFalse(self.dropin.exists())
        failure = subprocess.CalledProcessError(1, "systemctl")
        result, _, errors = self.run_command("enable", failure=failure)
        self.assertEqual(result, 1)
        self.assertIn("Could not enable", errors)


if __name__ == "__main__":
    unittest.main()
