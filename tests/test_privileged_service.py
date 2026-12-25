"""Service tests using a private bus, mock authority and temporary hardware."""

from contextlib import contextmanager
import fcntl
import errno
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = None

if Gio is not None:
    from nouveau_power import privileged_service as service


AUTHORITY_XML = """<node><interface name="org.freedesktop.PolicyKit1.Authority">
  <method name="CheckAuthorization">
    <arg type="(sa{sv})" direction="in"/>
    <arg type="s" direction="in"/>
    <arg type="a{ss}" direction="in"/>
    <arg type="u" direction="in"/>
    <arg type="s" direction="in"/>
    <arg type="(bba{ss})" direction="out"/>
  </method>
  <method name="CancelCheckAuthorization"><arg type="s" direction="in"/></method>
</interface></node>"""
ADDRESS = "0000:01:00.0"
TABLE = (
    "07: core 405 MHz memory 838 MHz DC\n"
    "0f: core 405-925 MHz memory 5016 MHz AC *\n"
    "AC: core 862 MHz memory 5016 MHz\n"
)


@unittest.skipUnless(Gio is not None and shutil.which("dbus-daemon"), "requires Gio and dbus-daemon")
class PrivateBusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = Path(temp.name) / "bus.conf"
        config.write_text(f"""<busconfig>
          <type>session</type><listen>unix:tmpdir={temp.name}</listen>
          <policy context="default">
            <allow send_destination="*" eavesdrop="false"/>
            <allow receive_sender="*" eavesdrop="false"/>
            <allow own="*"/>
          </policy>
        </busconfig>""")
        self.broker = subprocess.Popen(
            ["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address=1"],
            stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(self.stop_broker)
        self.address = self.broker.stdout.readline().strip()
        self.assertTrue(self.address.startswith("unix:"))
        self.loop = GLib.MainLoop()
        self.server = self.connect()
        self.client = self.connect()
        self.authority = self.connect()
        self.authorization = (True, False, {})
        self.authority_seen = []
        self.cancelled = []
        self.delayed = []
        self.hold_authorization = False
        self.node = Gio.DBusNodeInfo.new_for_xml(AUTHORITY_XML)
        self.authority.register_object(
            service.AUTHORITY_OBJECT, self.node.interfaces[0], self.handle_auth, None, None
        )
        self.authority.call_sync(
            service.BUS, "/org/freedesktop/DBus", service.BUS, "RequestName",
            GLib.Variant("(su)", (service.AUTHORITY, 4)), GLib.VariantType.new("(u)"),
            service.NO_AUTO_START, 1000, None,
        )
        self.collect = Mock(return_value=[])
        self.change = Mock(return_value=("unavailable", []))
        self.application = service.SnapshotService(self.server, self.loop, collect=self.collect, change=self.change)
        self.addCleanup(self.application.close)
        self.application.start()

    def stop_broker(self):
        if self.broker.poll() is None:
            self.broker.terminate()
        self.broker.wait(timeout=5)
        self.broker.stdout.close()

    def connect(self):
        connection = Gio.DBusConnection.new_for_address_sync(
            self.address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None,
        )
        connection.set_exit_on_close(False)
        self.addCleanup(lambda: None if connection.is_closed() else connection.close_sync(None))
        return connection

    def handle_auth(self, connection, sender, path, interface, method, parameters, invocation):
        if method == "CancelCheckAuthorization":
            self.cancelled.append(parameters.unpack()[0])
            invocation.return_value(None)
        else:
            self.authority_seen.append(parameters.unpack())
            if self.hold_authorization:
                self.delayed.append(invocation)
            else:
                invocation.return_value(GLib.Variant("((bba{ss}))", (self.authorization,)))

    def pump_until(self, predicate):
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            if not context.iteration(False):
                time.sleep(0.001)
        self.assertTrue(predicate(), "private bus operation timed out")

    def request(self, client=None, *, interface=None, method="GetSnapshot", args=None):
        response = []
        client = client or self.client

        def done(connection, result, _user_data):
            try:
                response.append(connection.call_finish(result).unpack())
            except GLib.Error as error:
                response.append(Gio.DBusError.get_remote_error(error))

        client.call(
            service.NAME, service.OBJECT, interface or service.INTERFACE, method, args,
            None, service.NO_AUTO_START, 3500, None, done, None,
        )
        return response

    def reply(self, **kwargs):
        response = self.request(**kwargs)
        self.pump_until(lambda: bool(response))
        return response[0]

    def test_registered_typed_interface(self):
        xml, = self.reply(interface="org.freedesktop.DBus.Introspectable", method="Introspect")
        self.assertIn('method name="GetSnapshot"', xml)
        self.assertIn(service.SNAPSHOT, xml)
        self.assertIn('method name="SetPState"', xml)
        self.assertEqual(self.reply(method="SetPState"), "org.freedesktop.DBus.Error.InvalidArgs")
        self.assertEqual(self.authority_seen, [])
        self.collect.assert_not_called()

    def test_authorizes_distinct_broker_senders_without_session_metadata(self):
        row = (ADDRESS, ["07", "0f"], ("0f", "0f", "07"), "AC", {"core": 862}, "ok")
        self.collect.return_value = [row]
        other = self.connect()
        for client in (self.client, other):
            self.assertEqual(self.reply(client=client), ([row],))
            subject, action, details, flags, cancellation = self.authority_seen[-1]
            self.assertEqual(subject, ("system-bus-name", {"name": client.get_unique_name()}))
            self.assertEqual((action, details, flags), (service.READ_ACTION, {}, 0))
            self.assertTrue(cancellation)
        self.assertNotEqual(self.authority_seen[0][-1], self.authority_seen[1][-1])

    def test_disconnected_sender_cannot_collect_even_if_watch_has_not_fired(self):
        sender = self.client.get_unique_name()
        self.client.close_sync(None)
        pending = Mock(connected=True)
        self.assertIsNone(self.application._collect_for_caller(pending, sender))
        self.collect.assert_not_called()

    def test_denial_challenge_cancellation_and_ambiguous_decision(self):
        for result in (
            (False, False, {}), (False, True, {}), (True, True, {}),
            (True, False, {"polkit.dismissed": "true"}),
        ):
            with self.subTest(result=result):
                self.authorization = result
                self.assertEqual(self.reply(), service.INTERFACE + ".Error.AccessDenied")
        self.collect.assert_not_called()

    def test_missing_authority_denies_without_collecting(self):
        self.authority.close_sync(None)
        self.assertEqual(self.reply(), service.INTERFACE + ".Error.AccessDenied")
        self.collect.assert_not_called()

    def test_unresponsive_authority_times_out_and_cancels(self):
        self.hold_authorization = True
        with patch.object(service, "CALL_TIMEOUT_MS", 60):
            self.assertEqual(self.reply(), service.INTERFACE + ".Error.AccessDenied")
            self.pump_until(lambda: bool(self.cancelled))
        self.assertEqual(self.cancelled, [self.authority_seen[0][-1]])
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.collect.assert_not_called()

    def test_malformed_arguments_do_not_reach_authority(self):
        self.assertEqual(
            self.reply(args=GLib.Variant("(s)", (":1.99",))),
            "org.freedesktop.DBus.Error.InvalidArgs",
        )
        self.assertEqual(self.authority_seen, [])
        self.collect.assert_not_called()

    def test_concurrent_request_does_not_queue_another_authorization(self):
        self.hold_authorization = True
        first = self.request()
        self.pump_until(lambda: bool(self.delayed))
        self.assertEqual(self.reply(client=self.connect()), service.INTERFACE + ".Error.Busy")
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.pump_until(lambda: bool(first))
        self.assertEqual(first, [([],)])
        self.assertEqual(len(self.authority_seen), 1)
        self.collect.assert_called_once()

    def test_disconnected_caller_cancels_authorization_and_ignores_late_grant(self):
        self.hold_authorization = True
        self.request()
        self.pump_until(lambda: bool(self.delayed))
        self.client.close_sync(None)
        self.pump_until(lambda: bool(self.cancelled))
        self.assertEqual(self.cancelled, [self.authority_seen[0][-1]])
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.pump_until(lambda: self.application.pending is None)
        self.collect.assert_not_called()

    def write(self, address=ADDRESS, state="0F"):
        return self.request(method="SetPState", args=GLib.Variant("(ss)", (address, state)))

    def write_reply(self, *args):
        response = self.write(*args)
        self.pump_until(lambda: bool(response))
        return response[0]

    def test_authorized_write_uses_separate_interactive_action(self):
        row = (ADDRESS, ["07", "0f"], ("0f", "0f", "0f"), "AC", {"core": 862}, "ok")

        def change(address, state, caller_present):
            self.assertTrue(caller_present())
            return "confirmed", [row]

        self.change.side_effect = change
        self.assertEqual(self.write_reply(), ("confirmed", [row]))
        self.assertEqual(self.change.call_args.args[:2], (ADDRESS, "0f"))
        subject, action, details, flags, _ = self.authority_seen[0]
        self.assertEqual(subject, ("system-bus-name", {"name": self.client.get_unique_name()}))
        self.assertEqual((action, details, flags), (service.WRITE_ACTION, {}, 1))
        self.collect.assert_not_called()

    def test_read_grant_is_not_reused_for_write_and_missing_agent_fails_closed(self):
        self.assertEqual(self.reply(), ([],))
        for decision, error in (
            ((False, False, {}), "AccessDenied"),
            ((False, True, {}), "AuthenticationRequired"),
            ((True, True, {}), "AccessDenied"),
            ((False, False, {"polkit.dismissed": "true"}), "Cancelled"),
        ):
            with self.subTest(decision=decision):
                self.authorization = decision
                self.assertEqual(self.write_reply(), service.INTERFACE + ".Error." + error)
        self.change.assert_not_called()

    def test_write_authority_unavailable(self):
        self.authority.close_sync(None)
        self.assertEqual(self.write_reply(), service.INTERFACE + ".Error.AuthorityUnavailable")
        self.change.assert_not_called()

    def test_write_timeout_cancels_and_ignores_late_grant(self):
        self.hold_authorization = True
        with patch.object(service, "WRITE_AUTH_TIMEOUT_MS", 60):
            self.assertEqual(self.write_reply(), service.INTERFACE + ".Error.AuthorizationTimeout")
            self.pump_until(lambda: bool(self.cancelled))
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.change.assert_not_called()

    def test_invalid_write_syntax_does_not_reach_authority(self):
        for address, state in (("/tmp/pstate", "07"), (ADDRESS, "07\n"), (ADDRESS, "max")):
            self.assertEqual(self.write_reply(address, state), service.INTERFACE + ".Error.InvalidArgument")
        self.assertEqual(self.authority_seen, [])
        self.change.assert_not_called()

    def test_write_disconnect_cancels_pending_authorization(self):
        self.hold_authorization = True
        self.write()
        self.pump_until(lambda: bool(self.delayed))
        self.client.close_sync(None)
        self.pump_until(lambda: bool(self.cancelled))
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.pump_until(lambda: self.application.pending is None)
        self.change.assert_not_called()

    def test_read_and_write_rejected_during_write_and_idle_resumes_afterward(self):
        self.hold_authorization = True
        self.application.idle_ms = 25
        first = self.write()
        self.pump_until(lambda: bool(self.delayed))
        self.assertEqual(self.application.idle_source, 0)
        self.assertEqual(self.reply(), service.INTERFACE + ".Error.Busy")
        self.assertEqual(self.write_reply(), service.INTERFACE + ".Error.Busy")
        self.assertEqual(len(self.authority_seen), 1)
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.pump_until(lambda: bool(first))
        self.assertEqual(first, [("unavailable", [])])
        self.assertEqual(self.change.call_count, 1)
        self.pump_until(lambda: self.application.idle_source == 0)

    def test_write_rejected_during_read(self):
        self.hold_authorization = True
        first = self.request()
        self.pump_until(lambda: bool(self.delayed))
        self.assertEqual(self.write_reply(), service.INTERFACE + ".Error.Busy")
        self.delayed[0].return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))
        self.pump_until(lambda: bool(first))
        self.change.assert_not_called()

    def test_service_disconnect_exits_main_loop(self):
        self.server.close_sync(None)
        deadline = GLib.timeout_add(1000, self.loop.quit)
        self.loop.run()
        context = GLib.MainContext.default()
        self.assertIsNotNone(context.find_source_by_id(deadline), "closed signal did not stop loop")
        GLib.source_remove(deadline)
        self.collect.assert_not_called()

    def test_idle_summary_distinguishes_requests_from_idle_interval(self):
        with self.assertLogs("nouveau_power.privileged_service", level="DEBUG") as logs:
            self.reply()
            self.reply()
            self.application._stop_idle()
            self.application.idle_ms = 25
            self.application._arm_idle()
            self.pump_until(lambda: self.application.idle_source == 0)
        self.assertTrue(any("DEBUG" in line and "event=read_requested count=2" in line for line in logs.output))
        self.assertTrue(any("event=idle_expired" in line and "reads=2 writes=0" in line for line in logs.output))

    def test_idle_service_exits_without_collecting(self):
        self.application._stop_idle()
        self.application.idle_ms = 25
        self.application._arm_idle()
        deadline = GLib.timeout_add(1000, self.loop.quit)
        self.loop.run()
        self.assertEqual(self.application.idle_source, 0)
        GLib.source_remove(deadline)
        self.collect.assert_not_called()

    def test_duplicate_name_cannot_replace_or_queue(self):
        duplicate = service.SnapshotService(self.connect(), self.loop)
        self.addCleanup(duplicate.close)
        with self.assertRaises(RuntimeError):
            duplicate.start()
        self.assertEqual(self.reply(), ([],))

    def test_failed_collection_returns_sanitized_error(self):
        self.collect.side_effect = OSError("/private/test-path")
        self.assertEqual(self.reply(), service.INTERFACE + ".Error.Unavailable")


@unittest.skipUnless(Gio is not None, "requires Gio")
class SnapshotFixtureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.pci = root / "pci"
        self.device = self.pci / ADDRESS
        self.device.mkdir(parents=True)
        (self.device / "driver").symlink_to("../../drivers/nouveau")
        (self.device / "class").write_text("0x030000")
        self.debug = root / "debug"
        self.pstate = self.debug / ADDRESS / "pstate"
        self.pstate.parent.mkdir(parents=True)
        self.pstate.write_text(TABLE)

    def test_snapshot_reads_pstate_with_read_only_descriptor(self):
        open_pstate = service.open_pstate

        @contextmanager
        def verify_access(*args, **kwargs):
            with open_pstate(*args, **kwargs) as (fd, path):
                self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)
                yield fd, path

        with patch.object(service, "open_pstate", verify_access), patch(
            "nouveau_power.privileged_service.set_pstate", side_effect=AssertionError("unexpected write")
        ) as writer:
            rows = service.collect_snapshot(self.pci, self.debug)
        writer.assert_not_called()
        self.assertEqual(rows, [
            (ADDRESS, ["07", "0f"], ("0f", "0f", "07"), "AC", {"core": 862, "memory": 5016}, "ok")
        ])
        self.assertEqual(self.pstate.read_text(), TABLE)

    def test_disappearing_device_yields_unavailable_row(self):
        open_pstate = service.open_pstate

        def remove_after_discovery(*args):
            (self.device / "driver").unlink()
            self.pstate.unlink()
            return open_pstate(*args)

        with patch.object(service, "open_pstate", side_effect=remove_after_discovery):
            rows = service.collect_snapshot(self.pci, self.debug)
        self.assertEqual(rows, [(ADDRESS, [], ("", "", ""), "", {}, "unavailable")])

    def test_invalid_kernel_data_is_rejected(self):
        for data in ("garbage\n", TABLE.replace("862", "5000000000")):
            with self.subTest(data=data):
                self.pstate.write_text(data)
                rows = service.collect_snapshot(self.pci, self.debug)
                self.assertEqual(rows, [(ADDRESS, [], ("", "", ""), "", {}, "unsupported")])

    def test_device_count_is_bounded_before_debugfs_access(self):
        with patch.object(service, "MAX_DEVICES", 0), patch.object(service, "open_pstate") as opener:
            with self.assertRaises(ValueError):
                service.collect_snapshot(self.pci, self.debug)
        opener.assert_not_called()

    def change(self, state="0f", caller_present=lambda: True):
        return service.change_state(ADDRESS, state, caller_present,
                                    pci_devices=self.pci, debug_dri=self.debug)

    def test_fixture_write_uses_one_operation_and_reports_fresh_readback(self):
        initial = TABLE.replace(" AC *", " AC").replace(" DC\n", " DC *\n")
        for active, result in (("0f", "confirmed"), ("07", "unconfirmed")):
            with self.subTest(active=active):
                self.pstate.write_text(initial)

                def kernel_write(fd, payload):
                    self.assertEqual(payload, b"0f\n")
                    self.pstate.write_text(TABLE if active == "0f" else initial)
                    return len(payload)

                with patch("nouveau_power.write.os.write", side_effect=kernel_write) as write:
                    outcome, rows = self.change()
                write.assert_called_once()
                self.assertEqual((outcome, rows[0][2][0]), (result, active))

    def test_fixture_unavailable_readback_after_accepted_write(self):
        def kernel_write(fd, payload):
            self.pstate.rename(self.pstate.with_name("old"))
            self.pstate.write_text(TABLE)
            return len(payload)

        with patch("nouveau_power.write.os.write", side_effect=kernel_write) as write:
            self.assertEqual(self.change(), ("unavailable", []))
        write.assert_called_once()

    def test_fixture_caller_checked_after_fresh_validation(self):
        with patch("nouveau_power.write.os.write") as write:
            with self.assertRaises(service.CallerGone):
                self.change(caller_present=lambda: False)
        write.assert_not_called()

    def test_fixture_nonadvertised_and_unbound_targets_never_write(self):
        with patch("nouveau_power.write.os.write") as write:
            with self.assertRaisesRegex(service.OperationError, "InvalidState"):
                self.change("0b")
            driver = self.pci / ADDRESS / "driver"
            driver.unlink()
            driver.symlink_to("nvidia")
            with self.assertRaisesRegex(service.OperationError, "DeviceUnavailable"):
                self.change()
            driver.unlink()
            with self.assertRaisesRegex(service.OperationError, "DeviceUnavailable"):
                self.change()
        write.assert_not_called()

    def test_fixture_short_write_and_readonly_mount_are_reported(self):
        with patch("nouveau_power.write.os.write", return_value=1) as write:
            with self.assertRaisesRegex(service.OperationError, "WriteFailed"):
                self.change()
        write.assert_called_once()
        with patch("nouveau_power.privileged_service.set_pstate", side_effect=OSError(errno.EROFS, "fixture")):
            with self.assertRaisesRegex(service.OperationError, "WriteReadOnly"):
                self.change()

    def test_fixture_unbind_during_final_caller_check_never_writes(self):
        def caller_present():
            (self.device / "driver").unlink()
            return True

        with patch("nouveau_power.write.os.write") as write:
            with self.assertRaisesRegex(service.OperationError, "DeviceUnavailable"):
                self.change(caller_present=caller_present)
        write.assert_not_called()

    def test_fixture_symlink_and_disappearing_pstate_never_write(self):
        other = self.pstate.with_name("other")
        self.pstate.rename(other)
        with patch("nouveau_power.write.os.write") as write:
            with self.assertRaisesRegex(service.OperationError, "DeviceUnavailable"):
                self.change()
            self.pstate.symlink_to(other)
            with self.assertRaisesRegex(service.OperationError, "WriteFailed"):
                self.change()
        write.assert_not_called()
        self.assertEqual(other.read_text(), TABLE)

    def test_write_open_errors_log_errno_without_disclosing_exception_message(self):
        for number, name, result in ((errno.EROFS, "EROFS", "WriteReadOnly"),
                                     (errno.EACCES, "EACCES", "WritePermissionDenied")):
            with self.subTest(errno=name), patch.object(service, "set_pstate", side_effect=OSError(number, "private")):
                with self.assertLogs("nouveau_power.privileged_service", level="WARNING") as logs:
                    with self.assertRaisesRegex(service.OperationError, result):
                        self.change()
                self.assertIn(f"errno={name}", logs.output[0])
                self.assertNotIn("private", logs.output[0])
