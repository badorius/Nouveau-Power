# Hardware validation

## Reference system

The project began on an Apple MacBook Pro Retina 15-inch, Mid 2014 (MacBookPro11,3), with an NVIDIA GeForce GT 750M (Kepler GK107), Arch Linux, the Nouveau kernel driver, Mesa and GNOME Wayland.

The project brief records successful **manual reclocking** through `/sys/kernel/debug/dri/0000:01:00.0/pstate`.

| P-State | Core maximum | Memory | Glmark2 score |
| --- | ---: | ---: | ---: |
| 07 | 405 MHz | 838 MHz | 788 |
| 0a | 925 MHz | 1560 MHz | 1678 |
| 0e | 925 MHz | 4000 MHz | 3015 |
| 0f | 925 MHz | 5016 MHz | 3418 |

The highest tested state scored about 334% higher than the lowest. The benchmarks were obtained through manual Nouveau reclocking before Nouveau Power was implemented.

## Discovery and dry-run results

| Check | Result on the reference machine |
| --- | --- |
| Unprivileged discovery | Detected the Nouveau PCI GPU at `0000:01:00.0`. Debugfs access was denied. |
| Unprivileged status | Read `temp1` at 51 °C despite debugfs denial. |
| Privileged list | Advertised `07` at 270–405 MHz core and 838 MHz memory, and `0a`, `0e` and `0f` at 270–925 MHz core with 1560, 4000 and 5016 MHz memory respectively. |
| Privileged status | AC power, active state unknown, AC and DC selections unreported, 405 MHz core, 680 MHz memory and 51 °C. |
| Privileged dry run | Validated `0e` against the reference GPU’s PCI-addressed debugfs table. |

## Live validation with Nouveau Power

On the same reference system, Nouveau Power successfully requested `0e` from the initial boot configuration and then lowered the GPU to `07`. The application’s status output matched the raw Nouveau debugfs interface.

| Parameter | Initial boot | P-State `0e` | P-State `07` |
| --- | --- | --- | --- |
| Active P-State | Unknown | `0e` | `07` |
| GPU core | 405 MHz | 925 MHz | 405 MHz |
| Memory | 680 MHz | 4000 MHz | 837 MHz |
| GPU temperature | 55 °C | 62 °C | 64 °C |
| AC selection | Unreported | `0e` | `07` |
| DC selection | Unreported | `0e` | `07` |

The temperature values are instantaneous measurements. Sustained thermal stability remains untested. The measured `07` memory clock was 837 MHz, while the advertised value was 838 MHz. Selecting `07` did not restore the initial 680 MHz boot memory clock or the initial unreported AC and DC selections.

The supplied filtered kernel log included:

```text
Direct firmware load for nouveau/nve7_fuc084 failed with error -2
Direct firmware load for nouveau/nve7_fuc084d failed with error -2
msvld: init failed, -19
```

These messages appear related to video decoding firmware initialization. The supplied filtered log showed no reclocking-related errors, GPU faults or timeouts.

## Live validation through the applet

On 2026-12-25 the owner made two transitions from the tray applet on the same reference system. The machine ran the installed Arch package `nouveau-power-status 0.1.0-5` with kernel `7.3.8-arch1-1`, systemd 263-1, polkit 128-2 and GNOME Shell 51.2 on Wayland. [P-State changes were enabled](installation.md#enable-p-state-changes) for `0000:01:00.0`. The GPU started in its boot configuration, with an unknown active state, 405 MHz core and 680 MHz memory on AC power.

| Request | Authorization | Kernel write | Driver readback |
| --- | --- | --- | --- |
| `0f` | Granted | Accepted | Confirmed active |
| `07`, 20 seconds later | Granted | Accepted | Confirmed active |

The results come from the service journal. A read after the second transition reported active, AC and DC `07`, 405 MHz core, 837 MHz memory and 57 °C. The kernel log had no entries during the test. Pacman reported zero altered package files, and the service had an empty capability set, a read-only `/sys` bind and one writable path, the `pstate` file of this GPU.

The clocks and temperature in `0f` were not recorded. Cancelling the authentication prompt from the applet, changes on battery power, and the sandbox validation script on release 5 have not been tested.

## Wheel validation

The v0.1.0 wheel was built with setuptools in an isolated environment and installed into a separate clean environment. The archive contained only the CLI modules, distribution metadata and the GPL-3.0 license. With the checkout off the import path, the installed CLI displayed help and version 0.1.0, discovered the reference GPU and reported 57 °C through hwmon. The session’s existing permissions denied access to debugfs. This installed-wheel check used read-only commands.

## Interpreting the boot state

Each hexadecimal row advertises a selectable state and its clock ranges. On those rows, `AC` and `DC` mark the configured user selections for each power source. The asterisk marks the state tracked as active by the driver. The final row’s `AC:`, `DC:` or `--:` header reports the power source, and its values are the actual reported clocks. A final-row AC or DC marker indicates that the driver reported an automatic selection for that source. [Nouveau debugfs formatter](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/nouveau/nouveau_debugfs.c#L95) · [Nouveau clock reads](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/nouveau/nvkm/engine/device/ctrl.c#L98)

Nouveau initializes its active state and default AC/DC user selections to `-1` on this clock management path. Without an explicit selection or an override, the driver can report clocks with no asterisk or selection markers. That is consistent with the observed boot table. The CLI correctly reports the active state as unknown and the selections as unreported. The 405 MHz core reading alone cannot identify a P-State, and the reference 680 MHz memory reading differs from the advertised 838 MHz for `07`. The previous manual selection of `0f` produced `AC DC *` on its row and reported 925 MHz core and 5016 MHz memory. [Nouveau clock initialization and state selection](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/nouveau/nvkm/subdev/clk/base.c#L589)

## Permissions and read-only checks

Use `nouveau-power list` and `nouveau-power status --gpu PCI_ADDRESS` to discover a GPU and inspect its state. On the reference machine, the exact read-only command to inspect the raw table with existing administrator authorization is:

```sh
sudo -- /usr/bin/cat /sys/kernel/debug/dri/0000:01:00.0/pstate
```

The development checks used `sudo env PYTHONPATH=src python -m nouveau_power`. This form is for trusted local development only. It executes code and imports modules from the checkout as root. A user-writable checkout can change between review and execution, and a writable import path allows code substitution. For elevated validation use a reviewed installation and Python environment under administrator control. Production privilege separation for the unprivileged applet is planned for 0.2.0. Keep debugfs permissions and system authorization policy as configured.

## Manual live validation

Run this procedure only after explicitly authorizing a hardware change. Reclocking can cause graphical corruption or GPU hangs. Use a reviewed installation and an authorized session with debugfs access for the `nouveau-power` commands.

1. Run `nouveau-power list --gpu 0000:01:00.0` and `nouveau-power status --gpu 0000:01:00.0`. Record the initial state, the AC and DC selections, both clock readings and temperature. Record the current time for the kernel log check.
2. Run `nouveau-power set 0e --gpu 0000:01:00.0 --dry-run`. Confirm that `0e` is listed and that the dry run resolves to the intended GPU.
3. Request the intermediate state with `nouveau-power set 0e --gpu 0000:01:00.0`.
4. Run `nouveau-power status --gpu 0000:01:00.0` again. Confirm the reported selection, check the active marker if available, and record actual core and memory readings and temperature. The clocks can differ from advertised limits.
5. Check Nouveau messages from the test window with `journalctl -k --since "YYYY-MM-DD HH:MM:SS" --grep=nouveau`, substituting the recorded start time. Look for reclocking errors, timeouts or resets.
6. Restore a known lower advertised state with `nouveau-power set 07 --gpu 0000:01:00.0` and check `status` again. An explicit `07` request may leave a different driver policy and clocks than the initial boot state. If exact restoration matters, arrange the system’s existing reset procedure before testing.

## Interfaces and limits

The CLI reads the PCI device’s sysfs `driver` link and `class` attribute. For numbered debugfs it also reads the device’s primary `drm/cardN` entry and verifies the matching DRM `name` file. The PCI-addressed directory takes precedence. The debugfs root, device directory and leaf are opened without following symbolic links at those components. The opened descriptors pin the target for the operation. [Numbered DRM device identity](https://github.com/torvalds/linux/blob/v6.1/drivers/gpu/drm/drm_debugfs.c#L48)

`list`, `status` and dry-run open `pstate` read-only. `status` also reads sysfs `hwmon/hwmon*/name`, `temp*_input` and optional `temp*_label`. The isolated writer requests a read/write descriptor, validates a fresh table and sends one hexadecimal request through the same descriptor. An unqualified Nouveau request currently sets both the AC and DC selections. An error or short write fails the command without a fallback write. Device removal or driver state changes can still cause kernel errors or affect readback. A successful request alone establishes kernel acceptance. Use `status` for driver-reported state.

Debugfs is an unstable kernel interface. The available attributes and behavior depend on the driver and hardware. Unsupported tables or inaccessible interfaces produce errors. The CLI exits with 0 for success, 1 for an operational error and 2 for invalid usage. Status can display a temperature with exit code 1 when the P-State table is inaccessible.
