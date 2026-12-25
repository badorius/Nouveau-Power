# Install Nouveau Power

Choose the standalone CLI for direct inspection, or the local Arch package for the CLI, desktop applet and on-demand system service. Start with the hardware checks below. The Arch recipe builds an experimental package from reviewed source. The upstream CLI wheel is version 0.1.0.

## Hardware prerequisites

Use a Linux system with an NVIDIA display GPU bound to Nouveau. Run `lspci -nnk -d 10de:` and look for `Kernel driver in use: nouveau` on the display controller. The list of candidate kernel modules alone does not establish which driver is bound. On Arch, `lspci` is provided by `pciutils`.

Nouveau must expose a readable P-State table in debugfs to report performance states. Check for the mount with `findmnt /sys/kernel/debug`. Once the CLI is installed, use `nouveau-power list --gpu PCI_ADDRESS`, substituting the full address shown by `nouveau-power list`. If debugfs denies access, repeat the read with an existing administrator authorization and the reviewed executable. An administrator can also inspect `/sys/kernel/debug/dri/<PCI-address>/pstate` or the numbered DRM directory for that device. Match the directory's `name` entry to the PCI device before inspecting a numbered interface.

The application discovers the bound GPU and parses the table the driver exposes. The driver and hardware determine whether the interface exists, which states it advertises, and whether a manual request can be applied. Support for reading temperatures through hwmon is independent of debugfs. Manual reclocking was verified on the MacBookPro11,3 with a GeForce GT 750M. Check [hardware validation and limitations](validation.md) before considering any state change.

## Software prerequisites

| Component | Requirements and purpose | Arch packages |
| --- | --- | --- |
| Standalone CLI | Python 3.10+ and its standard library. The wheel installation uses venv and pip. | `python`, with `python-pip` available when pip is needed separately |
| Applet | Python, PyGObject and Gio/GLib for the session bus, menu and asynchronous status requests. Requires a session bus and a compatible StatusNotifierItem and DBusMenu host. | `python`, `python-gobject`, `glib2`, `dbus`, and the selected desktop tray host |
| Status service | Python and Gio/GLib for typed D-Bus requests, the system bus, Polkit for caller authorization and systemd for activation and confinement. | `python`, `python-gobject`, `glib2`, `dbus`, `polkit`, `systemd` |
| Build | Standard Arch build tools including fakeroot, makepkg from pacman, a wheel builder, wheel installer and setuptools 77+. Git obtains the checkout. | `base-devel`, `pacman`, `python-build`, `python-installer`, `python-setuptools`, `git` |
| Optional diagnostics and tests | `lspci` for PCI identification, `curl` for the upstream GNOME extension alternative. Fixture tests use Python's unittest, Gio/GLib and a private Unix socket with the reference `dbus-daemon`. | `pciutils`, `curl`, `python-gobject`, `glib2`, `dbus` |

The operating system normally supplies the kernel driver, sysfs, systemd and the system D-Bus infrastructure. Use the distribution's configured bus implementation. The reference Arch machine uses `dbus-broker` and `dbus-broker-units`. Install the runtime dependencies before building because makepkg checks them as well as the build dependencies. A GNOME session requires a tray extension as described below. Neither the CLI nor applet imports a GTK or Qt toolkit. The optional `hwdata` PCI database provides friendly model names. The applet always identifies devices by PCI address.

## CLI only

Obtain the trusted `nouveau_power-0.1.0-py3-none-any.whl` artifact and run from its directory as an ordinary user.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --no-index --no-deps ./nouveau_power-0.1.0-py3-none-any.whl
.venv/bin/nouveau-power --version
.venv/bin/nouveau-power list
.venv/bin/nouveau-power status
```

If the wheel artifact is unavailable, obtain the source as described below, check out tag `v0.1.0` and use the CLI directly. With a source checkout, use `PYTHONPATH=src python3 -m nouveau_power status` for an unprivileged source run. The CLI accesses debugfs directly even when the optional service is installed. `list`, `status` and `set --dry-run` use read-only access. Keep the system's debugfs permissions and use the unprivileged applet for authorized status where available. For administrator diagnostics, use a trusted installation with administrator-controlled executable and module paths. Avoid running a user-writable checkout or virtual environment as root.

## Full Arch installation

Start with an up-to-date Arch system and a normal desktop login. Use the configured package databases and perform a supported full upgrade separately if they are stale. Run package installation commands with administrator authorization. Run source preparation, `makepkg` and archive inspection as an ordinary user.

```sh
sudo pacman -S --needed base-devel git
sudo pacman -S --needed python-build python-installer python-setuptools
sudo pacman -S --needed python python-gobject glib2 dbus polkit systemd
git clone https://github.com/badorius/Nouveau-Power.git
cd Nouveau-Power
```

Use a reviewed revision containing the PKGBUILD, applet modules and desktop assets. Commit `46f20da` builds the validated read-only package `0.1.0-3`. Package `0.1.0-5` adds P-State selection and a recursive read-only sysfs bind, and was [verified on the reference system](validation.md#live-validation-through-the-applet). Use the reviewed checkout to build it. It ships without writable device paths, so P-State changes stay disabled until you [enable them](#enable-p-state-changes). If the branch you cloned predates the applet, obtain the reviewed applet checkout or patch from the maintainer before proceeding. Record its revision and any reviewed patch used to produce the checkout.

From the repository root, run the following in a Bourne-compatible shell. Each attempt creates a fresh build directory under `$HOME/nouveau-power-builds`. The source archive admits only the inputs needed by the package. Its generated checksum is checked by makepkg and identifies that local input.

```sh
mkdir -p "$HOME/nouveau-power-builds"
build_dir=$(mktemp -d "$HOME/nouveau-power-builds/build.XXXXXX")
source_dir="$build_dir/nouveau-power-source"
mkdir -p "$source_dir/src/nouveau_power"
cp README.md LICENSE pyproject.toml "$source_dir/"
install -m 644 src/nouveau_power/*.py "$source_dir/src/nouveau_power/"
cp -R packaging "$source_dir/"
tar -C "$build_dir" -czf "$build_dir/nouveau-power-source.tar.gz" nouveau-power-source
cp packaging/arch/PKGBUILD "$build_dir/PKGBUILD"
cd "$build_dir"
makepkg -g >> PKGBUILD
makepkg --verifysource
makepkg
package=$(makepkg --packagelist)
printf '%s\n' "$package"
pacman -Qip "$package"
pacman -Qlp "$package"
sha256sum "$package"
```

Inspect the archive's package name and release and confirm it contains both launchers, the Python modules, service launcher and unit, system D-Bus activation descriptor and policy, Polkit policy, desktop entry and icon. Retain the package path and digest with the material you reviewed. This digest identifies a build artifact. Local builds can produce different bytes with different tooling or timestamps.

In the same shell, after inspection and owner approval, install that exact file. For an upgrade from release 3, quit the applet and wait for an inactive service with PID 0 first. Pacman replaces the service, policy and applet together. Verify the installed configuration before relaunching.

```sh
sudo pacman -U "$package"
pacman -Qkk nouveau-power-status
command -v nouveau-power-applet
systemctl cat nouveau-power-status.service
systemctl show nouveau-power-status.service -p UnitFileState -p ActiveState -p MainPID
cat /usr/share/dbus-1/system-services/io.github.badorius.NouveauPower.service
busctl --system --activatable list | grep -F io.github.badorius.NouveauPower
pkaction --action-id io.github.badorius.nouveaupower.read-status --verbose
```

Check for zero altered package files. The descriptor must point to `nouveau-power-status.service`, whose static unit uses `Type=dbus` and `BusName=io.github.badorius.NouveauPower`. The read action defaults are `no/no/yes` for any, inactive and active callers respectively. Leave the unit static for on-demand activation. For release 4 or later also run `pkaction --action-id io.github.badorius.nouveaupower.set-pstate --verbose` and check `no/no/auth_admin`. Use the [automated sandbox validation](service-installation-0.2.md#automated-sandbox-validation) from an ordinary desktop terminal before considering any state selection. Standalone interactive authorization succeeded on the reference installation. Cancelling the prompt from the applet has not been tested. [Owner-confirmed results](service-installation-0.2.md#owner-confirmed-administrative-authorization) If the installed files are correct but systemd or the broker still has stale metadata, see the activation diagnostics below.

## Enable P-State changes

The packaged service is read-only. Selecting a P-State in the applet fails until an administrator allows the service to write the `pstate` file of a specific GPU. This command needs release 5 or later, a bound Nouveau GPU and mounted debugfs.

```sh
sudo /usr/lib/nouveau-power/pstate-access.py enable
```

With several Nouveau GPUs, add `--gpu PCI_ADDRESS` and repeat it for each GPU to enable. Running `enable` again replaces the previous selection. The command does the following:

1. Checks that each GPU is bound to Nouveau, advertises P-States and has a debugfs directory named after its PCI address. It refuses numbered DRM directories because their numbers can be reassigned.
2. Writes `/etc/systemd/system/nouveau-power-status.service.d/50-nouveau-pstate.conf` with one `ReadWritePaths=` entry per GPU. It refuses to replace or remove a file it did not create.
3. Reloads systemd and stops the service, which starts again on the next request.

It never changes a P-State. The setting survives reboots and package upgrades. Every change from the applet still asks for administrator authentication.

Reclocking can cause graphical corruption or hang the GPU. Save your work before the first change. In the applet, choose a P-State, authenticate, reopen the menu and check that the state is marked active. A selection applies to both AC and battery power.

Return to the read-only service at any time. This leaves the current P-State as it is.

```sh
sudo /usr/lib/nouveau-power/pstate-access.py disable
```

## GNOME tray host

GNOME Shell needs a compatible host to render the applet's StatusNotifierItem icon and DBusMenu. The AppIndicator and KStatusNotifierItem Support extension provides that host. AppIndicator v66 from Arch package `1:66-1` was verified with GNOME Shell 51.2 on Wayland. Check the extension's declared Shell compatibility before installing it on another GNOME version. [Arch package](https://archlinux.org/packages/extra/any/gnome-shell-extension-appindicator/) · [v66 metadata](https://raw.githubusercontent.com/ubuntu/gnome-shell-extension-appindicator/v66/metadata.json)

Use your distribution's package where available. On Arch:

```sh
sudo pacman -S --needed gnome-shell-extension-appindicator
```

As a per-user alternative, install a compatible upstream release. Upstream v66 lists Shell versions 45 through 51. The upstream ZIP is an alternative to the package-managed copy. The reference acceptance used the Arch package. [Upstream v66](https://github.com/ubuntu/gnome-shell-extension-appindicator/releases/tag/v66)

```sh
curl -fL 'https://github.com/ubuntu/gnome-shell-extension-appindicator/releases/download/v66/appindicatorsupport%40rgcjonas.gmail.com.zip' \
  -o /tmp/appindicator-v66.zip
gnome-extensions install /tmp/appindicator-v66.zip
```

Run the following as the desktop user inside GNOME. If a newly installed extension is absent from the list on Wayland, log out and back in, then enable it. Confirm `Enabled: Yes`, `State: ACTIVE` and an owned watcher before launching.

```sh
gnome-extensions list
gnome-extensions enable appindicatorsupport@rgcjonas.gmail.com
gnome-extensions info appindicatorsupport@rgcjonas.gmail.com
busctl --user list | grep -i StatusNotifier
nouveau-power-applet
```

`No compatible StatusNotifierWatcher registered the applet` means the applet could not register with a session tray host during startup. Check that the host is running in the same login session and has a tray enabled.

## Other desktop hosts

These setups are preliminary and still need real desktop acceptance. Check for the watcher and run the first-launch checklist on each.

| Desktop | Setup |
| --- | --- |
| KDE Plasma | Enable the panel's System Tray widget and check its item visibility settings. |
| Niri | Start Waybar in the Niri session and add `"tray"` to the chosen bar's modules. |
| Hyprland | Start Waybar in the Hyprland session and add `"tray"` to the chosen bar's modules. |
| Sway | Start Waybar in the Sway session and add `"tray"` to the chosen bar's modules. |
| XFCE | Add the panel's Status Tray Plugin with StatusNotifierItem support. |
| Other hosts | Use a tray host supporting the KDE watcher, StatusNotifierItem and DBusMenu on the same session bus. |

[Waybar tray module](https://man.archlinux.org/man/extra/waybar/waybar-tray.5.en)

## First launch and validation

1. Run `nouveau-power-applet` as the ordinary desktop user. Locate its tray icon and open the menu using the panel's supported click.
2. Check the GPU PCI address and available model name, advertised states, active P-State, actual GPU and memory clocks, temperature and power source. Values depend on what the driver and hwmon report. For this read-only check, inspect the state rows without selecting them. Release 3 renders them as informational.
3. Choose **Refresh**. The menu should stay responsive. With an affirmative Polkit read decision it updates without an authentication prompt.
4. Close the menu and wait at least 35 seconds without refreshing. Verify that the service is inactive and its main PID is zero while the applet stays in the tray. Refresh again to verify on-demand reactivation.
5. Choose **Quit**. Confirm that the panel icon disappears and the session-bus name has no owner.

```sh
systemctl show nouveau-power-status.service -p ActiveState -p MainPID
busctl --user call org.freedesktop.DBus /org/freedesktop/DBus \
  org.freedesktop.DBus NameHasOwner s io.github.badorius.NouveauPower.Applet
```

## Troubleshooting

| Symptom | Read-only checks and interpretation |
| --- | --- |
| No compatible GPU or Nouveau not loaded | Check `lspci -nnk -d 10de:` and `nouveau-power list`. A different bound driver requires evaluation at the distribution level. |
| Missing pstate interface | Check `findmnt /sys/kernel/debug`, the device's Nouveau binding and the matching DRM debugfs directory with existing authorization. A GPU can work with Nouveau while its P-State interface is unavailable. |
| Debugfs permission denied in the CLI | Check the mount and permissions with `findmnt /sys/kernel/debug` and an authorized administrator's `namei -l` on the relevant path. Prefer the applet for status. Keep debugfs permissions intact. |
| Missing watcher | Use `busctl --user list \| grep -i StatusNotifier` in the desktop session and verify its tray host. |
| AppIndicator installed but disabled or incompatible | Use `gnome-shell --version` and `gnome-extensions info appindicatorsupport@rgcjonas.gmail.com`. Compare the version with `metadata.json` in the reported extension path. On Wayland a newly installed extension may need a fresh session. |
| Missing Polkit authority or authorization denied | Inspect `systemctl status polkit.service`, `busctl --system list` for `org.freedesktop.PolicyKit1`, and the registered action using `pkaction`. Retry from the active desktop user session after resolving the cause. The service fails closed when the authority cannot grant the read. |
| Activation failure or timeout | Check `systemctl status nouveau-power-status.service`, `journalctl -b -u nouveau-power-status.service`, the descriptor and `busctl --system --activatable list`. Journal access can require authorization. An administrator can reload systemd metadata with `sudo systemctl daemon-reload` and stale bus policy with `sudo busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig` after confirming the installed files. A timeout can occur during activation, authorization or kernel I/O. |
| Busy | The service admits one request at a time. Wait for the current request to finish and retry Refresh once. |
| Missing temperature | Inspect `nouveau-power status` and the selected GPU's sysfs hwmon entries. A GPU can have debugfs state data without exposing a usable temperature sensor. |
| Unknown active P-State | Inspect authorized CLI status. The driver can report clocks without an explicit active state. Clock readings alone cannot identify it. |
| Authentication incomplete or cancelled | Check the graphical session agent. A challenge without an affirmative grant leaves the state unchanged. Use the independent Polkit check in the staged validation to diagnose prompts. |
| `P-State changes are not enabled` | [Enable P-State changes](#enable-p-state-changes) for the GPU. If they are already enabled, compare the GPU address with `systemctl show nouveau-power-status.service -p ReadWritePaths`. |
| Write result uncertain | Choose Refresh to recover the verified status before trying again. Check `journalctl -b -u nouveau-power-status.service` for the recorded write outcome. |
| Stale snapshot | The applet retains its last verified data after a failed read. Check the on-demand unit and authority, then choose Refresh after resolving the cause. |
| Package installation failure | Confirm the absolute archive path, digest and package metadata with `sha256sum` and `pacman -Qip`. Check file conflicts with `pacman -Qo PATH`. Resolve dependency or ownership issues before retrying. Avoid forced overwrites or partial upgrades. |

## Uninstallation

Quit the applet. If you enabled P-State changes, run `sudo /usr/lib/nouveau-power/pstate-access.py disable` first, because pacman does not remove that administrator configuration. Then remove the Arch package with `sudo pacman -R nouveau-power-status`. Pacman removes the CLI, applet entry point, icon and desktop entry, the privileged launcher and systemd unit, the system D-Bus activation descriptor and policy, and the Polkit policy. Verify with `pacman -Q nouveau-power-status`, `busctl --system --activatable list` and `pkaction`. If manager metadata is stale, use the reload commands above. Review separately any administrator-created overrides. To roll back release 4 or 5, quit the applet, disable P-State changes if enabled, wait for the unit to exit, then install the previously inspected release-3 archive with pacman and verify its integrity and registered read action.

For CLI-only use, deactivate the virtual environment if active and delete the dedicated `.venv` directory after confirming its location. Local build directories can be removed separately.

Keep AppIndicator if any other application relies on it. If you choose to remove it, disable it using `gnome-extensions disable appindicatorsupport@rgcjonas.gmail.com`. Remove a package-managed copy with `sudo pacman -R gnome-shell-extension-appindicator`, or a per-user copy with `gnome-extensions uninstall appindicatorsupport@rgcjonas.gmail.com`. Check `gnome-extensions info` and `pacman -Qo` on its metadata first to select the correct method.
