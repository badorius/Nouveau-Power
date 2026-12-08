"""Command-line entry point."""

import argparse
import sys
from pathlib import Path

from . import __version__
from .hardware import PCI_ADDRESS, discover, open_pstate, temperatures
from .pstate import STATE, Performance, read_table

PCI_DEVICES = Path("/sys/bus/pci/devices")
DEBUG_DRI = Path("/sys/kernel/debug/dri")


def _options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--gpu", metavar="PCI_ADDRESS", default=argparse.SUPPRESS,
        help="select a GPU by its full PCI address",
    )
    parser.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS,
        help="validate a set request without writing to hardware",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage Nouveau GPU performance states.")
    parser.add_argument("--version", action="version", version=f"nouveau-power {__version__}")
    _options(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("list", "list GPUs and their advertised performance states"),
        ("status", "show current performance states, clocks and temperatures"),
        ("set", "select an advertised performance state"),
    ):
        command = commands.add_parser(name, help=help_text)
        _options(command)
    command.add_argument("state", metavar="STATE", help="two-digit hexadecimal state from list")

    args = parser.parse_args(argv)
    address = getattr(args, "gpu", "").lower()
    dry_run = getattr(args, "dry_run", False)
    if hasattr(args, "gpu") and not PCI_ADDRESS.fullmatch(address):
        parser.error("--gpu requires a full PCI address")
    if args.command == "set" and not STATE.fullmatch(args.state):
        parser.error("STATE must be a two-digit hexadecimal pstate")
    if dry_run and args.command != "set":
        parser.error("--dry-run applies to set")

    try:
        gpus = discover(PCI_DEVICES)
    except OSError as error:
        print(f"Cannot discover PCI GPUs: {error}", file=sys.stderr)
        return 1
    if address:
        gpus = [gpu for gpu in gpus if gpu.name == address]
    if not gpus:
        message = f"No Nouveau GPU found at {address}." if address else "No Nouveau PCI GPUs found."
        print(message, file=sys.stderr)
        return 1

    if args.command == "set" and len(gpus) != 1:
        addresses = ", ".join(gpu.name for gpu in gpus)
        parser.error(f"multiple Nouveau GPUs found ({addresses}); select one with --gpu")

    failed = False
    for gpu in gpus:
        if args.command != "set":
            print(f"{gpu.name} (nouveau)")
        try:
            if args.command == "set" and not dry_run:
                from .write import set_pstate

                state = args.state.lower()
                set_pstate(gpu, DEBUG_DRI, state)
                print(f"Requested pstate {state} on {gpu.name}.")
            else:
                with open_pstate(gpu, DEBUG_DRI) as (fd, path):
                    table = read_table(fd)
                if dry_run:
                    state = args.state.lower()
                    if state not in table.states:
                        raise ValueError(f"pstate {state} is not advertised by this GPU")
                    print(f"Dry run: would request pstate {state} on {gpu.name} via {path}")
                elif args.command == "list":
                    _list(table)
                else:
                    _status(table)
        except PermissionError:
            print(f"{gpu.name}: permission denied accessing Nouveau debugfs pstate", file=sys.stderr)
            failed = True
        except (OSError, ValueError) as error:
            print(f"{gpu.name}: {error}", file=sys.stderr)
            failed = True
        if args.command == "status":
            readings = temperatures(gpu)
            if readings:
                for label, value in readings:
                    print(f"  Temperature ({label}): {value:g} °C")
            else:
                print("  Temperature: unavailable")
    return int(failed)


def _list(table: Performance) -> None:
    if not table.states:
        raise ValueError("GPU advertises no selectable pstates")
    for state, clocks in table.states.items():
        summary = ", ".join(
            f"{name} {low if low == high else f'{low}-{high}'} MHz"
            for name, (low, high) in clocks.items()
        )
        print(f"  {state}: {summary}")


def _status(table: Performance) -> None:
    print(f"  Active pstate: {table.active or 'unknown'}")
    print(f"  Power source: {'unknown' if table.power == '--' else table.power}")
    for source in ("AC", "DC"):
        print(f"  Selected on {source}: {table.selected.get(source, 'unreported')}")
    for name, mhz in table.actual.items():
        print(f"  {name}: {mhz} MHz")
