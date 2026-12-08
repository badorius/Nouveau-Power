import importlib
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from nouveau_power import cli
from nouveau_power.hardware import discover, open_pstate
from nouveau_power.pstate import MAX_BYTES, parse, read_table
from nouveau_power.write import set_pstate

ADDRESS = "0000:01:00.0"
SECOND_GPU = "0001:04:00.0"
TABLE = (
    "07: core 405 MHz memory 838 MHz DC\n"
    "0f: core 405-925 MHz memory 5016 MHz AC *\n"
    "AC: core 862 MHz memory 5016 MHz\n"
)


class ParserTests(unittest.TestCase):
    def test_active_selection_and_actual_clocks(self):
        table = parse(TABLE)
        self.assertEqual(table.states["0f"]["core"], (405, 925))
        self.assertEqual(table.active, "0f")
        self.assertEqual(table.selected, {"AC": "0f", "DC": "07"})
        self.assertEqual(table.power, "AC")
        self.assertEqual(table.actual, {"core": 862, "memory": 5016})

    def test_reference_boot_state_and_explicit_selection(self):
        rows = (
            "07: core 270-405 MHz memory 838 MHz\n"
            "0a: core 270-925 MHz memory 1560 MHz\n"
            "0e: core 270-925 MHz memory 4000 MHz\n"
            "0f: core 270-925 MHz memory 5016 MHz"
        )
        boot = parse(rows + "\nAC: core 405 MHz memory 680 MHz\n")
        self.assertEqual(list(boot.states), ["07", "0a", "0e", "0f"])
        self.assertIsNone(boot.active)
        self.assertEqual(boot.selected, {})
        self.assertEqual(boot.actual, {"core": 405, "memory": 680})
        selected = parse(rows + " AC DC *\nAC: core 925 MHz memory 5016 MHz\n")
        self.assertEqual(selected.active, "0f")
        self.assertEqual(selected.selected, {"AC": "0f", "DC": "0f"})

    def test_unknown_power_and_automatic_selection(self):
        table = parse("2a: memory 800 MHz\n--: memory 800 MHz DC\n")
        self.assertIsNone(table.active)
        self.assertEqual(table.selected, {"DC": "auto"})
        self.assertEqual(table.power, "--")

    def test_hexadecimal_ids_can_overlap_power_source_names(self):
        table = parse("ac: core 405 MHz AC *\ndc: core 600 MHz DC\nDC: core 405 MHz\n")
        self.assertEqual(list(table.states), ["ac", "dc"])
        self.assertEqual(table.power, "DC")
        self.assertEqual(table.active, "ac")

    def test_rejects_malformed_tables(self):
        for data in (
            "",
            "07: core 405 MHz\n",
            TABLE.replace("0f:", "07:"),
            TABLE.replace(" DC", " DC *"),
            TABLE.replace(" DC", " AC"),
            TABLE.replace("405-925", "925-405"),
            TABLE.replace("862", "400-862"),
            TABLE.replace("AC: ", "XX: "),
            TABLE.replace("MHz AC", "GHz AC"),
            TABLE.replace("MHz AC", "MHz unexpected AC"),
            TABLE + "DC: memory 838 MHz\n",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse(data)

    def test_rejects_oversized_and_non_ascii_reads(self):
        for raw in (b" " * (MAX_BYTES + 1), b"\xff\n", TABLE.encode().rstrip(), TABLE.encode().replace(b"862", b"\x1b862")):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                with tempfile.TemporaryFile() as table:
                    table.write(raw)
                    table.seek(0)
                    read_table(table.fileno())


class FilesystemTests(unittest.TestCase):
    def enter_context(self, manager):
        result = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return result

    def setUp(self):
        root = Path(self.enter_context(tempfile.TemporaryDirectory()))
        self.pci = root / "pci"
        self.pci.mkdir()
        self.debug = root / "debug"
        self.debug.mkdir()
        self.enter_context(patch.object(cli, "PCI_DEVICES", self.pci))
        self.enter_context(patch.object(cli, "DEBUG_DRI", self.debug))
        self.device = self.make_gpu(ADDRESS)
        self.path = self.make_table(ADDRESS)

    def make_gpu(self, address, driver="nouveau", pci_class="0x030000"):
        device = self.pci / address
        device.mkdir()
        (device / "driver").symlink_to(f"../../drivers/{driver}")
        (device / "class").write_text(pci_class)
        return device

    def make_table(self, directory):
        path = self.debug / directory / "pstate"
        path.parent.mkdir()
        path.write_text(TABLE)
        return path

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            try:
                code = cli.main(list(args))
            except SystemExit as error:
                code = error.code
        return code, out.getvalue(), err.getvalue()

    def test_discovery_ignores_other_drivers_and_non_display_functions(self):
        self.make_gpu(SECOND_GPU, driver="nvidia")
        self.make_gpu("0000:01:00.1", pci_class="0x040300")
        self.assertEqual([gpu.name for gpu in discover(self.pci)], [ADDRESS])

    def test_legacy_mapping_uses_primary_card_from_sysfs(self):
        (self.device / "drm" / "card7").mkdir(parents=True)
        (self.device / "drm" / "renderD128").mkdir()
        preferred = self.make_table("7")
        self.make_table("128")
        (preferred.parent / "name").write_text(f"nouveau dev={ADDRESS} unique={ADDRESS}\n")
        with open_pstate(self.device, self.debug) as (_, path):
            self.assertEqual(path, self.path)
        self.path.unlink()
        with open_pstate(self.device, self.debug) as (_, path):
            self.assertEqual(path, preferred)
        self.assertEqual(self.run_cli("set", "0f")[0], 0)
        self.assertEqual(preferred.read_bytes(), TABLE.encode() + b"0f\n")

    def test_numbered_interface_must_identify_the_selected_gpu(self):
        (self.device / "drm" / "card7").mkdir(parents=True)
        self.path.unlink()
        table = self.make_table("7")
        identity = table.parent / "name"
        self.assertIn("no device identity", self.run_cli("set", "0f")[2])
        for record in (f"nouveau dev={SECOND_GPU}", f"nvidia dev={ADDRESS}"):
            identity.write_text(record + "\n")
            self.assertIn("does not match", self.run_cli("set", "0f")[2])
        self.assertEqual(table.read_text(), TABLE)

    def test_invalid_cli_arguments_never_open_debugfs(self):
        with patch.object(cli, "open_pstate") as opener:
            for address in ("../../tmp", "0000:01:20.0", "0000:01:00.8", "/tmp/file"):
                self.assertEqual(self.run_cli("set", "0f", "--gpu", address)[0], 2)
            for state in ("0x0f", "0f\n", "0f;id", "auto"):
                self.assertEqual(self.run_cli("set", state)[0], 2)
            opener.assert_not_called()

    def test_device_unbound_between_discovery_and_open(self):
        with patch.object(cli, "discover", return_value=[self.device]):
            (self.device / "driver").unlink()
            code, _, stderr = self.run_cli("set", "0f")
        self.assertEqual(code, 1)
        self.assertIn("no longer bound", stderr)
        self.assertEqual(self.path.read_text(), TABLE)

    def test_list_help_version_and_status(self):
        self.assertIn("0.1.0", self.run_cli("--version")[1])
        self.assertIn("{list,status,set}", self.run_cli("--help")[1])
        self.assertIn("core 405-925 MHz", self.run_cli("list")[1])
        code, stdout, stderr = self.run_cli("status")
        self.assertEqual((code, stderr), (0, ""))
        for expected in ("Active pstate: 0f", "Selected on DC: 07", "core: 862 MHz"):
            self.assertIn(expected, stdout)

    def test_hwmon_is_available_when_debugfs_is_denied(self):
        monitor = self.device / "hwmon" / "hwmon4"
        monitor.mkdir(parents=True)
        (monitor / "name").write_text("nouveau\n")
        (monitor / "temp1_input").write_text("57500\n")
        (monitor / "temp1_label").write_text("GPU\n")
        (monitor / "temp2_input").write_text("invalid\n")
        (monitor / "temp3_input").write_text("51000\n")
        (monitor / "temp3_label").write_bytes(b"\xff")
        (monitor / "temp4_input").write_text("9" * 1000)
        (monitor / "temp5_input").write_text("52000\n")
        (monitor / "temp5_label").write_text("GPU\x1b[2J")
        with patch.object(cli, "open_pstate", side_effect=PermissionError):
            code, stdout, stderr = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("Temperature (GPU): 57.5 °C", stdout)
        self.assertIn("permission denied", stderr)
        self.assertIn("Temperature (temp3): 51 °C", stdout)
        self.assertIn("Temperature (temp5): 52 °C", stdout)
        self.assertNotIn("\x1b", stdout)

    def test_missing_and_empty_interface(self):
        self.path.unlink()
        self.assertIn("unavailable", self.run_cli("list")[2])
        self.path.write_text("DC: core 405 MHz\n")
        self.assertIn("no selectable pstates", self.run_cli("list")[2])

    def test_multiple_gpus_require_selection_for_set(self):
        self.make_gpu(SECOND_GPU)
        self.make_table(SECOND_GPU)
        self.assertIn(SECOND_GPU, self.run_cli("list")[1])
        self.assertEqual(self.run_cli("set", "0f", "--dry-run")[0], 2)
        code, stdout, stderr = self.run_cli("--gpu", SECOND_GPU, "set", "0F", "--dry-run")
        self.assertEqual((code, stderr), (0, ""))
        self.assertIn(SECOND_GPU, stdout)

    def test_read_commands_and_dry_run_never_open_pstate_for_writing(self):
        with patch("nouveau_power.write.set_pstate") as writer, patch(
            "nouveau_power.hardware.os.open", wraps=os.open
        ) as opener:
            self.assertEqual(self.run_cli("list")[0], 0)
            self.assertEqual(self.run_cli("status")[0], 0)
            self.assertEqual(self.run_cli("set", "0f", "--dry-run")[0], 0)
            self.assertEqual(self.run_cli("set", "0b", "--dry-run")[0], 1)
            self.assertEqual(self.run_cli("set", "0f\n", "--dry-run")[0], 2)
            writer.assert_not_called()
            pstate_opens = [call.args[1] for call in opener.call_args_list if call.args[0] == "pstate"]
            self.assertEqual(len(pstate_opens), 4)
            self.assertTrue(all(flags & os.O_ACCMODE == os.O_RDONLY for flags in pstate_opens))
        self.assertEqual(self.path.read_text(), TABLE)

    def test_writer_requests_only_an_advertised_state_on_fixture(self):
        self.assertEqual(self.run_cli("set", "0F")[0], 0)
        self.assertEqual(self.path.read_bytes(), TABLE.encode() + b"0f\n")

    def test_writer_rejects_symlinks_and_invalid_state_without_writing(self):
        for state in ("0b", "none", "0f\n"):
            with self.subTest(state=state), self.assertRaises(ValueError):
                set_pstate(self.device, self.debug, state)
        target = self.make_table("other")
        self.path.unlink()
        self.path.symlink_to(target)
        for command in (("list",), ("status",), ("set", "0f", "--dry-run"), ("set", "0f")):
            self.assertEqual(self.run_cli(*command)[0], 1)
        self.path.unlink()
        self.path.parent.rmdir()
        self.path.parent.symlink_to(target.parent, target_is_directory=True)
        self.assertEqual(self.run_cli("set", "0f")[0], 1)
        self.assertEqual(target.read_text(), TABLE)

    def test_validation_and_write_keep_same_descriptor_when_path_replaced(self):
        import nouveau_power.write as writer

        original = self.path.with_name("original")

        def replace_path(fd):
            table = read_table(fd)
            self.path.rename(original)
            self.path.write_text(TABLE)
            return table

        with patch.object(writer, "read_table", side_effect=replace_path):
            self.assertEqual(self.run_cli("set", "0f")[0], 0)
        self.assertEqual(self.path.read_text(), TABLE)
        self.assertEqual(original.read_bytes(), TABLE.encode() + b"0f\n")

    def test_write_failures_close_descriptor_without_retry(self):
        for failure in (1, InterruptedError("interrupted"), OSError("device removed")):
            with self.subTest(failure=failure), patch("nouveau_power.write.os.write") as write:
                if isinstance(failure, int):
                    write.return_value = failure
                else:
                    write.side_effect = failure
                self.assertEqual(self.run_cli("set", "0f")[0], 1)
                write.assert_called_once()
                fd = write.call_args.args[0]
                with self.assertRaises(OSError):
                    os.fstat(fd)
        self.assertEqual(self.path.read_text(), TABLE)

    def test_importing_entry_point_does_not_run_cli(self):
        with patch.object(cli, "main") as main, patch.object(cli, "open_pstate") as opener:
            importlib.reload(importlib.import_module("nouveau_power.__main__"))
            main.assert_not_called()
            opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
