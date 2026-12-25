# Nouveau Power 0.2 system service

The optional Gio service exports a scoped status snapshot and an experimental manual P-State request. Local Arch release 3 provides reads. Release 4 adds the write API and policy. Release 5 adds a recursive read-only sysfs bind and the command that [enables P-State changes](installation.md#enable-p-state-changes). Writes through the installed release-5 service were verified on the reference system. [Applet validation record](validation.md#live-validation-through-the-applet) The Python wheel installs neither system activation files nor Polkit policy.

## Wire contract

- Well-known name `io.github.badorius.NouveauPower`
- Object `/io/github/badorius/NouveauPower`
- Interface `io.github.badorius.NouveauPower1`
- Method `GetSnapshot()` with no arguments, returning `a(sas(sss)sa{su}s)`
- Method `SetPState(pci_address, state)` with input signature `ss`, returning `sa(sas(sss)sa{su}s)`
- The canonical introspection XML is in `src/nouveau_power/privileged_service.py`

Each device row contains a full validated PCI address, advertised hexadecimal state IDs, a tuple of active/AC/DC selections, the power source, actual named clock readings as unsigned MHz, and a result code. Empty strings mean unreported and missing clock keys mean unavailable. The power source is `AC`, `DC` or `--` when reported. `auto` is applicable to AC/DC selection only. An empty array indicates no discovered GPU. Temperature remains an unprivileged hwmon read on the client side.

A row is `ok` for a parsed interface, `unavailable` for an I/O failure such as a removed GPU, or `unsupported` for incompatible or out-of-range data. Failure rows contain no state or clock data. The existing parser bounds the table to 64 KiB and enforces hexadecimal IDs. The service caps snapshots at 32 devices, with up to 32 actual clock entries of at most 32 characters per device. Global errors end in `.Error.AccessDenied`, `.Error.Busy` or `.Error.Unavailable` under the interface namespace. Error replies contain no raw kernel data, paths or stack traces.

## SetPState

The first input is a full lowercase PCI address, including domain and function. The second is exactly two hexadecimal digits, case-insensitive. The service validates syntax before contacting Polkit. After authorization it checks the caller's unique bus name, discovers the exact address when still bound to Nouveau, validates the DRM interface identity, and reads the current advertised table. The writer validates the state and performs one write on the same pinned descriptor. It rechecks caller ownership and the sysfs device and Nouveau binding immediately before issuing the write. Device paths and the payload format come from the implementation.

The first output is an outcome string. The second output is a snapshot array containing at most one row, for the selected GPU. A successful D-Bus reply means the write syscall accepted the complete request. The active state remains a separate observed property.

| Outcome | Device array |
| --- | --- |
| `confirmed` | One fresh row whose driver-reported active state matches the request. |
| `unconfirmed` | One fresh row with a different or unknown active state. |
| `unavailable` | Empty. Readback failed, changed identity or did not satisfy the snapshot bounds. |

Readback opens a fresh read-only stream and compares its device and inode with the descriptor used for the write and rechecks the sysfs device identity. A mismatch or a missing active marker does not trigger a retry. The immediate readback uses instantaneous hardware values. The configured AC and DC selections, reported active state and clocks can differ. The driver applies the requested selection to both AC and DC, so a high selection may persist on battery.

Write errors use the same `io.github.badorius.NouveauPower1.Error` namespace. Admission and authorization errors are `InvalidArgument`, `Busy`, `AccessDenied`, `Cancelled`, `AuthenticationRequired`, `AuthorityUnavailable` and `AuthorizationTimeout`. Hardware errors are `DeviceUnavailable`, `InvalidState` for an identifier no longer advertised, `WriteReadOnly` for EROFS, `WritePermissionDenied` for EACCES or EPERM, `WriteFailed` for a failed or short write and `Unavailable` for another operation failure. An incomplete write or a transport timeout can leave the outcome unknown. Refresh through the read method before deciding how to proceed.

## Authorization and lifecycle

The caller identity is the authenticated unique system-bus sender from Gio. Both methods pass it as the Polkit `system-bus-name` subject with empty details. Reads use `io.github.badorius.nouveaupower.read-status` and flags `0`. Writes use `io.github.badorius.nouveaupower.set-pstate` and flags `1` to allow interaction with the native agent. Default write policy is `no/no/auth_admin`. The service requires an affirmative grant without a challenge or dismissal. The read policy and administrator overrides continue to apply. An authentication challenge without a grant can indicate a missing agent. Polkit can classify some user-manager processes through the user's graphical session. A grant authorizes the operation under policy and provides no guarantee of original desktop launch. [Authorization behavior](service-authorization-0.2.md)

One operation is admitted across both methods. Overlap returns Busy before another authorization or hardware action starts. Worker I/O is outside the D-Bus main loop. Authorization has a three-second read timeout and a two-minute write timeout. On caller disappearance the service cancels an outstanding check by its generated cancellation ID, rejects late grants and rechecks broker ownership before the operation and before writing. There is a race after the last broker/device check. Once the write reaches the kernel it cannot be cancelled by D-Bus or applet exit. Readback can complete after the caller disconnects, and an external writer can race with the service.

The static unit activates on demand. The 30-second idle timer is paused while an admitted operation is pending and resumes after it finishes. The service exits on a closed system bus and releases its name. Kernel I/O may stall past the client timeout. The unit retains a bounded stop timeout. There is no polling or automatic retry.

## Service journal

The service writes standard Python logging records to the systemd journal. At INFO it logs startup, shutdown, idle expiration, admitted request totals and the write sequence. The write events carry the validated GPU address and P-State, authorization decision, open and write attempts, kernel outcome and readback result. Failures record the exception class and symbolic errno where available. Credentials, authorization IDs, sender names and exception text are omitted. Inspect records with `journalctl -b -u nouveau-power-status.service`. A temporary administrator-managed unit environment override with `NOUVEAU_POWER_LOG_LEVEL=DEBUG` enables per-read events when investigating idle behavior. Remove the override after diagnosing the issue.

The idle timer starts after activation and is rearmed after each admitted operation finishes. It is disarmed while authorization or hardware work is pending. Compare the logged idle interval with the service lifetime and read/write counters. Consecutive requests or a pending authorization can extend the lifetime past 30 seconds.

## Installation and validation

The [canonical installation guide](installation.md#full-arch-installation) covers the experimental Arch package. The [service review](service-installation-0.2.md) records trusted paths, service hardening, the release-1 trial and the evidence for adopting the approved release-2 policy.

The [release-2 installed trial](service-installation-0.2.md#release-2-installed-acceptance) verified successful snapshots from GNOME Terminal, a Gio-launched desktop entry and the local systemd user manager. The read-only snapshot agreed with the owner’s CLI and raw debugfs readings. The service had zero effective and bounding capabilities and exited cleanly after idle, with successful reactivation.

The owner repeated the SSH probes with release 2. Direct SSH was denied by Polkit, while the same-UID SSH-origin user-manager process returned a snapshot after a grant. This matches the approved read policy. The installed reference-system acceptance checks close 0.2.0b.2 and clear the read-only applet phase.

Release 3 uses the same service contract and policy. [Installed applet and service validation](applet-0.2.md#installed-reference-environment)
