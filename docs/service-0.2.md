# Nouveau Power 0.2 read-only service foundation

The optional Gio service exports a scoped status snapshot. The dependency-free CLI and existing debugfs permissions are unchanged. The foundation has no GPU writer import, write method or write-action policy. Nothing in `packaging/` is installed or activated by the Python wheel.

## Wire contract

- Well-known name `io.github.badorius.NouveauPower`
- Object `/io/github/badorius/NouveauPower`
- Interface `io.github.badorius.NouveauPower1`
- Method `GetSnapshot()` with no arguments, returning `a(sas(sss)sa{su}s)`
- The canonical introspection XML is in `src/nouveau_power/privileged_service.py`

Each device row contains a full validated PCI address, advertised hexadecimal state IDs, a tuple of active/AC/DC selections, the power source, actual named clock readings as unsigned MHz, and a result code. Empty strings mean unreported and missing clock keys mean unavailable. The power source is `AC`, `DC` or `--` when reported. `auto` is applicable to AC/DC selection only. An empty array indicates no discovered GPU. Temperature remains an unprivileged hwmon read on the client side.

A row is `ok` for a parsed interface, `unavailable` for an I/O failure such as a removed GPU, or `unsupported` for incompatible or out-of-range data. Failure rows contain no state or clock data. The existing parser bounds the table to 64 KiB and enforces hexadecimal IDs. The service caps snapshots at 32 devices, with up to 32 actual clock entries of at most 32 characters per device. Global errors end in `.Error.AccessDenied`, `.Error.Busy` or `.Error.Unavailable` under the interface namespace. Error replies contain no raw kernel data, paths or stack traces.

## Authorization and lifecycle

The sole caller identity is the unique sender supplied by Gio on the authenticated system bus. `CheckAuthorization` receives this sender as a `system-bus-name` subject, the fixed read action, empty details and zero flags. The implementation opens no debugfs file before an affirmative non-challenge decision. It does not derive authorization from an environment variable or an asserted PID, UID or session. A denied, ambiguous, malformed, timed-out or unavailable authority response fails closed. Routine reads never invoke an authentication agent. Before collection the broker must confirm the same unique sender still owns its connection. The owner-approved policy accepts a noninteractive Polkit grant without direct logind attribution or ProcessFD. It includes the verified same-UID SSH-origin user-manager grant and makes no desktop-origin guarantee. Existing Polkit defaults and administrator policy overrides apply. Future writes require a separate security review, a distinct action and explicit administrative authentication. [Polkit Authority interface](https://polkit.pages.freedesktop.org/polkit/eggdbus-interface-org.freedesktop.PolicyKit1.Authority.html)

Only one read is admitted at a time. Additional requests receive Busy and are neither queued nor sent to Polkit. Authorization is asynchronous with a three-second timeout. The code watches the caller's unique bus name, cancels an outstanding check if it disappears, and ignores late grants. A hardware read already started after authorization can finish but never goes to another connection. Hardware I/O runs on one worker, separate from the D-Bus loop. There is no polling, write fallback or automatic retry.

The service exits after 30 seconds idle. The name is acquired without replacement or queuing. Closing the service bus stops the loop and the process releases its connection. Startup failures return nonzero with a log entry. The unit has a bounded stop timeout for a worker stuck in kernel I/O. Such an operation can outlast the client and is not guaranteed to be interruptible. The unit is proposed for activation only, with no install target or restart loop.

## Arch package and validation runbook

See the [installation security review and runbook](service-installation-0.2.md) for trusted paths, the planned local package build, effective authorization rules, and validation and removal commands. The 0.2.0b.1 changes do not install or activate the service on the reference machine.

The [0.2.0b.2 pre-install baseline](service-installation-0.2.md#020b2-pre-install-baseline) records source validation and current host evidence. An installed snapshot and lifecycle measurements remain pending.

The [installed 0.2.0b.2 trial](service-installation-0.2.md#020b2-installed-validation) confirmed activation with zero effective and bounding capabilities and clean idle exit. GNOME Terminal and the tested GIO desktop-entry launch received a Polkit grant but were denied by the direct graphical session gate. An eligible live snapshot, sandbox debugfs access and a supported desktop launch path remain unverified. Keep these as applet integration gates.

The [desktop authorization review](service-authorization-0.2.md) records the verified same-UID SSH distinction. Polkit denied the direct SSH caller and granted a caller launched from that SSH login through the per-user manager. The installed direct-origin gate denied the latter. This read-only expansion is intentional and approved for release 2. See the [policy decision](service-authorization-0.2.md).

The [release-2 installed trial](service-installation-0.2.md#release-2-installed-acceptance) verified successful snapshots from GNOME Terminal, a Gio-launched desktop entry and the local systemd user manager. The read-only snapshot agreed with the owner’s CLI and raw debugfs readings. The service had zero effective and bounding capabilities and exited cleanly after idle, with successful reactivation.

The owner repeated the SSH probes with release 2. Direct SSH was denied by Polkit, while the same-UID SSH-origin user-manager process returned a snapshot after a grant. This matches the approved read policy. The installed reference-system acceptance checks close 0.2.0b.2 and clear the read-only applet phase.
