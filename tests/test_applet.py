"""Tray protocol tests on a private broker with a simulated host and GPU."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from nouveau_power import applet
from nouveau_power.tray_menu import Menu, validate_snapshot

try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = None

PCI = "0000:01:00.0"
SECOND = "0000:02:00.0"
ROW = (PCI, ["07", "0e"], ("07", "0e", "07"), "AC", {"core": 405, "memory": 837}, "ok")


class MenuTests(unittest.TestCase):
    def test_dynamic_states_information_and_stable_ids(self):
        menu = Menu()
        devices = validate_snapshot([ROW])
        self.assertTrue(menu.update(devices, {PCI: ("Test GPU", [("temp1", 43)])}))
        labels = {props["label"]: (item, props) for item, (props, _) in menu.items.items()}
        for label in ("Test GPU · " + PCI, "P-State 07 — Active", "P-State 0e",
                      "GPU clock: 405 MHz", "AC selection: 0e", "DC selection: 07",
                      "Memory clock: 837 MHz", "Temperature: 43 °C"):
            self.assertFalse(labels[label][1]["enabled"])
        old = labels["P-State 0e"][0]
        self.assertIsNone(menu.action(old, "clicked"))
        self.assertFalse(menu.update(devices, {PCI: ("Test GPU", [("temp1", 43)])}))
        menu.update({}, {})
        self.assertNotIn(old, menu.items)
        self.assertIn("No compatible Nouveau GPU", [props["label"] for props, _ in menu.items.values()])
        menu.update(devices, {})
        self.assertNotEqual(menu.ids[PCI, "state", "0e"], old)

    def test_multi_gpu_unknown_and_unavailable(self):
        menu = Menu()
        unknown = (SECOND, ["12"], ("", "", ""), "--", {"core": 250}, "ok")
        menu.update(validate_snapshot([ROW, unknown]), {PCI: ("", [("temp1", 42)])})
        first = menu.ids[PCI, "title"]
        second = menu.ids[SECOND, "title"]
        for item, expected, absent in ((first, "Temperature: 42 °C", "P-State 12"),
                                       (second, "Temperature: Unavailable", "P-State 0e")):
            props, children = menu.items[item]
            labels = [menu.items[child][0]["label"] for child in children]
            self.assertEqual(props["children-display"], "submenu")
            self.assertIn(expected, labels)
            self.assertNotIn(absent, labels)
        self.assertIn("Active P-State: Unknown", [menu.items[c][0]["label"] for c in menu.items[second][1]])

    def test_invalid_snapshots(self):
        for rows in ([ROW, ROW], [("bad", *ROW[1:])],
                     [(PCI, ["07"], ("12", "", ""), "AC", {"core": 405}, "ok")],
                     [(PCI, [], ("", "", ""), "AC", {}, "unavailable")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                validate_snapshot(rows)


@unittest.skipUnless(Gio is not None and shutil.which("dbus-daemon"), "requires Gio and dbus-daemon")
class PrivateTrayTests(unittest.TestCase):
    def setUp(self):
        applet._load_gio()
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
        self.client = self.connect()
        self.system = self.connect()
        self.app_bus = self.connect()
        self.calls = []
        self.writes = []
        self.write_result = ("unavailable", [])
        self.rows = [ROW]
        self.error = ""
        self.held = []
        self.hold = False
        self.service_node = applet._interface(applet.SERVICE_INTERFACE, {}, {
            "GetSnapshot": ((), (applet.SNAPSHOT[1:-1],)),
            "SetPState": (("s", "s"), ("s", applet.SNAPSHOT[1:-1])),
        }, {})
        self.mock_registration = self.system.register_object(
            applet.SERVICE_PATH, self.service_node.interfaces[0], self.snapshot, None, None
        )
        self.name(self.system, applet.SERVICE)
        self.app = applet.Applet(
            self.app_bus, self.loop, read_local=lambda: {PCI: ("Test GPU", [("temp1", 43)])},
            open_system=lambda token, callback: GLib.idle_add(callback, self.app_bus),
        )
        self.addCleanup(self.app.stop)

    def stop_broker(self):
        self.broker.terminate()
        self.broker.wait(timeout=5)
        self.broker.stdout.close()

    def connect(self):
        bus = Gio.DBusConnection.new_for_address_sync(
            self.address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None,
        )
        bus.set_exit_on_close(False)
        self.addCleanup(lambda: None if bus.is_closed() else bus.close_sync(None))
        return bus

    def name(self, bus, name):
        reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "RequestName", GLib.Variant("(su)", (name, 4)), None,
                              Gio.DBusCallFlags.NONE, 1000, None)
        self.assertEqual(reply.unpack(), (1,))

    def snapshot(self, connection, sender, path, interface, method, parameters, invocation):
        self.calls.append(method)
        if method == "SetPState":
            self.writes.append(parameters.unpack())
        if self.hold:
            self.held.append(invocation)
        elif self.error:
            invocation.return_dbus_error(applet.SERVICE_INTERFACE + ".Error." + self.error, "mock")
        elif method == "SetPState":
            invocation.return_value(GLib.Variant(applet.WRITE_REPLY, self.write_result))
        else:
            invocation.return_value(GLib.Variant(applet.SNAPSHOT, (self.rows,)))

    def watcher(self):
        host = self.connect()
        registrations = []
        node = applet._interface(applet.WATCHER, {}, {"RegisterStatusNotifierItem": (("s",), ())}, {})

        def register(connection, sender, path, interface, method, parameters, invocation):
            registrations.append(parameters.unpack()[0])
            invocation.return_value(None)

        host.register_object("/StatusNotifierWatcher", node.interfaces[0], register, None, None)
        self.name(host, applet.WATCHER)
        return host, registrations

    def pump(self, ready):
        deadline = time.monotonic() + 3
        while not ready() and time.monotonic() < deadline:
            if not GLib.MainContext.default().iteration(False):
                time.sleep(.001)
        self.assertTrue(ready())

    def start(self):
        host, registrations = self.watcher()
        self.app.start()
        self.pump(lambda: registrations and self.app.verified)
        self.assertEqual(registrations, [applet.NAME])
        return host

    def query(self, path, interface, method, args):
        results = []

        def done(connection, result, _data):
            try:
                results.append(connection.call_finish(result).unpack())
            except GLib.Error as error:
                results.append(Gio.DBusError.get_remote_error(error))

        self.client.call(applet.NAME, path, interface, method, args,
                         None, Gio.DBusCallFlags.NONE, 2000, None, done, None)
        self.pump(lambda: results)
        return results[0]

    def click(self, item, event="clicked"):
        return self.query(applet.MENU_PATH, applet.MENU, "Event",
                          GLib.Variant("(isvu)", (item, event, GLib.Variant("s", ""), 0)))

    def test_registration_properties_layout_and_watcher_restart(self):
        host = self.start()
        props, = self.query(applet.ITEM_PATH, "org.freedesktop.DBus.Properties", "GetAll",
                            GLib.Variant("(s)", (applet.ITEM,)))
        self.assertEqual(props["Menu"], applet.MENU_PATH)
        self.assertEqual(len(props["IconPixmap"][0][2]), 16 * 16 * 4)
        self.assertIn("07", props["ToolTip"][3])
        revision, layout = self.query(applet.MENU_PATH, applet.MENU, "GetLayout",
                                      GLib.Variant("(iias)", (0, -1, ["label", "enabled"])))
        self.assertEqual(revision, self.app.menu.revision)
        self.assertIn("P-State 07 — Active", repr(layout))
        host.close_sync(None)
        self.pump(lambda: self.app.watcher is None)
        _, registrations = self.watcher()
        self.pump(lambda: registrations)
        self.assertEqual(registrations, [applet.NAME])
        self.assertEqual(len(self.calls), 1)

    def test_no_watcher_and_clean_shutdown(self):
        with patch.object(applet, "NO_HOST_MS", 25):
            self.app.start()
            self.pump(lambda: self.app.closed)
        self.assertEqual(self.app.host_source, 0)
        self.assertTrue(self.app.closed)

    def test_manual_refresh_debounces_and_emits_layout_update(self):
        self.start()
        updates = []
        subscription = self.client.signal_subscribe(None, applet.MENU, "LayoutUpdated", applet.MENU_PATH,
                                                    None, Gio.DBusSignalFlags.NONE,
                                                    lambda *args: updates.append(args[5].unpack()))
        self.addCleanup(self.client.signal_unsubscribe, subscription)
        refresh = self.app.menu.ids["refresh"]
        self.assertEqual(self.click(refresh), ())
        self.assertEqual(len(self.calls), 1)
        self.app.last_request = float("-inf")
        self.hold = True
        self.click(refresh)
        self.pump(lambda: self.held)
        self.click(refresh)
        self.assertEqual(len(self.calls), 2)
        self.held[0].return_value(GLib.Variant(applet.SNAPSHOT, ([],)))
        self.pump(lambda: updates)
        self.assertIsNone(self.app.request)
        self.assertEqual(self.app.devices, {})
        stale = 99999
        self.assertEqual(self.click(stale), "org.freedesktop.DBus.Error.InvalidArgs")
        self.assertEqual(self.click(self.app.menu.ids["quit"], "hovered"), ())
        self.assertFalse(self.app.closed)
        self.click(self.app.menu.ids["quit"])
        self.pump(lambda: self.app.closed)

    def test_menu_open_refreshes_once_and_unknown_items_are_rejected(self):
        self.start()
        self.app.last_request = float("-inf")
        result = self.query(applet.MENU_PATH, applet.MENU, "AboutToShow", GLib.Variant("(i)", (0,)))
        self.assertEqual(result, (False,))
        self.pump(lambda: len(self.calls) == 2 and self.app.request is None)
        result = self.query(applet.MENU_PATH, applet.MENU, "AboutToShowGroup",
                            GLib.Variant("(ai)", ([0, 99999],)))
        self.assertEqual(result, ([], [99999]))
        self.assertEqual(len(self.calls), 2)

    def test_initial_bus_unavailable_does_not_schedule_retries(self):
        self.app.open_system = lambda token, callback: GLib.idle_add(callback, None)
        self.watcher()
        self.app.start()
        self.pump(lambda: self.app.error == "Status service unavailable")
        self.assertFalse(self.app.verified)
        self.assertIsNone(self.app.request)
        self.assertEqual(self.calls, [])

    def test_error_and_malformed_replies_preserve_stale_snapshot(self):
        self.start()
        for error, text in (("AccessDenied", "denied"), ("Busy", "busy"), ("", "Invalid")):
            self.error = error
            self.rows = [("invalid", *ROW[1:])]
            self.app.last_request = float("-inf")
            self.app.refresh()
            self.pump(lambda: self.app.request is None)
            self.assertIn(PCI, self.app.devices)
            self.assertIn("Stale", self.app._tooltip())
            self.assertIn(text, self.app.error)
        self.system.close_sync(None)
        self.app.last_request = float("-inf")
        self.app.refresh()
        self.pump(lambda: self.app.request is None)
        self.assertEqual(self.app.error, "Status service unavailable")

    def test_session_disconnect_exits(self):
        self.start()
        self.app_bus.close_sync(None)
        self.pump(lambda: self.app.closed)

    def test_radio_write_is_asynchronous_and_uses_verified_readback(self):
        second = (SECOND, *ROW[1:])
        self.rows.append(second)
        self.start()
        self.hold = True
        old = self.app.menu.ids[SECOND, "state", "0e"]
        active = self.app.menu.ids[SECOND, "state", "07"]
        self.assertEqual(self.click(active), ())
        self.assertEqual(self.writes, [])
        toggle, = self.query(applet.MENU_PATH, applet.MENU, "GetProperty",
                             GLib.Variant("(is)", (active, "toggle-state")))
        self.assertEqual(toggle, 1)
        self.assertEqual(self.click(old), ())
        self.pump(lambda: bool(self.held))
        self.assertEqual(self.writes, [(SECOND, "0e")])
        self.assertIn("awaiting authorization", self.app._tooltip())
        self.assertEqual(self.app.devices[SECOND].selection[0], "07")
        self.assertFalse(self.app.menu.items[self.app.menu.ids["refresh"]][0]["enabled"])
        target = self.app.menu.ids[PCI, "state", "0e"]
        self.click(target)
        self.assertEqual(len(self.writes), 1)
        observed = (SECOND, ROW[1], ("0e", "0e", "0e"), *ROW[3:])
        self.held[0].return_value(GLib.Variant(applet.WRITE_REPLY, ("confirmed", [observed])))
        self.pump(lambda: self.app.request is None)
        self.assertEqual(self.app.devices[SECOND].selection[0], "0e")
        self.assertEqual(self.app.devices[PCI].selection[0], "07")
        self.assertEqual(self.click(old), "org.freedesktop.DBus.Error.InvalidArgs")
        self.assertIn("verified as active", self.app._tooltip())

    def select_during_refresh(self):
        """Click 0e while the refresh started by opening the menu is still pending."""
        self.start()
        self.hold = True
        self.app.last_request = float("-inf")
        self.query(applet.MENU_PATH, applet.MENU, "AboutToShow", GLib.Variant("(i)", (0,)))
        self.pump(lambda: bool(self.held))
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.assertEqual(self.writes, [])
        self.hold = False

    def test_selection_during_refresh_is_sent_after_the_snapshot(self):
        self.select_during_refresh()
        self.held[0].return_value(GLib.Variant(applet.SNAPSHOT, ([ROW],)))
        self.pump(lambda: self.writes and self.app.request is None)
        self.assertEqual(self.writes, [(PCI, "0e")])

    def test_selection_during_refresh_is_dropped_when_no_longer_valid(self):
        self.select_during_refresh()
        self.held[0].return_value(GLib.Variant(applet.SNAPSHOT, ([(PCI, ["07"], ("07",) * 3, *ROW[3:])],)))
        self.pump(lambda: self.app.request is None)
        self.assertEqual(self.writes, [])
        self.assertIsNone(self.app.queued)

    def test_selection_during_failed_refresh_is_dropped(self):
        self.select_during_refresh()
        self.held[0].return_dbus_error(applet.SERVICE_INTERFACE + ".Error.Busy", "mock")
        self.pump(lambda: self.app.request is None)
        self.assertTrue(self.app.stale)
        self.assertEqual(self.writes, [])
        self.assertIsNone(self.app.queued)

    def test_unavailable_readback_keeps_stale_snapshot_and_disables_selection(self):
        self.start()
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.pump(lambda: self.app.request is None)
        self.assertTrue(self.app.stale)
        self.assertEqual(self.app.devices[PCI].selection[0], "07")
        self.assertIn("Write accepted", self.app._tooltip())
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.assertEqual(self.writes, [(PCI, "0e")])

    def test_write_denial_preserves_verified_state_and_does_not_retry(self):
        self.start()
        self.error = "Cancelled"
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.pump(lambda: self.app.request is None)
        self.assertFalse(self.app.stale)
        self.assertEqual(self.app.devices[PCI].selection[0], "07")
        self.assertEqual(self.writes, [(PCI, "0e")])
        self.assertIn("cancelled", self.app._tooltip())

    def test_write_access_errors_show_specific_feedback(self):
        self.start()
        self.error = "WriteReadOnly"
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.pump(lambda: self.app.request is None)
        self.assertIn("pstate-access.py enable", self.app.notice)
        self.assertFalse(self.app.stale)

        self.error = "WritePermissionDenied"
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.pump(lambda: self.app.request is None)
        self.assertIn("kernel denied write access", self.app.error)
        self.assertTrue(self.app.stale)

    def test_quit_cancels_pending_client_request(self):
        self.start()
        self.hold = True
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.pump(lambda: bool(self.held))
        request = self.app.request
        self.click(self.app.menu.ids["quit"])
        self.pump(lambda: self.app.closed)
        self.assertTrue(request.is_cancelled())
        self.held[0].return_value(GLib.Variant(applet.WRITE_REPLY, ("unavailable", [])))
        self.assertEqual(self.writes, [(PCI, "0e")])

    def test_tray_to_privileged_service_with_private_authority(self):
        from nouveau_power import privileged_service as service
        from test_privileged_service import AUTHORITY_XML

        self.system.unregister_object(self.mock_registration)
        self.system.call_sync(service.BUS, "/org/freedesktop/DBus", service.BUS, "ReleaseName",
                              GLib.Variant("(s)", (service.NAME,)), None,
                              Gio.DBusCallFlags.NONE, 1000, None)
        authority = self.connect()
        checks = []
        writes = []
        node = Gio.DBusNodeInfo.new_for_xml(AUTHORITY_XML)

        def authorize(connection, sender, path, interface, method, parameters, invocation):
            checks.append(parameters.unpack())
            invocation.return_value(GLib.Variant("((bba{ss}))", ((True, False, {}),)))

        def change(address, state, caller_present):
            self.assertTrue(caller_present())
            writes.append((address, state))
            observed = (address, ROW[1], (state, state, state), *ROW[3:])
            return "confirmed", [observed]

        authority.register_object(service.AUTHORITY_OBJECT, node.interfaces[0], authorize, None, None)
        self.name(authority, service.AUTHORITY)
        application = service.SnapshotService(self.system, self.loop, collect=lambda: [ROW], change=change)
        self.addCleanup(application.close)
        application.start()
        self.start()
        self.click(self.app.menu.ids[PCI, "state", "0e"])
        self.pump(lambda: self.app.request is None)
        self.assertEqual(self.app.devices[PCI].selection[0], "0e")
        self.assertEqual(writes, [(PCI, "0e")])
        self.assertEqual([(check[1], check[3]) for check in checks],
                         [(service.READ_ACTION, 0), (service.WRITE_ACTION, 1)])
