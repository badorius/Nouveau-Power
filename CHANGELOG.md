# Changelog

## Unreleased · 0.2.0c

- Add an unprivileged StatusNotifierItem and DBusMenu applet for the on-demand read-only status service.
- Show advertised P-States, active and configured states, actual clocks, power source and available hwmon temperature. Refresh on request and mark cached status stale after failures.
- Package the applet, desktop entry and icon in local Arch package revision `0.1.0-3`. Document CLI-only and full installation, verification and removal.
- Record owner-confirmed GNOME Shell 51.2 Wayland acceptance with Arch AppIndicator v66 and separate simulated-watcher tests.

## 0.1.0

- Discover Nouveau PCI GPUs and their PCI-addressed or DRM-indexed debugfs interfaces.
- List advertised P-States and show the active state, AC and DC selections, reported clocks and hwmon temperatures.
- Provide validated manual state requests, a read-only dry run and explicit GPU selection for multi-GPU systems.
- Verify the identity of numbered DRM directories, reject symbolic links in debugfs paths and pin the descriptor used for validation and writing.
- Add standard-library fixture tests and document reference hardware validation.
- Verify live transitions to `0e` and back down to `07` on the MacBookPro11,3 with a GeForce GT 750M. Both AC and DC selections changed, and status matched the raw debugfs output.
- Record instantaneous temperatures and the difference between `07` and the initial boot clocks. Keep the historical manual Glmark2 benchmarks separate from the CLI validation.
- Build and inspect the GPL-3.0-only wheel. Verify the installed CLI, PCI discovery and temperature reporting in a separate clean environment.
