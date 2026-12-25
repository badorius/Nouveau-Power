#!/usr/bin/python3 -IBS
"""Allow or revoke P-State writes by the status service for reviewed Nouveau GPUs.

Installed at /usr/lib/nouveau-power/pstate-access.py. It manages one systemd
drop-in and never changes a P-State.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

UNIT = "nouveau-power-status.service"
DROPIN = Path("/etc/systemd/system") / f"{UNIT}.d" / "50-nouveau-pstate.conf"
HEADER = "# Managed by /usr/lib/nouveau-power/pstate-access.py\n"
PCI_DEVICES = Path("/sys/bus/pci/devices")
DEBUG_DRI = Path("/sys/kernel/debug/dri")


def pstate_files(addresses, pci_devices, debug_dri):
    """Return the verified pstate file of each requested GPU, using read-only access."""
    from nouveau_power.hardware import discover, open_pstate
    from nouveau_power.pstate import read_table

    devices = {device.name: device for device in discover(pci_devices)}
    if not addresses and len(devices) != 1:
        raise ValueError(f"select a GPU with --gpu. Nouveau GPUs found: {', '.join(devices) or 'none'}")
    paths = []
    for address in dict.fromkeys(addresses or devices):
        if address not in devices:
            raise ValueError(f"no Nouveau GPU found at {address}")
        with open_pstate(devices[address], debug_dri) as (fd, path):
            if not read_table(fd).states:
                raise ValueError(f"{address} advertises no P-States")
        # DRM numbers can be reassigned to another GPU after a reboot.
        if path != debug_dri / address / "pstate" or path.resolve(strict=True) != path:
            raise ValueError(f"{address} has no stable PCI-addressed pstate file")
        paths.append(path)
    return paths


def check_owned(dropin):
    if dropin.is_symlink() or (dropin.exists() and not dropin.read_text().startswith(HEADER)):
        raise ValueError(f"{dropin} was not created by this command. Review it manually")


def write_dropin(dropin, paths):
    check_owned(dropin)
    dropin.parent.mkdir(mode=0o755, exist_ok=True)
    # systemd ignores the temporary file because its name does not end in .conf.
    fd, temporary = tempfile.mkstemp(dir=dropin.parent, prefix=".nouveau-pstate-")
    try:
        with open(fd, "w", encoding="ascii") as stream:
            stream.write(HEADER + "[Service]\n")
            stream.writelines(f"ReadWritePaths=-{path}\n" for path in paths)
            os.fchmod(fd, 0o644)
        os.replace(temporary, dropin)
    except BaseException:
        os.unlink(temporary)
        raise


def remove_dropin(dropin):
    check_owned(dropin)
    dropin.unlink(missing_ok=True)
    try:
        dropin.parent.rmdir()
    except OSError:
        pass  # Absent, or it holds other administrator configuration.


def apply_configuration():
    # The service starts on demand, so its next activation uses the new sandbox.
    for command in (("daemon-reload",), ("stop", UNIT)):
        subprocess.run(("/usr/bin/systemctl", *command), check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Allow or revoke P-State changes from the Nouveau Power applet.")
    commands = parser.add_subparsers(dest="command", required=True)
    enable = commands.add_parser("enable", help="allow the service to write the selected GPU's pstate file")
    enable.add_argument("--gpu", action="append", default=[], metavar="PCI_ADDRESS",
                        help="full PCI address; repeat it to enable several GPUs")
    commands.add_parser("disable", help="restore the read-only service")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("Run this command as an administrator with sudo.", file=sys.stderr)
        return 1
    try:
        if args.command == "enable":
            paths = pstate_files([address.lower() for address in args.gpu], PCI_DEVICES, DEBUG_DRI)
            write_dropin(DROPIN, paths)
        else:
            remove_dropin(DROPIN)
        apply_configuration()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Could not {args.command} P-State changes: {error}", file=sys.stderr)
        return 1
    if args.command == "enable":
        for path in paths:
            print(f"P-State changes enabled for {path}")
    else:
        print("P-State changes disabled. The service is read-only.")
    return 0


if __name__ == "__main__":
    # Arch's system site directory, without importing site or processing its .pth files.
    sys.path.append(f"/usr/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
    raise SystemExit(main())
