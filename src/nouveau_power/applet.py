"""Unprivileged StatusNotifierItem and DBusMenu client."""

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path

from .hardware import discover, temperatures
from .tray_menu import Menu, validate_snapshot

NAME = "io.github.badorius.NouveauPower.Applet"
ITEM = "org.kde.StatusNotifierItem"
WATCHER = "org.kde.StatusNotifierWatcher"
MENU = "com.canonical.dbusmenu"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
SERVICE = "io.github.badorius.NouveauPower"
SERVICE_PATH = "/io/github/badorius/NouveauPower"
SERVICE_INTERFACE = SERVICE + "1"
SNAPSHOT = "(a(sas(sss)sa{su}s))"
WRITE_REPLY = "(s" + SNAPSHOT[1:]
WRITE_TIMEOUT_MS = 130_000
WRITE_ERRORS = {
    "AccessDenied": "Authorization denied",
    "Cancelled": "Authentication cancelled",
    "AuthenticationRequired": "Authentication incomplete. Check the session authentication agent.",
    "AuthorityUnavailable": "Authorization authority unavailable",
    "AuthorizationTimeout": "Authentication timed out",
    "DeviceUnavailable": "The selected Nouveau GPU is unavailable",
    "InvalidArgument": "Invalid GPU or P-State",
    "InvalidState": "The GPU no longer advertises this P-State",
    "Busy": "Status service busy",
    "WriteReadOnly": "P-State changes are not enabled. Run: sudo /usr/lib/nouveau-power/pstate-access.py enable",
    "WritePermissionDenied": "The kernel denied write access to the Nouveau control file",
    "WriteBlocked": "The service cannot write to the Nouveau interface",
    "WriteFailed": "P-State write failed or was incomplete",
}
SAFE_WRITE_ERRORS = {
    "AccessDenied", "Cancelled", "AuthenticationRequired", "AuthorityUnavailable",
    "AuthorizationTimeout", "Busy", "InvalidArgument", "WriteBlocked", "WriteReadOnly",
}
LAYOUT = "(ia{sv}av)"
NO_HOST_MS = 10_000
REFRESH_INTERVAL = 1.0

ITEM_TYPES = {
    "Category": "s", "Id": "s", "Title": "s", "Status": "s", "WindowId": "i",
    "IconThemePath": "s", "ItemIsMenu": "b", "Menu": "o", "IconName": "s",
    "IconPixmap": "a(iiay)", "OverlayIconName": "s", "OverlayIconPixmap": "a(iiay)",
    "AttentionIconName": "s", "AttentionIconPixmap": "a(iiay)", "AttentionMovieName": "s",
    "ToolTip": "(sa(iiay)ss)",
}
MENU_PROPERTIES = {"Version": ("u", 3), "TextDirection": ("s", "ltr"),
                   "Status": ("s", "normal"), "IconThemePath": ("as", [])}


def _interface(name, properties, methods, signals):
    xml = [f'<node><interface name="{name}">']
    for prop, signature in properties.items():
        xml.append(f'<property name="{prop}" type="{signature}" access="read"/>')
    for method, (inputs, outputs) in methods.items():
        xml.append(f'<method name="{method}">')
        for direction, types in (("in", inputs), ("out", outputs)):
            xml.extend(f'<arg type="{signature}" direction="{direction}"/>' for signature in types)
        xml.append("</method>")
    for name, types in signals.items():
        xml.append(f'<signal name="{name}">')
        xml.extend(f'<arg type="{signature}"/>' for signature in types)
        xml.append("</signal>")
    xml.append("</interface></node>")
    return Gio.DBusNodeInfo.new_for_xml("".join(xml))


def _pixmap():
    # A two-tone chip with a contrasting border in network-order ARGB.
    pixels = []
    for y in range(16):
        for x in range(16):
            if 3 <= x <= 12 and 3 <= y <= 12:
                shade = 26 if x in (3, 12) or y in (3, 12) or (6 <= x <= 9 and 6 <= y <= 9) else 245
                pixels.extend((255, shade, shade, shade))
            elif ((x in (5, 8, 11) and y in (2, 13)) or
                  (y in (5, 8, 11) and x in (2, 13))):
                pixels.extend((255, 139, 139, 139))
            else:
                pixels.extend((0, 0, 0, 0))
    return [(16, 16, bytes(pixels))]


def _pci_name(device):
    try:
        vendor = int((device / "vendor").read_text(), 16)
        model = int((device / "device").read_text(), 16)
        with Path("/usr/share/hwdata/pci.ids").open(encoding="utf-8") as database:
            match = False
            for line in database:
                if line[:1].isalnum():
                    if match:
                        break
                    match = line.startswith(f"{vendor:04x}  ")
                if match and line.startswith(f"\t{model:04x}  "):
                    label = line.split(maxsplit=1)[1].strip()
                    return label if label.isprintable() else ""
    except (OSError, ValueError):
        pass
    return ""


def local_hardware():
    try:
        devices = discover(Path("/sys/bus/pci/devices"))
        return {device.name: (_pci_name(device), temperatures(device)) for device in devices}
    except OSError:
        return {}


class Applet:
    def __init__(self, session, loop, *, read_local=local_hardware, open_system=None):
        self.session = session
        self.loop = loop
        self.open_system = open_system or self._open_system
        self.read_local = read_local
        self.menu = Menu()
        self.devices = {}
        self.local = {}
        self.verified = False
        self.error = "Loading GPU status…"
        self.notice = ""
        self.stale = False
        self.write_target = None
        self.queued = None
        self.last_request = float("-inf")
        self.request = None
        self.watcher = None
        self.retry_source = 0
        self.closed = False
        self.icon = _pixmap()
        self.host_source = 0
        self.watch = 0
        self.owner = 0
        self.exports = []
        self.closed_signal = session.connect("closed", lambda *_: self.stop())
        self._render()

    def start(self):
        item_info = _interface(ITEM, ITEM_TYPES, {
            "Activate": (("i", "i"), ()), "SecondaryActivate": (("i", "i"), ()),
            "ContextMenu": (("i", "i"), ()), "Scroll": (("i", "s"), ()),
            "ProvideXdgActivationToken": (("s",), ()),
        }, {"NewToolTip": ()})
        menu_info = _interface(MENU, {key: value[0] for key, value in MENU_PROPERTIES.items()}, {
            "GetLayout": (("i", "i", "as"), ("u", LAYOUT)),
            "GetGroupProperties": (("ai", "as"), ("a(ia{sv})",)),
            "GetProperty": (("i", "s"), ("v",)),
            "AboutToShow": (("i",), ("b",)),
            "AboutToShowGroup": (("ai",), ("ai", "ai")),
            "Event": (("i", "s", "v", "u"), ()),
            "EventGroup": (("a(isvu)",), ("ai",)),
        }, {"LayoutUpdated": ("u", "i")})
        self.exports = [
            self.session.register_object(ITEM_PATH, item_info.interfaces[0], self._item_call, self._property, None),
            self.session.register_object(MENU_PATH, menu_info.interfaces[0], self._menu_call, self._property, None),
        ]
        self.owner = Gio.bus_own_name_on_connection(
            self.session, NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
            self._name_acquired, lambda *_: self.stop(),
        )
        self._arm_host_timeout()

    def _name_acquired(self, *_):
        self.watch = Gio.bus_watch_name_on_connection(
            self.session, WATCHER, Gio.BusNameWatcherFlags.NONE, self._watcher_up, self._watcher_down,
        )
        self.refresh()

    def _arm_host_timeout(self):
        if not self.host_source:
            self.host_source = GLib.timeout_add(NO_HOST_MS, self._no_host)

    def _no_host(self):
        self.host_source = 0
        logging.warning("No compatible StatusNotifierWatcher registered the applet")
        self.stop()
        return GLib.SOURCE_REMOVE

    def _watcher_up(self, connection, name, owner):
        self.watcher = owner
        self._register()

    def _register(self):
        self.retry_source = 0
        if not self.watcher or self.closed:
            return GLib.SOURCE_REMOVE
        self.session.call(
            self.watcher, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (NAME,)), GLib.VariantType.new("()"),
            Gio.DBusCallFlags.NO_AUTO_START, 2000, None, self._registered, self.watcher,
        )
        return GLib.SOURCE_REMOVE

    def _registered(self, connection, result, owner):
        if self.closed or owner != self.watcher:
            return
        try:
            connection.call_finish(result)
        except GLib.Error:
            self._arm_host_timeout()
            self.retry_source = GLib.timeout_add(500, self._register)
        else:
            if self.host_source:
                GLib.source_remove(self.host_source)
                self.host_source = 0

    def _watcher_down(self, *_):
        self.watcher = None
        if self.retry_source:
            GLib.source_remove(self.retry_source)
            self.retry_source = 0
        self._arm_host_timeout()

    @staticmethod
    def _open_system(token, callback):
        def ready(_source, result, _data):
            try:
                connection = Gio.bus_get_finish(result)
            except GLib.Error:
                connection = None
            callback(connection)
        Gio.bus_get(Gio.BusType.SYSTEM, token, ready, None)

    def refresh(self, *, manual=False):
        now = time.monotonic()
        if self.closed or self.request is not None or now - self.last_request < REFRESH_INTERVAL:
            return
        self.last_request = now
        if manual:
            self.notice = ""
        self.request = Gio.Cancellable()
        self.open_system(self.request, self._system_ready)

    def _select(self, target):
        if self.closed or self.write_target is not None or self.stale:
            return
        if self.request is not None:
            # Opening the menu starts a read. Keep the choice until its snapshot arrives.
            self.queued = target
            return
        self.request = Gio.Cancellable()
        self.write_target = target
        self.error = ""
        self.notice = "P-State request pending · awaiting authorization and hardware"
        self._render()
        self.open_system(self.request, self._system_ready)

    def _system_ready(self, connection):
        if self.closed:
            return
        if connection is None or connection.is_closed():
            if self.write_target:
                self._write_finished("Status service unavailable")
            else:
                self._failed("Status service unavailable")
            return
        connection.set_exit_on_close(False)
        if self.write_target:
            connection.call(
                SERVICE, SERVICE_PATH, SERVICE_INTERFACE, "SetPState",
                GLib.Variant("(ss)", self.write_target), GLib.VariantType.new(WRITE_REPLY),
                Gio.DBusCallFlags.NONE, WRITE_TIMEOUT_MS, self.request, self._write_ready, None,
            )
            return
        connection.call(
            SERVICE, SERVICE_PATH, SERVICE_INTERFACE, "GetSnapshot", None,
            GLib.VariantType.new(SNAPSHOT), Gio.DBusCallFlags.NONE, 4500,
            self.request, self._snapshot_ready, None,
        )

    def _snapshot_ready(self, connection, result, _data):
        if self.closed:
            return
        try:
            (rows,) = connection.call_finish(result).unpack()
            devices = validate_snapshot(rows)
        except GLib.Error as error:
            remote = Gio.DBusError.get_remote_error(error) or ""
            if remote.endswith(".AccessDenied"):
                message = "Status access denied"
            elif remote.endswith(".Busy"):
                message = "Status service busy"
            elif error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT) or remote.endswith(".NoReply"):
                message = "Status request timed out"
            elif error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.INVALID_ARGUMENT):
                message = "Invalid status response"
            else:
                message = "Status service unavailable"
            self._failed(message)
        except (ValueError, TypeError):
            self._failed("Invalid status response")
        else:
            self.request = None
            self.devices = devices
            self.local = self.read_local()
            self.error = ""
            self.verified = True
            self.stale = False
            self._render()
            target, self.queued = self.queued, None
            if target in self.menu.targets.values():
                self._select(target)

    def _write_ready(self, connection, result, _data):
        if self.closed:
            return
        address, state = self.write_target
        try:
            outcome, rows = connection.call_finish(result).unpack()
            devices = validate_snapshot(rows)
            if outcome == "unavailable" and not devices:
                self._write_finished("Write accepted · active P-State unavailable", stale=True)
                return
            device = devices.get(address)
            if len(devices) != 1 or device is None or device.result != "ok":
                raise ValueError("Invalid write readback")
            expected = "confirmed" if device.selection[0] == state else "unconfirmed"
            if outcome != expected:
                raise ValueError("Inconsistent write outcome")
        except GLib.Error as error:
            remote = Gio.DBusError.get_remote_error(error) or ""
            prefix = SERVICE_INTERFACE + ".Error."
            code = remote.removeprefix(prefix) if remote.startswith(prefix) else ""
            message = WRITE_ERRORS.get(code, "Write result unavailable · use Refresh")
            self._write_finished(message, stale=code not in SAFE_WRITE_ERRORS)
        except (ValueError, TypeError):
            self._write_finished("Invalid write readback · use Refresh", stale=True)
        else:
            self.devices.update(devices)
            self.local = self.read_local()
            message = (f"P-State {state} verified as active" if outcome == "confirmed"
                       else "Write accepted · requested active P-State unconfirmed")
            self._write_finished(message)

    def _write_finished(self, message, *, stale=False):
        self.request = None
        self.write_target = None
        self.stale = stale
        self.error = message if stale else ""
        self.notice = "" if stale else message
        self._render()

    def _failed(self, message):
        self.request = None
        self.queued = None
        self.error = message
        self.notice = ""
        self.stale = self.verified
        if not self.verified:
            self.local = self.read_local()
        self._render()

    def _tooltip(self):
        if self.notice:
            return self.notice
        if self.error:
            return ("Stale snapshot · " if self.stale else "") + self.error
        if not self.devices:
            return "No compatible Nouveau GPU"
        if len(self.devices) == 1:
            active = next(iter(self.devices.values())).selection[0]
            return f"Active P-State: {active or 'Unknown'}"
        return f"{len(self.devices)} Nouveau GPUs"

    def _render(self):
        if self.menu.update(self.devices, self.local, self.error, self.stale, selectable=self.verified,
                            pending=self.write_target is not None, notice=self.notice):
            if self.exports and not self.session.is_closed():
                self.session.emit_signal(None, MENU_PATH, MENU, "LayoutUpdated",
                                         GLib.Variant("(ui)", (self.menu.revision, 0)))
                self.session.emit_signal(None, ITEM_PATH, ITEM, "NewToolTip", None)

    def _property(self, connection, sender, path, interface, name):
        if interface == MENU:
            return GLib.Variant(*MENU_PROPERTIES[name])
        values = {
            "Category": "Hardware", "Id": "nouveau-power", "Title": "Nouveau Power",
            "Status": "Active", "WindowId": 0, "ItemIsMenu": True, "Menu": MENU_PATH,
            "IconName": "nouveau-power", "IconPixmap": self.icon,
            "OverlayIconPixmap": [], "AttentionIconPixmap": [],
            "ToolTip": ("", [], "Nouveau Power", self._tooltip()),
        }
        return GLib.Variant(ITEM_TYPES[name], values.get(name, ""))

    def _item_call(self, connection, sender, path, interface, method, parameters, invocation):
        # The host owns the popup and click rendering.
        invocation.return_value(None)

    def _properties(self, item, names):
        props, _ = self.menu.items[item]
        return {key: GLib.Variant("i" if key == "toggle-state" else "b" if isinstance(value, bool) else "s", value)
                for key, value in props.items() if not names or key in names}

    def _layout(self, item, depth, names):
        _, children = self.menu.items[item]
        return (item, self._properties(item, names),
                [GLib.Variant(LAYOUT, self._layout(child, depth - 1, names))
                 for child in children] if depth != 0 else [])

    def _event(self, item, event):
        if item not in self.menu.items:
            return False
        action = self.menu.action(item, event)
        if action == "refresh":
            self.refresh(manual=True)
        elif action == "quit":
            GLib.idle_add(self.stop)
        elif action is not None:
            self._select(action)
        return True

    def _menu_call(self, connection, sender, path, interface, method, parameters, invocation):
        args = parameters.unpack()
        try:
            if method == "GetLayout":
                parent, depth, names = args
                if depth < -1:
                    raise ValueError
                result = GLib.Variant("(u" + LAYOUT + ")", (self.menu.revision, self._layout(parent, depth, names)))
            elif method == "GetGroupProperties":
                ids, names = args
                result = GLib.Variant("(a(ia{sv}))", ([
                    (item, self._properties(item, names)) for item in ids if item in self.menu.items
                ],))
            elif method == "GetProperty":
                item, name = args
                result = GLib.Variant("(v)", (self._properties(item, [name])[name],))
            elif method == "AboutToShow":
                item, = args
                if item not in self.menu.items:
                    raise KeyError
                self.refresh()
                result = GLib.Variant("(b)", (False,))
            elif method == "AboutToShowGroup":
                ids, = args
                invalid = [item for item in ids if item not in self.menu.items]
                if len(invalid) != len(ids):
                    self.refresh()
                result = GLib.Variant("(aiai)", ([], invalid))
            elif method == "Event":
                item, event, _, _ = args
                if not self._event(item, event):
                    raise KeyError
                result = None
            else:
                events, = args
                invalid = [item for item, event, _, _ in events if not self._event(item, event)]
                result = GLib.Variant("(ai)", (invalid,))
        except (KeyError, ValueError):
            invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "Invalid menu item or layout")
        else:
            invocation.return_value(result)

    def stop(self):
        if self.closed:
            return GLib.SOURCE_REMOVE
        self.closed = True
        if self.request is not None:
            self.request.cancel()
        for source in (self.host_source, self.retry_source):
            if source:
                GLib.source_remove(source)
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
        if self.owner:
            Gio.bus_unown_name(self.owner)
        for registration in self.exports:
            self.session.unregister_object(registration)
        self.session.disconnect(self.closed_signal)
        self.loop.quit()
        return GLib.SOURCE_REMOVE


def main():
    parser = argparse.ArgumentParser(description="Run the Nouveau Power tray applet.")
    parser.parse_args()
    if os.getuid() == 0 or os.geteuid() == 0:
        logging.error("Nouveau Power applet must run as an ordinary user")
        return 1
    try:
        _load_gio()
    except ImportError:
        logging.error("The applet requires PyGObject and Gio")
        return 1
    try:
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        session.set_exit_on_close(False)
        loop = GLib.MainLoop()
        applet = Applet(session, loop)
        for signum in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, applet.stop)
        applet.start()
        loop.run()
    except GLib.Error as error:
        logging.error("Could not run the Nouveau Power applet: %s", error.message)
        return 1
    return 0


def _load_gio():
    global Gio, GLib
    from gi.repository import Gio, GLib


if __name__ == "__main__":
    sys.exit(main())
