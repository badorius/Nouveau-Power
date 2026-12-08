"""On-demand read-only Nouveau status service. The CLI does not import it."""

import logging
import os
import signal
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio, GLib

from .hardware import PCI_ADDRESS, discover, open_pstate
from .pstate import read_table

NAME = "io.github.badorius.NouveauPower"
INTERFACE = NAME + "1"
OBJECT = "/io/github/badorius/NouveauPower"
READ_ACTION = "io.github.badorius.nouveaupower.read-status"
SNAPSHOT = "a(sas(sss)sa{su}s)"
INTERFACE_XML = f"""<node>
  <interface name="{INTERFACE}">
    <method name="GetSnapshot">
      <arg name="devices" type="{SNAPSHOT}" direction="out"/>
    </method>
  </interface>
</node>"""

BUS = "org.freedesktop.DBus"
AUTHORITY = "org.freedesktop.PolicyKit1"
AUTHORITY_OBJECT = "/org/freedesktop/PolicyKit1/Authority"
AUTHORITY_INTERFACE = AUTHORITY + ".Authority"
NO_AUTO_START = Gio.DBusCallFlags.NO_AUTO_START
CALL_TIMEOUT_MS = 3000
MAX_DEVICES = 32
MAX_CLOCKS = 32


def collect_snapshot(
    pci_devices=Path("/sys/bus/pci/devices"),
    debug_dri=Path("/sys/kernel/debug/dri"),
):
    """Build bounded device rows using read-only descriptors."""
    devices = discover(pci_devices)
    if len(devices) > MAX_DEVICES:
        raise ValueError("too many Nouveau devices")
    rows = []
    for device in devices:
        if not PCI_ADDRESS.fullmatch(device.name):
            raise ValueError("invalid discovered PCI address")
        try:
            with open_pstate(device, debug_dri) as (fd, _):
                table = read_table(fd)
            if len(table.actual) > MAX_CLOCKS or any(
                len(clock) > 32 or not 0 <= mhz <= 0xFFFFFFFF
                for clock, mhz in table.actual.items()
            ):
                raise ValueError("invalid clock data for snapshot")
            selections = (
                table.active or "",
                table.selected.get("AC", ""),
                table.selected.get("DC", ""),
            )
            rows.append((device.name, list(table.states), selections, table.power, table.actual, "ok"))
        except OSError:
            rows.append((device.name, [], ("", "", ""), "", {}, "unavailable"))
        except ValueError:
            rows.append((device.name, [], ("", "", ""), "", {}, "unsupported"))
    return rows


@dataclass
class PendingRead:
    invocation: Gio.DBusMethodInvocation
    cancellation_id: str
    watch: int = 0
    connected: bool = True
    authorizing: bool = True


class SnapshotService:
    def __init__(self, connection, loop, *, collect=collect_snapshot, idle_ms=30_000):
        self.connection = connection
        self.loop = loop
        self.collect = collect
        self.idle_ms = idle_ms
        self.idle_source = 0
        self.pending = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.node = Gio.DBusNodeInfo.new_for_xml(INTERFACE_XML)
        self.registration = connection.register_object(
            OBJECT, self.node.interfaces[0], self._get_snapshot, None, None
        )
        self.closed_signal = connection.connect("closed", lambda *_: loop.quit())

    def start(self):
        if not self.registration:
            raise RuntimeError("could not register snapshot interface")
        result = self.connection.call_sync(
            BUS, "/org/freedesktop/DBus", BUS, "RequestName",
            GLib.Variant("(su)", (NAME, 4)), GLib.VariantType.new("(u)"),
            NO_AUTO_START, CALL_TIMEOUT_MS, None,
        )
        if result.unpack() != (1,):  # Primary owner, without queuing.
            raise RuntimeError("snapshot service name is already owned")
        self._arm_idle()

    def _arm_idle(self):
        self.idle_source = GLib.timeout_add(self.idle_ms, self._idle)

    def _idle(self):
        self.idle_source = 0
        self.loop.quit()
        return GLib.SOURCE_REMOVE

    def _stop_idle(self):
        if self.idle_source:
            GLib.source_remove(self.idle_source)
            self.idle_source = 0

    @staticmethod
    def _error(invocation, code, message):
        invocation.return_dbus_error(INTERFACE + ".Error." + code, message)

    def _get_snapshot(self, connection, sender, path, interface, method, parameters, invocation):
        sender = invocation.get_sender()
        if not sender or not Gio.dbus_is_unique_name(sender):
            self._error(invocation, "AccessDenied", "System bus sender is unavailable")
            return
        if self.pending is not None:
            self._error(invocation, "Busy", "A snapshot request is already in progress")
            return
        self._stop_idle()
        pending = PendingRead(invocation, uuid.uuid4().hex)
        self.pending = pending
        pending.watch = Gio.bus_watch_name_on_connection(
            connection, sender, Gio.BusNameWatcherFlags.NONE, None,
            lambda *_: self._caller_gone(pending),
        )
        connection.call(
            AUTHORITY, AUTHORITY_OBJECT, AUTHORITY_INTERFACE, "CheckAuthorization",
            GLib.Variant("((sa{sv})sa{ss}us)", (
                ("system-bus-name", {"name": GLib.Variant("s", sender)}),
                READ_ACTION, {}, 0, pending.cancellation_id,
            )),
            GLib.VariantType.new("((bba{ss}))"), NO_AUTO_START, CALL_TIMEOUT_MS,
            None, self._authorized, pending,
        )

    def _caller_gone(self, pending):
        if self.pending is pending and pending.connected:
            pending.connected = False
            if pending.authorizing:
                self._cancel_authorization(pending)

    def _cancel_authorization(self, pending):
        if not self.connection.is_closed():
            self.connection.call(
                AUTHORITY, AUTHORITY_OBJECT, AUTHORITY_INTERFACE, "CancelCheckAuthorization",
                GLib.Variant("(s)", (pending.cancellation_id,)),
                None, NO_AUTO_START, CALL_TIMEOUT_MS, None, None, None,
            )

    def _authorized(self, connection, result, pending):
        if self.pending is not pending:
            return
        pending.authorizing = False
        try:
            ((authorized, challenge, details),) = connection.call_finish(result).unpack()
        except GLib.Error:
            self._cancel_authorization(pending)
            authorized, challenge, details = False, False, {}
        if pending.connected and authorized and not challenge and "polkit.dismissed" not in details:
            future = self.executor.submit(self._collect_for_caller, pending, pending.invocation.get_sender())
            future.add_done_callback(lambda completed: GLib.idle_add(self._reply, pending, completed))
            return
        if pending.connected:
            self._error(pending.invocation, "AccessDenied", "Snapshot authorization was not granted")
        self._finish(pending)

    def _collect_for_caller(self, pending, sender):
        if not pending.connected:
            return None
        try:
            owner = self.connection.call_sync(
                BUS, "/org/freedesktop/DBus", BUS, "NameHasOwner",
                GLib.Variant("(s)", (sender,)), GLib.VariantType.new("(b)"),
                NO_AUTO_START, CALL_TIMEOUT_MS, None,
            )
        except GLib.Error:
            return None
        if not pending.connected or owner.unpack() != (True,):
            return None
        return self.collect()

    def _reply(self, pending, future):
        if self.pending is not pending:
            return GLib.SOURCE_REMOVE
        if pending.connected:
            try:
                rows = future.result()
                if rows is None:
                    self._error(pending.invocation, "AccessDenied", "Caller connection is no longer available")
                else:
                    pending.invocation.return_value(GLib.Variant(f"({SNAPSHOT})", (rows,)))
            except Exception:
                self._error(pending.invocation, "Unavailable", "Could not collect Nouveau status")
        self._finish(pending)
        return GLib.SOURCE_REMOVE

    def _finish(self, pending):
        Gio.bus_unwatch_name(pending.watch)
        self.pending = None
        self._arm_idle()

    def close(self):
        self._stop_idle()
        if self.pending is not None:
            pending = self.pending
            self.pending = None
            Gio.bus_unwatch_name(pending.watch)
            if pending.authorizing:
                self._cancel_authorization(pending)
        if self.registration:
            self.connection.unregister_object(self.registration)
        self.connection.disconnect(self.closed_signal)
        self.executor.shutdown(wait=False, cancel_futures=True)


def main():
    if os.geteuid() != 0 or not (sys.flags.isolated and sys.flags.no_site):
        logging.error("Nouveau status service requires isolated execution by the system service manager")
        return 1
    try:
        # The packaged Arch service uses the fixed system socket, never a caller's bus address.
        connection = Gio.DBusConnection.new_for_address_sync(
            "unix:path=/run/dbus/system_bus_socket",
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None,
        )
        connection.set_exit_on_close(False)
        loop = GLib.MainLoop()
        service = SnapshotService(connection, loop)
        try:
            service.start()
            for signum in (signal.SIGTERM, signal.SIGINT):
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, loop.quit)
            loop.run()
        finally:
            service.close()
            if not connection.is_closed():
                connection.close_sync(None)
    except (GLib.Error, RuntimeError) as error:
        logging.error("Could not run Nouveau status service: %s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
