"""PCI, DRM debugfs and hwmon access."""

import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

PCI_ADDRESS = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]")
CARD = re.compile(r"card(0|[1-9][0-9]*)")
DIRECTORY = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
REGULAR = os.O_NOFOLLOW | os.O_NONBLOCK


def _is_nouveau(device: Path) -> bool:
    try:
        return (
            (device / "driver").readlink().name == "nouveau"
            and int((device / "class").read_text(), 16) >> 16 == 3
        )
    except (FileNotFoundError, ValueError):
        return False


def discover(pci_devices: Path) -> list[Path]:
    return [
        device for device in sorted(pci_devices.iterdir())
        if PCI_ADDRESS.fullmatch(device.name) and _is_nouveau(device)
    ]


def _drm_directories(device: Path):
    yield device.name
    try:
        entries = sorted((device / "drm").iterdir())
    except FileNotFoundError:
        return
    for entry in entries:
        if card := CARD.fullmatch(entry.name):
            yield card[1]


def _verify_drm_name(directory: int, address: str) -> None:
    try:
        fd = os.open("name", os.O_RDONLY | REGULAR, dir_fd=directory)
    except FileNotFoundError as error:
        raise ValueError("numbered DRM directory has no device identity") from error
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("DRM name is not a regular file")
        fields = os.read(fd, 4096).split()
    finally:
        os.close(fd)
    if fields[:2] != [b"nouveau", f"dev={address}".encode("ascii")]:
        raise ValueError("numbered DRM directory does not match the selected Nouveau GPU")


@contextmanager
def open_pstate(device: Path, debug_dri: Path, *, access: int = os.O_RDONLY):
    """Yield the pinned pstate descriptor and its display path."""
    if not PCI_ADDRESS.fullmatch(device.name):
        raise ValueError("invalid PCI device address")
    unavailable = "pstate interface unavailable (debugfs may be unmounted or unsupported)"
    try:
        root = os.open(debug_dri, DIRECTORY)
    except FileNotFoundError as error:
        raise FileNotFoundError(unavailable) from error
    try:
        for name in _drm_directories(device):
            try:
                directory = os.open(name, DIRECTORY, dir_fd=root)
            except FileNotFoundError:
                continue
            try:
                if name != device.name:
                    _verify_drm_name(directory, device.name)
                try:
                    fd = os.open("pstate", access | REGULAR, dir_fd=directory)
                except FileNotFoundError:
                    continue
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise ValueError("pstate interface is not a regular file")
                    if not _is_nouveau(device):
                        raise ValueError("selected PCI device is no longer bound to Nouveau")
                    yield fd, debug_dri / name / "pstate"
                    return
                finally:
                    os.close(fd)
            finally:
                os.close(directory)
        raise FileNotFoundError(unavailable)
    finally:
        os.close(root)


def temperatures(device: Path) -> list[tuple[str, float]]:
    readings = []
    for monitor in sorted((device / "hwmon").glob("hwmon*")):
        try:
            if (monitor / "name").read_text().strip() != "nouveau":
                continue
        except (OSError, ValueError):
            continue
        for sensor in sorted(monitor.glob("temp*_input")):
            if not re.fullmatch(r"temp[0-9]+_input", sensor.name):
                continue
            try:
                value = int(sensor.read_text()) / 1000
            except (OSError, ValueError, OverflowError):
                continue
            label = sensor.name.removesuffix("_input")
            try:
                reported = (monitor / f"{label}_label").read_text().strip()
                if reported and reported.isprintable():
                    label = reported
            except (OSError, ValueError):
                pass
            readings.append((label, value))
    return readings
