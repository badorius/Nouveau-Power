# Nouveau Power read-only service · Arch installation review

This runbook prepares an owner-approved test installation. The files are staged in the repository. No system package, policy, unit or service has been installed or activated during this review.

## Security findings

| Severity | Finding and resolution |
| --- | --- |
| Medium | Polkit's systemd backend can use the UID's graphical session when it cannot associate the calling process directly. The previous review demonstrated an affirmative decision for an analogous installed action from a process with no direct logind session. That result cannot establish an active local GUI origin. The service now requires both Polkit's grant for the actual unique sender and independent provenance from broker-supplied `ProcessFD`. It checks that the original process is alive, that libsystemd identifies its direct active local X11 or Wayland session, and that the connection still owns its unique name before collecting data. No numeric PID fallback or caller-provided identity is used. |
| Medium | Python `-I` still loads system site hooks and editable-install `.pth` files. The staged unit now uses a fixed administrator-installed launcher with `-IBS`. It appends only Arch's fixed system site-packages directory without processing `.pth` files or site customization. The command cannot select a checkout or user venv. The packaged interpreter, module tree, native libraries and their ancestors must remain administrator-controlled. |
| Low | The staged unit previously retained root's default capability bounding set. It now requests an empty set and adds kernel module, tunable, cgroup and set-ID protections. The live mounted sandbox must still be verified before rollout. |

`GetSnapshot()` is the only project method. It calls discovery, opens the pinned interface with `O_RDONLY`, and calls the existing bounded parser. No write module, setter or arbitrary path comes into this call graph. Fixture tests verify the descriptor flags. The unit also mounts sysfs read-only in its own namespace. Authorization precedes hardware collection, and the reply goes only to the requesting unique name. There is one admitted request, no authorization backlog, a three-second Polkit timeout, and cancellation on caller disappearance. A kernel read already in progress may complete after disconnect. A hostile eligible user can keep requesting snapshots and prolong service lifetime, but cannot create an unbounded in-process queue. If abuse appears during testing, measure it before adding rate limits.

In the release-1 trial, the direct-origin gate excluded callers that have no provable graphical session, even when Polkit would authorize them under its fallback. Some GNOME terminal, desktop-entry and user-manager launch paths may fall into this category. This is a service-specific eligibility floor, not a claim that those processes are always unauthorized by Polkit. Administrator overrides can grant or deny the Polkit action for an otherwise eligible caller. They do not bypass the direct-origin floor. An untrusted same-user process can still ask a cooperating eligible process to act for it. No session mechanism proves human intent.

[Polkit policy defaults](https://polkit.pages.freedesktop.org/polkit/polkit.8.html) · [Polkit systemd session fallback](https://github.com/polkit-org/polkit/blob/main/src/polkitbackend/polkitbackendsessionmonitor-systemd.c) · [D-Bus process credentials](https://dbus.freedesktop.org/doc/dbus-specification.html) · [systemd execution controls](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html) · [Python startup flags](https://docs.python.org/3/using/cmdline.html#cmdoption-S)

## Dependencies and trusted paths

The reference host has `python` 3.14.10, `python-gobject` 3.58.1, `glib2` 2.90.2, `dbus` 1.16.4 with `dbus-broker` 37, `polkit` 128, `systemd` 262.2, `pacman` and `base-devel`. The current broker supplies `ProcessFD`. Release 2 no longer requires that credential or calls the libsystemd session API. The reference environment is missing package-build dependencies `python-build`, `python-installer` and `python-setuptools` (project minimum setuptools 77). The CLI's runtime dependencies are unchanged.

| Item | Trusted Arch path and permissions |
| --- | --- |
| Fixed interpreter | `/usr/bin/python3`, owned by root, executable, with a root-owned link target such as `/usr/bin/python3.14` |
| Privileged launcher | `/usr/lib/nouveau-power/status-service.py`, root:root, 0644. The interpreter executes this file directly. |
| Site modules and Gio | `/usr/lib/python3.14/site-packages/` for the currently installed Python, with the version derived from the fixed interpreter at runtime. Modules are root:root, 0644. Native extensions use distro package modes. Parent directories and symlink targets must be root-controlled and have no group or other write access. |
| Polkit action | `/usr/share/polkit-1/actions/io.github.badorius.nouveaupower.policy`, root:root, 0644 |
| System bus policy | `/usr/share/dbus-1/system.d/io.github.badorius.NouveauPower.conf`, root:root, 0644 |
| Activation descriptor | `/usr/share/dbus-1/system-services/io.github.badorius.NouveauPower.service`, root:root, 0644 |
| systemd unit | `/usr/lib/systemd/system/nouveau-power-status.service`, root:root, 0644 |

Use package-managed directories, normally mode 0755, and verify any site-specific ACLs, symlinks or drop-ins do not introduce writable ancestors. The fixed system-bus socket is `/run/dbus/system_bus_socket`; the unit does not inherit a caller's bus address.

## Hardening assessment

| Settings | Rationale and verification |
| --- | --- |
| `User=root`, empty `CapabilityBoundingSet` | On the host, `/sys/kernel/debug` is root:root mode 0700. UID 0 is the directory owner, so ordinary owner permission should suffice without `CAP_DAC_OVERRIDE`, `CAP_DAC_READ_SEARCH`, or `CAP_SYS_ADMIN`. This remains a hypothesis for live debugfs and kernel lockdown on the installed unit. Do not grant extra capabilities or change permissions if the test fails. |
| `NoNewPrivileges`, `RestrictSUIDSGID` | Prevent gains through exec and creation of set-ID paths. No subprocesses or privileged executable selection are needed. |
| `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes` | Restrict ambient filesystem access and writes, hide home directories, and isolate temporary paths. Production files live under `/usr`. |
| `ReadOnlyPaths=-/sys`, `ProtectKernelTunables=yes` | Explicitly make the hardware tree read-only for the service and protect kernel tunables. The app needs the existing mounted debugfs to remain visible and readable. Static unit validation does not establish this. |
| `ProtectKernelModules=yes`, `ProtectControlGroups=yes` | The service reads existing devices and session state. It has no module or cgroup management function. |
| `RestrictAddressFamilies=AF_UNIX` | Gio communicates with the local system broker and receives process FDs on that socket. No network access is needed. |
| `Type=dbus`, exact `BusName`, no install target or restart loop | systemd considers activation complete only when the name is acquired. The activation descriptor's standalone fallback fails. A 30-second idle timer releases the process. Kernel I/O may stall, so the unit has a bounded stop timeout. |

## Owner-approved installation procedure

Prefer a local `makepkg` package. Pacman owns every installed file and provides a single transaction for removal. A custom copying script makes ownership, upgrades and rollback harder to audit. The recipe is local only and must be reviewed together with the source. It installs the CLI and optional service as one **test package**. Check for an existing system package or unmanaged files at the destination before installation. If pacman reports a conflict, stop and inspect it rather than overwriting files.

**After explicit owner approval**, run from an administrator shell to install only the approved build tools and their required dependencies using the existing package databases:

```sh
pacman -S --needed python-build python-installer python-setuptools
```

If the existing databases or mirror contents are stale, stop and review the transaction separately. Do not refresh databases in isolation or proceed with a partial upgrade.

As a regular user in the reviewed checkout, build from an explicit source allowlist. The tar digest protects against a different archive being substituted after review. Building does not install the package or start the service.

```sh
stage=$(mktemp -d)
mkdir "$stage/nouveau-power-source"
cp README.md LICENSE pyproject.toml "$stage/nouveau-power-source/"
mkdir -p "$stage/nouveau-power-source/src/nouveau_power"
install -m644 src/nouveau_power/*.py "$stage/nouveau-power-source/src/nouveau_power/"
cp -R packaging "$stage/nouveau-power-source/"
tar -C "$stage" -czf "$stage/nouveau-power-source.tar.gz" nouveau-power-source
cp packaging/arch/PKGBUILD "$stage/PKGBUILD"
cd "$stage"
makepkg -g >> PKGBUILD
makepkg
makepkg --packagelist
pacman -Qlp "$(makepkg --packagelist)"
```

Record the exact absolute package path from `makepkg --packagelist` and review the manifest. Then use an administrator shell to install that reviewed file and reload unit metadata and bus policy. Polkit picks up the packaged action through its normal action directory. Do not start or enable the unit manually.

```sh
pacman -U /absolute/path/to/nouveau-power-status-0.1.0-1-any.pkg.tar.zst
systemctl daemon-reload
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig
pkaction --action-id io.github.badorius.nouveaupower.read-status --verbose
pacman -Qkk nouveau-power-status
namei -l /usr/lib/nouveau-power/status-service.py /usr/bin/python3 /usr/lib/python3.14/site-packages/nouveau_power/privileged_service.py
systemctl cat nouveau-power-status.service
```

## Manual validation after installation

Use an ordinary user in an active graphical session. The initial name query talks only to the broker and does not activate the service. Run the first group in one terminal before the 30-second idle timer expires.

```sh
name=io.github.badorius.NouveauPower
object=/io/github/badorius/NouveauPower
iface=io.github.badorius.NouveauPower1
unit=nouveau-power-status.service

systemctl is-active "$unit"
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s "$name"
busctl --system call "$name" "$object" "$iface" GetSnapshot
systemctl show "$unit" -p ActiveState -p MainPID -p CapabilityBoundingSet -p NoNewPrivileges
busctl --system status "$name"
busctl --system introspect "$name" "$object" "$iface"
busctl --system call "$name" "$object" "$iface" SetPState ss 0000:01:00.0 07
```

Expect inactive and `b false` before the first snapshot. An eligible caller should receive a snapshot without a prompt, followed by an active unit and bus name ownership. The undefined method probe must fail at the bus policy or dispatcher. There is no operational write method. Use the reference address in this negative example only. If initial discovery returns AccessDenied, first record which launch path was used and inspect its session rather than relaxing policy.

Run `nouveau-power status --gpu 0000:01:00.0` as the ordinary user for temperature and unprivileged discovery. In an already authorized administrator shell, use the reviewed system binaries for read-only comparison:

```sh
/usr/bin/nouveau-power list --gpu 0000:01:00.0
/usr/bin/nouveau-power status --gpu 0000:01:00.0
/usr/bin/cat /sys/kernel/debug/dri/0000:01:00.0/pstate
```

Compare PCI identity, advertised states, active marker, AC/DC selections and raw instantaneous frequencies. Temperature intentionally comes from local hwmon through the CLI. Clocks can naturally vary between samples. Record a before/after raw table for available state and selection fields. Inspect the active service's actual `Uid`, `CapEff`, `CapBnd` and `NoNewPrivs` in `/proc/MAINPID/status` using authorized read access. Verify zero effective and bounding capabilities and a root effective UID. Confirm that debugfs stays mounted and readable enough to return successful snapshot rows. No live state change is required for these checks.

To check concurrent requests, retention and reactivation as an eligible user:

```sh
busctl --system call "$name" "$object" "$iface" GetSnapshot &
busctl --system call "$name" "$object" "$iface" GetSnapshot &
wait
old_pid=$(systemctl show "$unit" -p MainPID --value)
sleep 35
systemctl is-active "$unit"
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s "$name"
busctl --system call "$name" "$object" "$iface" GetSnapshot
systemctl show "$unit" -p ActiveState -p MainPID
printf 'Previous PID: %s\n' "$old_pid"
journalctl -b -u "$unit" --no-pager
```

Concurrent results can include Busy, or both can succeed if they do not overlap at the service. Check the inactive state and unowned name after idle, then confirm subsequent activation with a new process. Journal and /proc access on a particular distribution may need an authorized administrator shell.

### Launch and policy matrix

| Scenario | Manual procedure and expected outcome |
| --- | --- |
| GNOME Terminal and direct D-Bus client | Run the exact GetSnapshot command above in GNOME Terminal. A caller with a noninteractive Polkit grant should succeed in release 2, including GNOME Terminal clients with no direct logind session. |
| Desktop entry | Use the temporary user desktop entry below, then launch it from GNOME's launcher in the actual active desktop. Check its output in the journal and whether that launch mechanism preserves a direct session. |
| systemd user manager | Run `systemd-run --user --wait --pipe --collect /usr/bin/busctl --system call "$name" "$object" "$iface" GetSnapshot`. In release 2 the outcome must follow Polkit even when there is no direct graphical session. |
| SSH | In a real SSH login, run GetSnapshot directly and through the same UID's user manager. Confirm both results match Polkit. The observed installed-policy decisions were denial for direct SSH and grant for the manager-launched caller. |
| Inactive local session | From a local graphical session, schedule the snapshot after switching seats or switching to a second active login. Expect denial while the originating graphical session is inactive. This requires another session or seat and manual switching. |
| Authority unavailable and disconnect | Covered on a private broker. Use a disposable integration system if deliberately interrupting Polkit or D-Bus. Do not stop a shared authority on the reference host. |

In the following **future user-session test only**, create and remove one temporary desktop entry. The graphical launch may require the desktop to refresh its application menu.

```sh
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
entry=$(mktemp "$apps/nouveau-power-status-probe-XXXXXX.desktop")
cat > "$entry" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Nouveau Power status probe
Exec=/usr/bin/systemd-cat --identifier=nouveau-power-status-probe /usr/bin/busctl --system call io.github.badorius.NouveauPower /io/github/badorius/NouveauPower io.github.badorius.NouveauPower1 GetSnapshot
DESKTOP
```

Launch **Nouveau Power status probe** from GNOME, then run `journalctl --user -t nouveau-power-status-probe --no-pager` and remove the entry with `rm -- "$entry"`. If the application menu omits the entry, `gio launch "$entry"` can test that alternative path, which must be recorded separately since it may inherit the terminal session.

For an inactive-session probe with variables defined as above, arm `(sleep 20; busctl --system call "$name" "$object" "$iface" GetSnapshot) &`, switch to a different login within 20 seconds, and return after it completes. Record actual results per launch path. Check `loginctl list-sessions` and `loginctl show-session SESSION -p Type -p Active -p Remote` to investigate, without treating those observations alone as a Polkit decision.

### Troubleshooting and rollback

Use `systemctl status nouveau-power-status.service`, `journalctl -b -u nouveau-power-status.service`, `pkaction --action-id io.github.badorius.nouveaupower.read-status --verbose`, and `systemd-analyze verify /usr/lib/systemd/system/nouveau-power-status.service` to diagnose startup and policy. An unavailable authority, explicit denial, challenge or vanished connection must fail closed in release 2. `unavailable` device rows call for inspecting the existing debugfs mount, the unit namespace and kernel policy. Keep permissions and the capability set intact. Transport Busy indicates an already admitted request.

To remove the test installation, close any snapshot clients, then use an administrator shell:

```sh
systemctl stop nouveau-power-status.service
pacman -R nouveau-power-status
systemctl daemon-reload
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s io.github.badorius.NouveauPower
```

Confirm the name is unowned and the unit, policy and launcher are absent. Remove any temporary user desktop entry and build workspace. The three build tooling packages may be removed separately only if they were added for this task and are unused. The package owns no persistent state or debugfs permission changes.

## Verified in this review and outstanding

The system bus returned a broker-provided `ProcessFD` on the reference machine. The inspection process still had no direct graphical session and the new eligibility check denied it. This validates the failure path, not terminal, desktop-entry, SSH or real installed activation. The private test broker and fixtures cover authorization, direct-session classifications, concurrency and no-write behavior. The Arch package build, effective unit sandbox and real active-local usability remain pending owner-approved validation. No reference-host service activation, real GPU write, system package installation or policy change was performed.

## 0.2.0b.2 pre-install baseline

| Check | Result |
| --- | --- |
| Source integrity | The ordinary-user `makepkg --verifysource` check passed for the staged local source archive. The expected output is `nouveau-power-status-0.1.0-1-any.pkg.tar.zst`. After the owner installed the approved build tools, `makepkg` built the archive as UID 1000. Archive inspection passed. |
| Host installation | Package not installed. systemd reports unit `not-found`, inactive and PID 0. The proposed Polkit action is unregistered. Installed ownership, live debugfs access, effective capabilities, isolation, activation and the service journal remain unverified. |
| Read-only hardware | The unprivileged CLI detected the Nouveau PCI device at `0000:01:00.0` and reported 58 °C through hwmon. Debugfs permission was denied. There is no live D-Bus snapshot or raw debugfs comparison from this phase yet. |
| Authorization | The private-bus suite still passes, including disconnected callers, malformed requests and no writes. Real GNOME launch paths, inactive sessions, SSH and authorizations under the installed action remain untested. |
| Process FD | This Arch system broker supplied the original process FD in the previous review. A private instance of the reference `dbus-daemon` 1.16.4 on the same host also returned `ProcessFD` and one FD. The specification makes this credential optional. Upstream support landed in dbus-broker 34 and the reference daemon 1.15.8 development series. Kernel and broker build support still matter. Treat other distributions and older brokers as unverified. [D-Bus credentials specification](https://dbus.freedesktop.org/doc/dbus-specification.html) · [dbus-broker release history](https://github.com/bus1/dbus-broker/blob/main/NEWS.md) · [Reference daemon release history](https://sources.debian.org/src/dbus/1.16.4-1/NEWS/#L2550) |
| GNOME tray | GNOME Shell 51.2 is present. The AppIndicator extension is not installed and neither watcher name has an owner. Upstream v66 has GNOME 51 integration changes and Arch Extra offers it. Installing and enabling the compatible extension, then verifying the watcher, requires a separately approved graphical trial. [AppIndicator v66](https://github.com/ubuntu/gnome-shell-extension-appindicator/releases/tag/v66) · [Arch AppIndicator package](https://archlinux.org/packages/extra/any/gnome-shell-extension-appindicator/) |
| Resources and lifecycle | Startup and response latency, RSS/PSS, idle CPU, process count and reactivation require the installed service. None were measured on the host. |

Once installed, measure the cold and warm calls with `/usr/bin/time -f 'elapsed=%e seconds' busctl --system call "$name" "$object" "$iface" GetSnapshot`, taking the cold sample only after the name is unowned. Record the PID via `systemctl show "$unit" -p MainPID --value`. In an administrator shell, read `/proc/PID/smaps_rollup` for RSS and PSS and `/proc/PID/stat` fields 14 and 15 at two timestamps within the idle window for CPU deltas. List `systemd-cgls --unit nouveau-power-status.service` for processes and time to the last observed bus name owner. Keep client connections out of the system-wide host configuration.

In release 1, capture the broker credentials, direct session result and Polkit decision on the same connection when diagnosing a denied launch. Compare launching within a provable graphical session with a separately authenticated active-session broker design. The latter would need a narrowly defined delegation protocol and security review. A UID match, a user-supplied session variable or a GNOME-specific exception is insufficient.

### Built local package

The reviewed archive is `nouveau-power-status-0.1.0-1-any.pkg.tar.zst`, 65,023 bytes, SHA-256 `915e4e19b4b340d5c7a11aa5d23cb2dedd605c233176736363fc917a6596f2af`. The archive contains the console script, Python modules and installer-generated bytecode, package metadata and GPL-3.0 license, the fixed launcher, systemd unit, D-Bus configuration and the read-only Polkit action. Inspection verified an explicit archive allowlist, root:root ownership, 0755 directories and CLI executable, 0644 launcher/modules/policy files, and no symlinks. The build is unsigned and local. After verifying the checksum, the administrator can install the reviewed archive with:

```sh
sudo pacman -U /tmp/nouveau-power-arch.FUjBr2/nouveau-power-status-0.1.0-1-any.pkg.tar.zst
```

Leave the service stopped before the initial activation check. Installed permissions, live hardware access and resource measurements are separate from archive inspection.

## 0.2.0b.2 installed validation

The owner installed local package `nouveau-power-status 0.1.0-1`. Pacman's integrity check reported 51 entries and zero altered files. The interpreter, launcher, installed Python module and activation/policy files were root-owned. The inspected interpreter and module path ancestors were root-owned with no group or other write access. The unit was initially inactive and static, with PID 0 and the broker name unowned. The read-only Polkit action was registered with the intended implicit defaults.

A read-only call activated the service. The systemd unit used the installed `/usr/bin/python3 -IBS /usr/lib/nouveau-power/status-service.py` command. The running process had UID 0, zero effective and bounding capabilities, `NoNewPrivs=1` and seccomp filter mode 2. Systemd reported the staged read-only sysfs, kernel and cgroup protections, private temporary directory, restricted address family and protected home and system files. This verifies unit properties and process flags. Actual debugfs access from the service requires a successful eligible snapshot.

| Caller or policy check | Broker ProcessFD | Direct logind session | Polkit | Final service result |
| --- | --- | --- | --- | --- |
| Inspection process, ordinary user | Present | None, so session type/activity cannot be established | Granted, no challenge | AccessDenied from the direct graphical session gate |
| Transient user-manager client | Present | None, so session type/activity cannot be established | Granted, no challenge | AccessDenied from the direct graphical session gate |
| Malformed snapshot with unexpected string | Not evaluated | Not evaluated | Not evaluated | Rejected by the D-Bus dispatcher before authorization |
| Undefined write request | Not evaluated | Not evaluated | Not evaluated | Rejected by the system bus policy. Installed project introspection listed only `GetSnapshot`. |
| Unprivileged request for service name | Not applicable | Not applicable | Not applicable | Broker returned AccessDenied while the name was unowned |
| Disconnected caller | Covered on a private broker with simulated authority | Not assessed on the installed host | Mock cancellation observed | Late grant ignored in the automated test |
| Owner's GNOME Terminal | Present | None for the process, despite the active local Wayland desktop | Granted, no challenge | AccessDenied from the direct graphical session gate |
| Temporary desktop entry via `gio launch` from the inspection shell | Present | None for the process | Granted, no challenge | AccessDenied from the direct graphical session gate. GNOME app-grid launch and a future applet were not exercised. |
| Inactive local graphical session or real SSH session | Unavailable during inspection | Unavailable | Not exercised | No live result claimed |

The installed unprivileged CLI detected the Nouveau GPU at `0000:01:00.0` and read 53 °C through hwmon. Debugfs remained root:root mode 0700, and the CLI reported the expected unprivileged permission denial. No live snapshot clocks, selections, active state or power source can be compared with the raw interface until a directly eligible caller succeeds. GNOME 51.2 still has no watcher or installed AppIndicator package under the reference setup. The owner has not authorized a change to the caller policy or tray configuration.

### Installed measurements and remaining gate

The timed repeat started with the bus name unowned. The cold call took 183.6 ms and returned the expected authorization denial. A separate cold observation took 180.7 ms. The two-request burst returned AccessDenied in 6.6 ms and Busy in 0.8 ms. A warm GNOME Terminal request took 9.3 ms and was denied. These are timings of the activation and denial paths. Successful snapshot latency remains unmeasured.

The idle service used one process and five threads, with 35,028 KiB RSS, 19,517,440 bytes cgroup memory initially, 19,746,816 bytes peak and 18,616,320 bytes after ten seconds. The cgroup reported zero CPU-time increase during that ten-second idle interval. PSS via `smaps_rollup` was inaccessible to the ordinary user. The name became unowned 30.10 seconds after the last timed request, and the original process disappeared. Reactivation took 178.2 ms and created a new process. Journal entries showed clean activation and deactivation. An earlier idle run overlapped the owner's terminal probe, which restarted the idle timer; the reported 30.10-second measurement is from the isolated repeat.

The service denies the real GNOME Terminal and the tested GIO launch because their processes lack direct login-session attribution. This leaves real privileged snapshot reads, the raw debugfs comparison and confirmation that the capability-free sandbox can read debugfs blocked. Prove a desktop launch path with trustworthy direct attribution or review an authenticated session-delegation design before starting applet integration. Keep the current policy and capabilities until the owner approves any change. The package remains installed and the unit remains static. Removal is `sudo pacman -R nouveau-power-status` after closing clients and stopping the unit, followed by the reload and ownership checks above.

The [desktop authorization review](service-authorization-0.2.md) records the verified same-UID SSH distinction. Polkit denied the direct SSH caller and granted a caller launched from that SSH login through the per-user manager. The installed direct-origin gate denied the latter. The owner has explicitly approved this read-only expansion in release 2. Historical release-1 matrix entries still describe the gate that was installed at the time.

## Approved upgrade to release 2

The inspected local archive is `nouveau-power-status-0.1.0-2-any.pkg.tar.zst`, 62,520 bytes, SHA-256 `4fcaa508570c8af984bf07e86e5535e9f0c905e94861a5c90516a04d99421ac9`. The archive contains the same installed paths as release 1. The service module and its compiled derivatives change; the unit, trusted launcher, bus policy, activation descriptor and Polkit action remain byte-for-byte unchanged. No runtime package dependencies changed.

```sh
sudo pacman -U /tmp/nouveau-power-arch-r2.HYSy8X/nouveau-power-status-0.1.0-2-any.pkg.tar.zst
```

Leave the unit stopped for the first activation probe. The release-2 expectation for GNOME Terminal, Gio desktop entry and user-manager launch is a successful authorized snapshot if Polkit still grants access. Repeat both SSH paths. The original direct SSH probe was denied by Polkit and must remain denied if the authority's decision is unchanged. The user-manager client from the same SSH login was granted and should now receive a snapshot. A separate direct graphical session is no longer required. An explicit Polkit denial, challenge, error or vanished bus name still fails closed. Temperature is read locally through the CLI as before.

The updated suite has 38 tests, down from 40. The grant test now verifies distinct authenticated clients with no external session metadata. The test that forced a denial after a grant due to a missing graphical session is replaced by a broker-owner regression that denies a disconnected client even before the name watch callback. The missing-ProcessFD and native direct-session tests were removed with those runtime requirements. The denied-authorization test keeps its zero hardware-call assertion and no longer checks the deleted gate. Existing cancellation, timeout, malformed requests, concurrency, idle shutdown and read-only tests remain.

## Release-2 installed acceptance

Pacman reported release `0.1.0-2` and 51 entries with zero altered files. The installed service source matched the reviewed source byte for byte. The unit and Polkit action likewise matched the staged files, and both installed Python entry files were root-owned mode 0644. The unit began inactive and static with PID 0. An ordinary user's authenticated request activated it and returned an `ok` snapshot. The service ran as UID 0 with zero effective and bounding capabilities, `NoNewPrivs=1`, and seccomp filter mode 2. Systemd reported the original service protections, and debugfs remained root:root mode 0700.

On the reference MacBookPro11,3, the snapshot and the owner's privileged read-only CLI and raw debugfs checks agreed. Nouveau GPU `0000:01:00.0` advertised `07`, `0a`, `0e` and `0f`. The active, AC and DC selections were all `07` on AC power. The core and memory clock readings were 405 MHz and 837 MHz respectively. The raw `07` row advertised 838 MHz memory and the final row reported the actual 837 MHz. The local hwmon value was 41 °C during the unprivileged CLI check and 43 °C during the later owner comparison. Temperature is intentionally outside the D-Bus snapshot.

The installed introspection exposed only `GetSnapshot()` as a project method. The system-bus policy rejected the undefined write method and the dispatcher rejected an unexpected argument before authorization. A live probe sent a read request and immediately disconnected. The broker confirmed that the name no longer had an owner. The private-bus regression suite establishes cancellation and late-grant rejection. The live probe did not observe the timing of the authority check. All 38 tests passed, including denial, unavailable authority and read-only descriptor checks.

### Release-2 authorization and measurement record

| Context | Result |
| --- | --- |
| Inspection process without a direct logind session | Polkit granted without challenge. The installed service returned a real snapshot. |
| Owner's GNOME Terminal | Polkit granted without challenge. The installed service returned the same snapshot with no interactive prompt. |
| Gio desktop-entry launch | Polkit granted without challenge. The installed service returned the same snapshot. GNOME app-grid launch was not exercised. |
| Local systemd user-manager service | Polkit granted without challenge. The installed service returned the same snapshot. |

The initial cold successful call took 171.5 ms, including activation. Warm successful calls in the inspection, Gio, user-manager and GNOME Terminal probes took 7.0–10.3 ms. An early process sample showed 34,448 KiB RSS and five threads. The ordinary user could not read `smaps_rollup`, so PSS was not measured.

The separate lifecycle run measured a 184.9 ms cold successful request and an 8.1 ms successful request in a two-call burst. The other call received Busy in 0.9 ms. While idle, the service had one process, five threads and 34,556 KiB RSS. Cgroup memory was 19,296,256 bytes initially, with a 19,345,408-byte peak and 18,345,984 bytes after ten seconds. CPU time did not measurably increase during that ten-second interval. The broker rejected an ordinary user's request to own the unclaimed privileged name. The name was released after 30.09 seconds, the original process exited, and a new process returned a successful snapshot after reactivation in 188.5 ms.

The owner repeated both SSH paths while the same UID remained logged in to GNOME. The direct SSH client had a remote TTY session, was denied by Polkit without a challenge, and received AccessDenied. The process launched from that SSH login through the user manager had no direct session, received a Polkit grant without challenge, and returned the same snapshot in 9.0 ms (8.3 ms warm). This is the intended release-2 policy. A separate local account, inactive graphical login and app-grid launch were unavailable for this trial. The unauthorized direct SSH case and isolated authority-denial tests establish that denial still takes effect.

The release-2 milestone acceptance checks passed on the reference system. The applet may proceed as a read-only client in 0.2.0c. Other desktop environments, GNOME tray rendering and future write authorization remain outside this validation.
