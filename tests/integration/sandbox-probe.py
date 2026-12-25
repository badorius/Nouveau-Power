"""Privileged operations for the sandbox validator. Run only from its root-owned copy."""

import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

UNIT = "nouveau-power-status.service"
RUNTIME = Path("/run/nouveau-power-sandbox-validation")
DROPINS = Path("/run/systemd/system") / (UNIT + ".d")
DROPIN = DROPINS / "98-nouveau-power-sandbox-validation.conf"
PCI = Path("/sys/bus/pci/devices")
DRI = Path("/sys/kernel/debug/dri")
PACKAGE = Path(f"/usr/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
FLAGS = os.ST_RDONLY | os.ST_NOSUID | os.ST_NODEV | os.ST_NOEXEC


def command(name, *args):
    return subprocess.check_output(("/usr/bin/" + name, *args), text=True)


def prop(name):
    return command("systemctl", "show", UNIT, "-p", name, "--value").strip()


def trusted(path):
    for entry in (path, *path.parents):
        info = entry.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or entry.is_symlink():
            raise ValueError(f"Untrusted path: {entry}")


def hardware():
    for name in ("__init__.py", "hardware.py", "pstate.py"):
        trusted(PACKAGE / "nouveau_power" / name)
    sys.path.append(str(PACKAGE))
    from nouveau_power import hardware, pstate
    return hardware, pstate


def device_path(address):
    core, parser = hardware()
    device = next((p for p in core.discover(PCI) if p.name == address), None)
    if device is None:
        raise ValueError(f"{address} is not a bound Nouveau display device")
    with core.open_pstate(device, DRI) as (fd, path):
        if path.resolve(strict=True) != path:
            raise ValueError(f"Noncanonical interface: {path}")
        return device, path, os.fstat(fd), parser.read_table(fd)


def process_security(pid):
    fields = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines())
    values = {key: fields[key].strip() for key in ("Uid", "CapEff", "CapBnd", "NoNewPrivs", "Seccomp")}
    if (values["Uid"].split() != ["0"] * 4 or int(values["CapEff"], 16) or int(values["CapBnd"], 16)
            or values["NoNewPrivs"] != "1" or values["Seccomp"] != "2"):
        raise ValueError(f"Unexpected service process restrictions: {values}")
    return values


def open_only():
    process_security("self")
    if os.environ.get("INVOCATION_ID", "") == "" or Path("/proc/self/cgroup").read_text().splitlines()[-1].split("/")[-1] != UNIT:
        raise ValueError("Probe is outside the expected service unit")
    address, target, major, inode = (RUNTIME / "target").read_text().split()
    _, path, identity, _ = device_path(address)
    if str(path) != target or (str(identity.st_dev), str(identity.st_ino)) != (major, inode):
        raise ValueError("Target changed since preflight")
    if (os.statvfs(DRI).f_flag & os.ST_RDONLY == 0
            or os.statvfs(path).f_flag & os.ST_RDONLY):
        raise ValueError("Expected read-only debugfs directory and writable pstate leaf")

    # Open only the selected leaf. Do not fall back to another DRM directory.
    directory_flags = os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY
    parent_fd = os.open(DRI, directory_flags)
    try:
        directory_fd = os.open(path.parent.name, directory_flags, dir_fd=parent_fd)
        try:
            actual = os.stat("pstate", dir_fd=directory_fd, follow_symlinks=False)
            if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(identity, actual):
                raise ValueError("Target changed before open")
            fd = os.open("pstate", os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory_fd)
            try:
                if not os.path.samestat(identity, os.fstat(fd)):
                    raise ValueError("Opened a different device interface")
            finally:
                os.close(fd)
        finally:
            os.close(directory_fd)
    finally:
        os.close(parent_fd)
    print("PASS pstate O_RDWR open and immediate close; CapEff=CapBnd=0", flush=True)


def preflight(selector):
    version = re.fullmatch(r"nouveau-power-status 0\.1\.0-([0-9]+)",
                           command("pacman", "-Q", "nouveau-power-status").strip())
    if version is None or int(version[1]) < 4:
        raise ValueError("The installed experimental package must be release 4 or newer")
    for path in (Path(prop("FragmentPath")), Path("/usr/lib/nouveau-power/status-service.py")):
        trusted(path)
    if (prop("FragmentPath") != f"/usr/lib/systemd/system/{UNIT}" or prop("DropInPaths")
            or prop("ReadWritePaths") or prop("BindReadOnlyPaths") not in {"", "/sys"} or prop("ExecStartPost")
            or prop("ActiveState") != "inactive" or prop("UnitFileState") != "static"
            or prop("ReadOnlyPaths") != "-/sys" or prop("ProtectKernelTunables") != "yes"
            or prop("ProtectSystem") != "strict" or prop("CapabilityBoundingSet")
            or prop("NoNewPrivileges") != "yes" or prop("Restart") != "no"
            or prop("BusName") != "io.github.badorius.NouveauPower"):
        raise ValueError("Unexpected unit configuration or service already active")
    if DROPINS.is_symlink() or DROPIN.exists() or DROPIN.is_symlink():
        raise ValueError("Conflicting runtime drop-in")
    if DROPINS.exists():
        trusted(DROPINS)
    core, _ = hardware()
    addresses = [d.name for d in core.discover(PCI)]
    if not selector and len(addresses) != 1:
        raise ValueError(f"Specify --gpu with one of these Nouveau addresses: {addresses}")
    address = selector or addresses[0]
    if address not in addresses:
        raise ValueError(f"Unknown Nouveau GPU: {address}")
    _, path, identity, table = device_path(address)
    if not table.states:
        raise ValueError("No advertised P-States for the selected GPU")
    (RUNTIME / "target").write_text(f"{address} {path} {identity.st_dev} {identity.st_ino}\n")
    print(address)


def configure(mode):
    if prop("ActiveState") != "inactive" or prop("MainPID") != "0":
        raise ValueError("The service must idle out before changing its configuration")
    if prop("DropInPaths") or DROPIN.exists() or DROPIN.is_symlink():
        raise ValueError("An existing runtime drop-in conflicts with the test")
    trusted(DROPINS.parent)
    if not DROPINS.exists():
        DROPINS.mkdir(mode=0o755)
        (RUNTIME / "created-dropin-directory").touch()
    trusted(DROPINS)
    _, target, _, _ = (RUNTIME / "target").read_text().split()
    parts = ["[Service]"]
    if mode in {"bind", "combined", "graphical"} and not prop("BindReadOnlyPaths"):
        parts.append("BindReadOnlyPaths=/sys")
    if mode in {"leaf", "combined", "graphical"}:
        parts.append(f"ReadWritePaths={target}")
    if mode in {"leaf", "combined"}:
        parts.append(f"ExecStartPost=/usr/bin/python3 -IBS {RUNTIME}/probe.py open-only")
    # Record the inode before exposing the file, so rollback can check ownership.
    pending = RUNTIME / "dropin"
    with pending.open("x") as stream:
        stream.write("\n".join(parts) + "\n")
    try:
        os.link(pending, DROPIN, follow_symlinks=False)
    except OSError:
        pending.unlink()
        raise
    command("systemctl", "daemon-reload")


def restore():
    pending = RUNTIME / "dropin"
    if pending.exists() and (DROPIN.exists() or DROPIN.is_symlink()):
        trusted(DROPINS)
        if DROPIN.is_symlink() or not pending.samefile(DROPIN):
            raise ValueError("The runtime drop-in was replaced; preserving the replacement")
        command("systemctl", "stop", UNIT)
        if prop("ActiveState") == "failed":
            command("systemctl", "reset-failed", UNIT)
        DROPIN.unlink()
    if pending.exists():
        # Retry the reload if an earlier rollback was interrupted after unlink.
        command("systemctl", "daemon-reload")
        pending.unlink()
    if (RUNTIME / "created-dropin-directory").exists():
        # Another administrator may have added a separate drop-in.
        if DROPINS.is_dir() and not any(DROPINS.iterdir()):
            DROPINS.rmdir()
        (RUNTIME / "created-dropin-directory").unlink()


def inspect(mode):
    deadline = time.monotonic() + 10
    while prop("ActiveState") == "activating" and time.monotonic() < deadline:
        time.sleep(0.1)
    if prop("ActiveState") != "active":
        print(command("journalctl", "-b", "-u", UNIT, "-n", "25", "--no-pager"), file=sys.stderr)
        raise ValueError("Service activation or ExecStartPost failed")
    pid = prop("MainPID")
    values = process_security(pid)
    print(f"Service process restrictions ({mode}): {values}", file=sys.stderr)
    address, target, _, _ = (RUNTIME / "target").read_text().split()
    if mode == "graphical" and (prop("DropInPaths") != str(DROPIN)
                                or prop("ReadWritePaths") != target
                                or prop("BindReadOnlyPaths") != "/sys"
                                or prop("ExecStartPost")):
        raise ValueError("The reviewed graphical sandbox configuration is no longer active")
    root = Path(f"/proc/{pid}/root")
    entries = Path(f"/proc/{pid}/mountinfo").read_text().splitlines()
    paths = {"/sys", "/sys/devices", str(DRI), "/proc/sys", "/usr", target}
    for line in entries:
        mountpoint = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
        if mountpoint.startswith("/sys/") and not mountpoint.startswith("/sys/fs/cgroup/"):
            paths.add(mountpoint)
    # Resolve each path in the service's actual namespace, including stacked mounts.
    mounts = {p: os.statvfs(root / p.lstrip("/")).f_flag & FLAGS for p in sorted(paths)}
    sections = {str(DRI), "/sys/kernel/debug", "/sys/kernel/tracing", "/proc/sys", "/usr"} & mounts.keys()
    print(f"Effective paths ({mode}): {mounts}", file=sys.stderr)
    if any(not mounts[p] & os.ST_RDONLY for p in sections):
        raise ValueError(f"A protected control is writable: {mounts}")
    expect_write = mode in {"leaf", "combined", "graphical"}
    if bool(mounts[target] & os.ST_RDONLY) == expect_write:
        raise ValueError(f"Unexpected pstate mount flags: {mounts[target]}")
    if mode in {"bind", "combined", "graphical"}:
        unexpected = [p for p, flags in mounts.items()
                      if p.startswith("/sys") and p != target and not flags & os.ST_RDONLY]
        if unexpected:
            raise ValueError(f"Unrelated sysfs controls remain writable: {unexpected}")
    if mode in {"leaf", "combined"}:
        log = command("journalctl", "-b", "-u", UNIT, "_SYSTEMD_INVOCATION_ID=" + prop("InvocationID"),
                      "-o", "cat", "--no-pager")
        print(log, file=sys.stderr)
        if "PASS pstate O_RDWR open and immediate close;" not in log:
            raise ValueError("Missing open-only probe success marker for this invocation")
    host = {p: (os.stat(p).st_dev, os.stat(p).st_ino, os.stat(p).st_uid, os.stat(p).st_gid,
                os.stat(p).st_mode, os.statvfs(p).f_flag)
            for p in ("/sys/kernel/debug", target)}
    host_mount = command("findmnt", "-T", target, "-n", "-o", "TARGET,FSTYPE,VFS-OPTIONS,FS-OPTIONS")
    print(json.dumps({"gpu": address, "target": target, "security": values, "mounts": mounts,
                      "host": host, "host_mount": host_mount, "pstate_readonly_bit": os.ST_RDONLY}))


def graphical_record(action, args):
    record = RUNTIME / "graphical.json"
    if action == "record":
        initial, baseline = map(json.loads, args[:2])
        _, _, original_unit = args
        with record.open("x") as stream:
            json.dump({"initial": initial, "baseline": baseline, "unit": original_unit,
                       "since": f"@{int(time.time())}"}, stream)
        return
    if len(args) != (1 if action == "readback" else 0):
        raise ValueError("Unexpected graphical arguments")
    data = json.loads(record.read_text())
    if action == "recorded":
        print(json.dumps(data))
    elif action == "kernel-log":
        output = command("journalctl", "-k", "-b", "--since", data["since"], "--no-pager")
        gpu = data["baseline"]["gpu"]
        matches = [line for line in output.splitlines() if gpu in line or re.search(r"nouveau|drm", line, re.I)]
        print("\n".join(matches) or "No matching Nouveau or DRM kernel log entries")
    else:
        gpu = data["baseline"]["gpu"]
        _, target, _, table = device_path(gpu)
        if str(target) != data["baseline"]["target"]:
            raise ValueError("The reviewed pstate path changed")
        print(json.dumps({"address": gpu, "active": table.active, "selections": table.selected,
                          "clocks_mhz": table.actual, "power": table.power}))
        rows, = json.loads(args[0])["data"]
        selected = next((row for row in rows if row[0] == gpu), None)
        observed = [table.active or "", table.selected.get("AC", ""), table.selected.get("DC", "")]
        if selected is None or selected[2] != observed:
            raise ValueError("Direct debugfs state disagrees with GetSnapshot")


def main():
    if os.geteuid() != 0 or not sys.flags.isolated or not sys.flags.no_site:
        raise ValueError("Use the root-owned isolated diagnostic")
    trusted(Path(__file__))
    if sys.argv[1:] == ["open-only"]:
        open_only()
        return
    token, action, *args = sys.argv[1:]
    caller = os.environ.get("SUDO_UID", "")
    caller_path = RUNTIME / "caller"
    if caller and caller_path.exists() and caller != caller_path.read_text():
        raise ValueError("This test belongs to another desktop user")
    if token == "-" and caller and caller_path.exists() and (RUNTIME / "graphical.json").is_file():
        if action in {"recorded", "kernel-log", "readback", "inspect", "restore", "finish"}:
            token = (RUNTIME / "owner").read_text()
    if token != (RUNTIME / "owner").read_text():
        raise ValueError("Another validator owns the runtime directory")
    if action == "preflight":
        preflight(*args)
    elif action == "configure":
        configure(*args)
    elif action == "inspect":
        inspect(*args)
    elif action in {"record", "recorded", "kernel-log", "readback"}:
        graphical_record(action, args)
    elif action in {"restore", "finish"} and not args:
        restore()
        if action == "finish":
            for name in ("target", "graphical.json", "caller", "probe.py", "owner"):
                (RUNTIME / name).unlink(missing_ok=True)
            RUNTIME.rmdir()
    else:
        raise ValueError("Unknown privileged operation")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Sandbox validation: {error}") from None
