"""Read-only snapshot validation and tray menu presentation."""

import re
from dataclasses import dataclass

from .hardware import PCI_ADDRESS

STATE = re.compile(r"[0-9a-f]{2}")
CLOCK = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,31}")


@dataclass(frozen=True)
class Device:
    address: str
    states: tuple
    selection: tuple
    power: str
    clocks: dict
    result: str


def validate_snapshot(rows):
    if len(rows) > 32:
        raise ValueError("Too many snapshot devices")
    devices = {}
    for address, states, selection, power, clocks, result in rows:
        active, ac, dc = selection
        advertised = set(states)
        if (
            not PCI_ADDRESS.fullmatch(address) or address in devices
            or len(states) != len(advertised) or len(states) > 256
            or any(not STATE.fullmatch(state) for state in states)
            or active not in advertised | {""}
            or any(value not in advertised | {"auto", ""} for value in (ac, dc))
            or len(clocks) > 32 or any(not CLOCK.fullmatch(name) for name in clocks)
            or result not in {"ok", "unsupported", "unavailable"}
            or (result == "ok" and (power not in {"AC", "DC", "--"} or not clocks))
            or (result != "ok" and (states or any(selection) or power or clocks))
        ):
            raise ValueError("Invalid Nouveau snapshot")
        devices[address] = Device(address, tuple(states), selection, power, clocks, result)
    return devices


class Menu:
    """Assign each current row a stable ID and never reuse retired IDs."""

    def __init__(self):
        self.revision = 0
        self.ids = {}
        self.items = {}
        self.next_id = 1
        self.selection_context = None
        self.targets = {}

    def update(self, devices, local, error="", stale=False, *, selectable=False, pending=False, notice=""):
        items = {}
        ids = {}
        targets = {}
        enabled = selectable and not (stale or pending)
        context = (enabled, tuple(sorted(
            (address, device.states, device.selection[0]) for address, device in devices.items()
        )))
        renew_states = context != self.selection_context

        def add(key, label="", *, enabled=False, kind="standard", children=(), checked=None):
            if key == "root":
                item = 0
            elif key in self.ids and not (renew_states and checked is not None):
                item = self.ids[key]
            else:
                item = self.next_id
                self.next_id += 1
            ids[key] = item
            props = {"label": label, "enabled": enabled, "visible": True, "type": kind}
            if checked is not None:
                props.update({"toggle-type": "radio", "toggle-state": int(checked)})
            if children or key == "root":
                props["children-display"] = "submenu"
            items[item] = (props, tuple(children))
            return item

        children = [add("title", "Nouveau Power")]
        if error:
            children.append(add("error", ("Stale snapshot · " if stale else "") + error))
        if notice:
            children.append(add("notice", notice))
        if selectable and devices:
            children.append(add("power-policy", "Selection applies to AC and battery power"))
        addresses = sorted(devices if stale else devices.keys() | local.keys())
        if not addresses:
            children.append(add("empty", "No compatible Nouveau GPU" if not error else "GPU status unavailable"))
        for address in addresses:
            device = devices.get(address)
            active, ac, dc = device.selection if device else ("", "", "")
            states = device.states if device else ()
            clocks = device.clocks if device else {}
            power = device.power if device else ""
            model, temperatures = local.get(address, ("", ()))
            rows = [add((address, "states"), "Available performance states")]
            for state in states:
                current = state == active
                can_select = enabled and device.result == "ok" and not current
                item = add((address, "state", state), f"P-State {state}" + (" — Active" if current else ""),
                           enabled=can_select, checked=current if selectable else None)
                rows.append(item)
                if can_select:
                    targets[item] = address, state
            if not states:
                rows.append(add((address, "missing"), "P-States unavailable"))
            if device and device.result != "ok":
                message = "P-State interface unsupported" if device.result == "unsupported" else "P-State interface unavailable"
                rows.append(add((address, "result"), message))
            rows.append(add((address, "separator"), kind="separator"))
            for key, label, value in (
                ("active", "Active P-State", active or "Unknown"),
                ("ac", "AC selection", ac or "Unreported"),
                ("dc", "DC selection", dc or "Unreported"),
                ("core", "GPU clock", f'{clocks["core"]} MHz' if "core" in clocks else "Unavailable"),
                ("memory", "Memory clock", f'{clocks["memory"]} MHz' if "memory" in clocks else "Unavailable"),
                ("power", "Power source", power if power in {"AC", "DC"} else "Unknown"),
            ):
                rows.append(add((address, key), f"{label}: {value}"))
            for index, (label, temp) in enumerate(temperatures):
                title = "Temperature" if len(temperatures) == 1 else f"Temperature ({label})"
                rows.append(add((address, "temp", index), f"{title}: {temp:g} °C"))
            if not temperatures:
                rows.append(add((address, "temp"), "Temperature: Unavailable"))
            title = f"{model or 'Nouveau GPU'} · {address}"
            if len(addresses) == 1:
                children.extend([add((address, "title"), title), *rows])
            else:
                children.append(add((address, "title"), title, enabled=True, children=rows))

        children.extend([
            add("separator", kind="separator"),
            add("refresh", "Refresh", enabled=not pending),
            add("quit", "Quit", enabled=True),
        ])
        add("root", enabled=True, children=children)
        self.selection_context = context
        self.targets = targets
        if items == self.items:
            return False
        self.ids, self.items = ids, items
        self.revision = (self.revision + 1) & 0xFFFFFFFF
        return True

    def action(self, item, event):
        if event == "clicked":
            for action in ("refresh", "quit"):
                if item == self.ids[action] and self.items[item][0]["enabled"]:
                    return action
            return self.targets.get(item)
        return None
