"""Manual power state management for the Nouveau driver."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nouveau-power")
except PackageNotFoundError:
    __version__ = "0.1.0"
