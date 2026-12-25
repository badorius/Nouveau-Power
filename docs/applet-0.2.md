# Tray applet · 0.2

The applet is a separate unprivileged process. It exports KDE-compatible StatusNotifierItem and the host-rendered `com.canonical.dbusmenu` protocol on the session bus. It uses Gio and GLib through PyGObject, with no GTK, Qt, window, or automatic startup. The existing CLI has no new runtime requirements. The Arch validation package installs the applet, CLI, icon, desktop entry and system service together. The release-3 acceptance below covers the read-only applet.

One initial request and manual Refresh retrieve status asynchronously from the Polkit-authorized system service. Hosts that send `AboutToShow` also request refresh. Overlapping and repeated requests within one second are coalesced or dropped. A failed refresh preserves the last verified snapshot with a stale marker. After a system-bus outage, use Refresh to reconnect; the applet does not continuously watch or reactivate the system service. There is no periodic hardware polling. A missing watcher is tolerated for ten seconds, after which the applet exits. It re-registers after watcher replacement within the grace period. A closed session bus ends the applet.

Each GPU is labeled by PCI address, with a model name when the local Arch PCI database provides one. Multiple GPUs get submenus. Available states, active state, configured AC/DC selections and actual clocks are separate fields. Release 3 renders informational P-State rows. The current snapshot API exposes advertised identifiers but no advertised clock ranges. Actual clocks are shown separately and never used to infer an active state. Temperatures come from unprivileged hwmon. The applet uses the scoped service API and leaves debugfs access to the service. [Service contract](service-0.2.md)

The panel renders a named hicolor icon or small ARGB fallback. A tooltip carries status where supported. The applet does not depend on a host-specific text label, window, or mouse binding. Left and right click behavior belongs to the host. Protocol checks use a simulated watcher. GNOME AppIndicator has passed manual panel acceptance. KDE, Waybar and XFCE remain real rendering test targets. [KDE SNI interface](https://github.com/KDE/kstatusnotifieritem/blob/master/src/org.kde.StatusNotifierItem.xml) · [DBusMenu wire contract](https://sources.debian.org/src/libdbusmenu-qt/0.9.3%2B16.04.20160218-2/src/com.canonical.dbusmenu.xml)

## Manual P-State selection

Release 4 renders the advertised P-States as radio items where supported by the tray host. It checks the observed active state and disables that choice. With an unknown active state, all eligible choices are unchecked. Each click carries its GPU address and P-State via the current menu item mapping. IDs for state rows are retired when action eligibility or the observed active state changes. Stale data disables state selection. Opening the menu can start a read. A choice made during that read is sent once the new snapshot arrives, provided the state can still be selected.

The packaged service rejects writes until an administrator [enables P-State changes](installation.md#enable-p-state-changes). Before that, the applet shows the command to run.

After a choice, the applet keeps the observed active mark while authorization and hardware I/O run asynchronously. It disables additional selections and Refresh until the request finishes. The session's native Polkit agent handles authentication. The pending request can outlast the open menu. Quit cancels the local call and exits, relinquishing the caller's bus connection. A kernel write already issued can still finish.

The menu and tooltip report the result. Unavailable or uncertain readback keeps cached information visibly stale until a successful read. A valid readback replaces the selected GPU's row and reports whether the active state matches. Choosing a P-State sets both AC and DC, including when the present power source is AC. There is no automatic switch on battery.

Changes from the installed release-5 applet were verified on the reference system. [Applet validation record](validation.md#live-validation-through-the-applet) Fixtures and a private broker cover the failure paths. The installed release-3 GNOME results below cover status and panel interaction. See the [staged validation procedure](service-installation-0.2.md#release-4-staged-manual-validation) for the approved order of manual checks.

## Owner-confirmed GNOME acceptance

The owner installed local archive `nouveau-power-status-0.1.0-3-any.pkg.tar.zst` successfully through pacman. The first launch logged `WARNING:root:No compatible StatusNotifierWatcher registered the applet`. The applet worked after AppIndicator was installed and enabled. Pacman ownership and GNOME's active extension path establish a system-wide Arch package installation. The exact commands used for the extension installation and enablement are unrecorded. The upstream ZIP procedure is an alternative in the [canonical guide](installation.md#gnome-tray-host).

| Graphical check | Owner observation |
| --- | --- |
| Tray icon | Appeared in the GNOME top panel |
| Menu | Opened correctly |
| Available P-States | Displayed all four advertised states |
| Active P-State | Displayed `07` |
| Actual clocks | Displayed GPU and memory frequencies |
| Temperature | Displayed GPU temperature |
| Refresh | Worked without an authentication prompt |
| Quit | Removed the tray icon |

The owner tested manually in the real GNOME session. Opening the screenshot tool dismissed the menu, so there is no screenshot.

## Installed reference environment

Verified on 2026-12-08 using unprivileged inspection.

| Item | Observed |
| --- | --- |
| OS and kernel | Arch Linux rolling, `7.3.7-arch1-1` |
| Hardware and driver | MacBookPro11,3, NVIDIA GeForce GT 750M Mac Edition (`10de:0fe9`, `0000:01:00.0`), Nouveau bound |
| Desktop | GNOME Shell 51.2 on Wayland |
| Local Arch package | `nouveau-power-status 0.1.0-3`, 65 files and zero altered, applet entry point `/usr/bin/nouveau-power-applet` |
| Python, bindings and GLib | `python 3.14.10-1` (Python 3.14.10), `python-gobject 3.58.1-1` (PyGObject 3.58.1), `glib2 2.90.2-1`. Gio and GLib imports succeeded. |
| Bus and activation | `dbus 1.16.4-1` provides the reference test daemon. The running system bus uses dbus-broker 37, with `dbus-broker 37-3` and `dbus-broker-units 37-3`. `systemd 262.2-1` manages activation. |
| Authorization | `polkit 128-1`, active, with the read action registered and defaults `no/no/yes` |
| Build tools | `base-devel 1-2`, `pacman 7.1.0.r9.g54d9411-4`, `python-build 1.6.1-1`, `python-installer 1.1.0-1`, `python-setuptools 1:84.2.1-1`. Source retrieval uses `git 2.56.1-1`. |
| AppIndicator | Arch package `gnome-shell-extension-appindicator 1:66-1` (upstream v66), UUID `appindicatorsupport@rgcjonas.gmail.com`, enabled and active |
| Optional installed tools and data | `pciutils 3.15.0-1` for identification, `hwdata 0.412-1` for PCI model names, `curl 8.23.0-2` for downloads. |
| Extension location | `/usr/share/gnome-shell/extensions/appindicatorsupport@rgcjonas.gmail.com`. Pacman owns its metadata, which lists Shell versions 45–51. |
| Watcher | GNOME Shell owned `org.kde.StatusNotifierWatcher` on the real session bus. |

Two ordinary-user `GetSnapshot` calls activated the static service on demand with distinct PIDs. Both returned `ok` for `0000:01:00.0`, with states `07`, `0a`, `0e`, `0f`, active/AC/DC selections `07`, AC power, 405 MHz core and 837 MHz memory. After each 35-second wait the service was inactive with a successful result, PID 0 and no system-bus name owner. A separate installed-entry-point check confirmed registration with GNOME Shell’s watcher and the four states, both clocks and AC power in the exported DBusMenu. Installed Python sources, launch and policy files, icon and desktop entry matched the reviewed checkout.

| Validation scope | Status |
| --- | --- |
| Reference hardware | CLI reads and historical manual state transitions verified. [Hardware validation](validation.md) |
| Real desktop | Owner-confirmed on the Arch GNOME Wayland and AppIndicator combination above. |
| Protocol behavior | Automated tests with a simulated watcher on a private broker. |
| Other desktop environments | KDE Plasma, Niri, Hyprland, Sway, XFCE, other hosts and X11 remain unverified for real rendering. [Preliminary setup](installation.md#other-desktop-hosts) |

## Automated checks

Run `PYTHONPATH=src python3 -m unittest discover -s tests -v`. The applet tests use a private Unix broker, a simulated KDE watcher, a mocked snapshot service, and mocked local hardware. They cover register/re-register, no watcher, disconnect, icon/tooltip, layout and revisions, device separation, invalid events and data, Refresh, Quit, stale status and debouncing. A graphical host is unnecessary.

## Local Arch build

The [canonical Arch procedure](installation.md#full-arch-installation) reproduces the package from an allowlisted source archive. A fresh ordinary-user build passed source verification and archive inspection without installation. Release 3 preserves the same system service, policy and launcher, and adds the tray entry point, two modules, hicolor SVG and desktop entry. The Python wheel declares PyGObject as an optional `applet` extra. The Arch bundle already depends on the system Gio binding for the status service.

The original inspected and installed archive was `nouveau-power-status-0.1.0-3-any.pkg.tar.zst`, 86,390 bytes. SHA-256 `254a80f5722fcfef0bd14eb975c7f5a9b5e44af372f97eeb289eb3b1c5696f39`.

## Reference measurements

On the Arch MacBook with a simulated watcher on a private session bus, the running applet used the existing installed read-only service over the real system bus. The first snapshot showed the GeForce GT 750M Mac Edition at `0000:01:00.0`, active `07`, AC and DC `07`, 405 MHz core, 837 MHz memory, AC power and a 55 °C hwmon reading. No desktop rendering was exercised.

| Measurement | Observed |
| --- | --- |
| Applet process start to watcher registration | 141.3 ms |
| Applet process start to first real snapshot visible through DBusMenu | 331.1 ms |
| Applet steady process sample | One process, five threads, 34,708 KiB RSS and 20,747 KiB PSS |
| Applet CPU while waiting for idle service exit | Zero additional CPU ticks during about 30 seconds at 100 ticks/second |
| Warm manual Refresh event to parsed real snapshot | 22.5 ms |
| Cached menu layout while a refresh was in progress | 9.0 ms round trip |
| Service lifetime while applet remained running | Exited after 30.27 seconds; no restart over the following two idle seconds |
| Manual refresh after idle exit | Reactivated the service; Quit terminated the applet cleanly |

All 48 tests passed in the simulated-watcher phase and again during GNOME acceptance. During the earlier measurements, release 2 supplied the installed system service and GNOME Shell had no active AppIndicator watcher. The owner later tested the installed release-3 applet in the real session as recorded above.
