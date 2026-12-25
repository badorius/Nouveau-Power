"""On-demand Nouveau GPU service. The CLI does not import it."""

import errno
import logging
import os
import signal
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio, GLib

from .hardware import PCI_ADDRESS, discover, open_pstate
from .pstate import STATE, read_table
from .write import CallerGone, StateNotAdvertised, set_pstate

NAME = "io.github.badorius.NouveauPower"
INTERFACE = NAME + "1"
OBJECT = "/io/github/badorius/NouveauPower"
READ_ACTION = "io.github.badorius.nouveaupower.read-status"
WRITE_ACTION = "io.github.badorius.nouveaupower.set-pstate"
SNAPSHOT = "a(sas(sss)sa{su}s)"
INTERFACE_XML = f"""<node>
  <interface name="{INTERFACE}">
    <method name="GetSnapshot">
      <arg name="devices" type="{SNAPSHOT}" direction="out"/>
    </method>
    <method name="SetPState">
      <arg name="pci_address" type="s" direction="in"/>
      <arg name="state" type="s" direction="in"/>
      <arg name="outcome" type="s" direction="out"/>
      <arg name="device" type="{SNAPSHOT}" direction="out"/>
    </method>
  </interface>
</node>"""

BUS = "org.freedesktop.DBus"
AUTHORITY = "org.freedesktop.PolicyKit1"
AUTHORITY_OBJECT = "/org/freedesktop/PolicyKit1/Authority"
AUTHORITY_INTERFACE = AUTHORITY + ".Authority"
NO_AUTO_START = Gio.DBusCallFlags.NO_AUTO_START
CALL_TIMEOUT_MS = 3000
WRITE_AUTH_TIMEOUT_MS = 120_000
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
            rows.append(snapshot_row(device.name, table))
        except OSError:
            rows.append((device.name, [], ("", "", ""), "", {}, "unavailable"))
        except ValueError:
            rows.append((device.name, [], ("", "", ""), "", {}, "unsupported"))
    return rows


def snapshot_row(address, table):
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
    return address, list(table.states), selections, table.power, table.actual, "ok"


LOGGER = logging.getLogger(__name__)


def log_error(event, error, target=None):
    number = getattr(error, "errno", None)
    LOGGER.warning("event=%s gpu=%s state=%s exception=%s errno=%s",
                   event, *(target or ("-", "-")), type(error).__name__,
                   errno.errorcode.get(number, number) if number is not None else "-")


class OperationError(Exception):
    pass


def change_state(address, state, caller_present, *,
                 pci_devices=Path("/sys/bus/pci/devices"),
                 debug_dri=Path("/sys/kernel/debug/dri")):
    try:
        device = next((device for device in discover(pci_devices) if device.name == address), None)
        if device is None:
            raise OperationError("DeviceUnavailable", "The selected Nouveau GPU is unavailable")
        table = set_pstate(device, debug_dri, state, caller_present=caller_present)
    except StateNotAdvertised:
        raise OperationError("InvalidState", "The GPU no longer advertises this P-State") from None
    except (FileNotFoundError, ValueError) as error:
        log_error("write_target_unavailable", error, (address, state))
        raise OperationError("DeviceUnavailable", "The selected Nouveau interface is unavailable") from None
    except OSError as error:
        log_error("write_failed", error, (address, state))
        if error.errno == errno.EROFS:
            raise OperationError("WriteReadOnly", "The Nouveau interface is mounted read-only") from None
        if error.errno in (errno.EACCES, errno.EPERM):
            raise OperationError("WritePermissionDenied", "The kernel denied write access to the Nouveau interface") from None
        raise OperationError("WriteFailed", "The Nouveau write failed or was incomplete") from None

    if table is not None:
        try:
            row = snapshot_row(address, table)
        except ValueError:
            pass
        else:
            return ("confirmed" if table.active == state else "unconfirmed"), [row]
    return "unavailable", []


@dataclass
class PendingOperation:
    invocation: Gio.DBusMethodInvocation
    cancellation_id: str
    target: tuple[str, str] | None = None
    watch: int = 0
    connected: bool = True
    authorizing: bool = True


class SnapshotService:
    def __init__(self, connection, loop, *, collect=collect_snapshot, change=change_state, idle_ms=30_000):
        self.connection = connection
        self.loop = loop
        self.collect = collect
        self.change = change
        self.idle_ms = idle_ms
        self.idle_source = 0
        self.pending = None
        self.reads = 0
        self.writes = 0
        self.started_at = time.monotonic()
        self.idle_since = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.node = Gio.DBusNodeInfo.new_for_xml(INTERFACE_XML)
        self.registration = connection.register_object(
            OBJECT, self.node.interfaces[0], self._request, None, None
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
        LOGGER.info("event=service_started idle_timeout_ms=%d", self.idle_ms)
        self._arm_idle()

    def _arm_idle(self):
        self.idle_since = time.monotonic()
        self.idle_source = GLib.timeout_add(self.idle_ms, self._idle)

    def _idle(self):
        self.idle_source = 0
        LOGGER.info("event=idle_expired idle_ms=%d reads=%d writes=%d",
                    round((time.monotonic() - self.idle_since) * 1000), self.reads, self.writes)
        self.loop.quit()
        return GLib.SOURCE_REMOVE

    def _stop_idle(self):
        if self.idle_source:
            GLib.source_remove(self.idle_source)
            self.idle_source = 0

    @staticmethod
    def _error(invocation, code, message):
        invocation.return_dbus_error(INTERFACE + ".Error." + code, message)

    def _request(self, connection, sender, path, interface, method, parameters, invocation):
        sender = invocation.get_sender()
        if not sender or not Gio.dbus_is_unique_name(sender):
            self._error(invocation, "AccessDenied", "System bus sender is unavailable")
            return
        target = None
        if method == "SetPState":
            address, state = parameters.unpack()
            if not PCI_ADDRESS.fullmatch(address) or not STATE.fullmatch(state):
                self._error(invocation, "InvalidArgument", "Expected a full PCI address and a two-digit P-State")
                return
            target = address, state.lower()
            LOGGER.info("event=write_requested gpu=%s state=%s", *target)
        if self.pending is not None:
            if target:
                LOGGER.info("event=write_rejected gpu=%s state=%s result=Busy", *target)
            self._error(invocation, "Busy", "A GPU operation is already in progress")
            return
        if target:
            self.writes += 1
            LOGGER.info("event=write_authorization_started gpu=%s state=%s", *target)
        else:
            self.reads += 1
            LOGGER.debug("event=read_requested count=%d", self.reads)
        self._stop_idle()
        pending = PendingOperation(invocation, uuid.uuid4().hex, target)
        self.pending = pending
        pending.watch = Gio.bus_watch_name_on_connection(
            connection, sender, Gio.BusNameWatcherFlags.NONE, None,
            lambda *_: self._caller_gone(pending),
        )
        connection.call(
            AUTHORITY, AUTHORITY_OBJECT, AUTHORITY_INTERFACE, "CheckAuthorization",
            GLib.Variant("((sa{sv})sa{ss}us)", (
                ("system-bus-name", {"name": GLib.Variant("s", sender)}),
                WRITE_ACTION if target else READ_ACTION, {}, int(target is not None), pending.cancellation_id,
            )),
            GLib.VariantType.new("((bba{ss}))"), NO_AUTO_START,
            WRITE_AUTH_TIMEOUT_MS if target else CALL_TIMEOUT_MS,
            None, self._authorized, pending,
        )

    def _caller_gone(self, pending):
        if self.pending is pending and pending.connected:
            pending.connected = False
            if pending.target:
                LOGGER.info("event=caller_disconnected gpu=%s state=%s authorizing=%s",
                            *pending.target, pending.authorizing)
                if pending.authorizing:
                    LOGGER.info("event=write_authorization gpu=%s state=%s result=cancelled reason=disconnect",
                                *pending.target)
            else:
                LOGGER.debug("event=read_caller_disconnected")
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
        failure = ("AccessDenied", "Authorization was not granted" if pending.target
                   else "Snapshot authorization was not granted")
        try:
            ((authorized, challenge, details),) = connection.call_finish(result).unpack()
        except GLib.Error as error:
            self._cancel_authorization(pending)
            authorized, challenge, details = False, False, {}
            if pending.target:
                log_error("write_authority_error", error, pending.target)
                remote = Gio.DBusError.get_remote_error(error)
                if remote == AUTHORITY + ".Error.Cancelled":
                    failure = ("Cancelled", "Authentication was cancelled")
                elif error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
                    failure = ("AuthorizationTimeout", "Authentication timed out")
                else:
                    failure = ("AuthorityUnavailable", "The authorization authority could not complete the request")
        if pending.target:
            if "polkit.dismissed" in details:
                failure = ("Cancelled", "Authentication was cancelled")
            elif challenge and not authorized:
                failure = ("AuthenticationRequired", "Authentication was not completed. Check the session authentication agent.")
        if pending.connected and authorized and not challenge and "polkit.dismissed" not in details:
            if pending.target:
                LOGGER.info("event=write_authorization gpu=%s state=%s result=granted", *pending.target)
            future = self.executor.submit(self._collect_for_caller, pending, pending.invocation.get_sender())
            future.add_done_callback(lambda completed: GLib.idle_add(self._reply, pending, completed))
            return
        if pending.connected:
            if pending.target:
                decision = "cancelled" if failure[0] == "Cancelled" else "denied"
                LOGGER.info("event=write_authorization gpu=%s state=%s result=%s reason=%s",
                            *pending.target, decision, failure[0])
            self._error(pending.invocation, *failure)
        self._finish(pending)

    def _collect_for_caller(self, pending, sender):
        if not self._caller_present(pending, sender):
            return None
        if pending.target:
            return self.change(*pending.target, lambda: self._caller_present(pending, sender))
        return self.collect()

    def _caller_present(self, pending, sender):
        if not pending.connected or self.connection.is_closed():
            return False
        try:
            owner = self.connection.call_sync(
                BUS, "/org/freedesktop/DBus", BUS, "NameHasOwner",
                GLib.Variant("(s)", (sender,)), GLib.VariantType.new("(b)"),
                NO_AUTO_START, CALL_TIMEOUT_MS, None,
            )
        except GLib.Error:
            return False
        return pending.connected and owner.unpack() == (True,)

    def _reply(self, pending, future):
        if self.pending is not pending:
            return GLib.SOURCE_REMOVE
        try:
            rows = future.result()
            if rows is None:
                if pending.target:
                    LOGGER.info("event=write_aborted gpu=%s state=%s reason=caller_unavailable", *pending.target)
                if pending.connected:
                    self._error(pending.invocation, "AccessDenied", "Caller connection is no longer available")
            elif pending.target:
                LOGGER.info("event=write_verification gpu=%s state=%s result=%s", *pending.target, rows[0])
                if pending.connected:
                    pending.invocation.return_value(GLib.Variant(f"(s{SNAPSHOT})", rows))
            elif pending.connected:
                pending.invocation.return_value(GLib.Variant(f"({SNAPSHOT})", (rows,)))
        except CallerGone:
            LOGGER.info("event=write_aborted gpu=%s state=%s reason=caller_disconnected", *pending.target)
            if pending.connected:
                self._error(pending.invocation, "AccessDenied", "Caller connection is no longer available")
        except OperationError as error:
            if pending.target:
                LOGGER.warning("event=write_operation_failed gpu=%s state=%s result=%s",
                               *pending.target, error.args[0])
            if pending.connected:
                self._error(pending.invocation, *error.args)
        except Exception as error:
            log_error("unexpected_operation_failure", error, pending.target)
            if pending.connected:
                message = "Could not complete the GPU operation" if pending.target else "Could not collect Nouveau status"
                self._error(pending.invocation, "Unavailable", message)
        self._finish(pending)
        return GLib.SOURCE_REMOVE

    def _finish(self, pending):
        Gio.bus_unwatch_name(pending.watch)
        self.pending = None
        self._arm_idle()

    def close(self):
        LOGGER.info("event=service_stopping lifetime_ms=%d reads=%d writes=%d pending=%s",
                    round((time.monotonic() - self.started_at) * 1000), self.reads, self.writes,
                    self.pending is not None)
        self._stop_idle()
        if self.pending is not None:
            pending = self.pending
            self.pending = None
            pending.connected = False
            Gio.bus_unwatch_name(pending.watch)
            if pending.authorizing:
                self._cancel_authorization(pending)
        if self.registration:
            self.connection.unregister_object(self.registration)
        self.connection.disconnect(self.closed_signal)
        self.executor.shutdown(wait=False, cancel_futures=True)


def main():
    level = logging.DEBUG if os.environ.get("NOUVEAU_POWER_LOG_LEVEL") == "DEBUG" else logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s %(message)s")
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
        log_error("service_failure", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
