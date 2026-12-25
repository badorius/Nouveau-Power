# Nouveau Power read-only service · Arch installation review

This record covers the security review and installed Arch trials of the read-only status service. The initial findings describe release 1. Release 2 replaced the direct-origin gate with the owner-approved Polkit-only read policy, which release 3 retains.

## Security findings

| Severity | Finding and resolution |
| --- | --- |
| Medium | Polkit's systemd backend can use the UID's graphical session when it cannot associate the calling process directly. The previous review demonstrated an affirmative decision for an analogous installed action from a process with no direct logind session. That result cannot establish an active local GUI origin. The service now requires both Polkit's grant for the actual unique sender and independent provenance from broker-supplied `ProcessFD`. It checks that the original process is alive, that libsystemd identifies its direct active local X11 or Wayland session, and that the connection still owns its unique name before collecting data. No numeric PID fallback or caller-provided identity is used. |
| Medium | Python `-I` still loads system site hooks and editable-install `.pth` files. The staged unit now uses a fixed administrator-installed launcher with `-IBS`. It appends only Arch's fixed system site-packages directory without processing `.pth` files or site customization. The command cannot select a checkout or user venv. The packaged interpreter, module tree, native libraries and their ancestors must remain administrator-controlled. |
| Low | The staged unit previously retained root's default capability bounding set. It now requests an empty set and adds kernel module, tunable, cgroup and set-ID protections. The live mounted sandbox must still be verified before rollout. |

In release 1, `GetSnapshot()` was the only project method. It calls discovery, opens the pinned interface with `O_RDONLY`, and calls the existing bounded parser. No write module, setter or arbitrary path comes into this call graph. Fixture tests verify the descriptor flags. The unit also mounts sysfs read-only in its own namespace. Authorization precedes hardware collection, and the reply goes only to the requesting unique name. There is one admitted request, no authorization backlog, a three-second Polkit timeout, and cancellation on caller disappearance. A kernel read already in progress may complete after disconnect. A hostile eligible user can keep requesting snapshots and prolong service lifetime, but cannot create an unbounded in-process queue. If abuse appears during testing, measure it before adding rate limits.

In the release-1 trial, the direct-origin gate excluded callers that have no provable graphical session, even when Polkit would authorize them under its fallback. Some GNOME terminal, desktop-entry and user-manager launch paths may fall into this category. This is a service-specific eligibility floor, not a claim that those processes are always unauthorized by Polkit. Administrator overrides can grant or deny the Polkit action for an otherwise eligible caller. They do not bypass the direct-origin floor. An untrusted same-user process can still ask a cooperating eligible process to act for it. No session mechanism proves human intent.

[Polkit policy defaults](https://polkit.pages.freedesktop.org/polkit/polkit.8.html) · [Polkit systemd session fallback](https://github.com/polkit-org/polkit/blob/main/src/polkitbackend/polkitbackendsessionmonitor-systemd.c) · [D-Bus process credentials](https://dbus.freedesktop.org/doc/dbus-specification.html) · [systemd execution controls](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html) · [Python startup flags](https://docs.python.org/3/using/cmdline.html#cmdoption-S)

## Dependencies and trusted paths

The reference host has `python` 3.14.10, `python-gobject` 3.58.1, `glib2` 2.90.2, `dbus` 1.16.4 with `dbus-broker` 37, `polkit` 128, `systemd` 262.2, `pacman` and `base-devel`. The current broker supplies `ProcessFD`. Release 2 no longer requires that credential or calls the libsystemd session API. Before the first local build, the reference environment lacked `python-build`, `python-installer` and `python-setuptools` (project minimum setuptools 77). The CLI's runtime dependencies are unchanged.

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

## Installation history

The project began with the standalone 0.1.0 CLI and wheel. The owner installed the Arch package build dependencies with `sudo pacman -S --needed python-build python-installer python-setuptools`. The experimental package then progressed through these local revisions:

| Revision | Result |
| --- | --- |
| `0.1.0-1` | Initial read-only privileged service with a Polkit grant and a separate direct graphical origin gate. The installed trial verified activation and idle exit and exposed launch-path eligibility problems. |
| `0.1.0-2` | Owner-approved Polkit-only read authorization, with an authenticated unique sender and connection recheck. Successful installed reads and shutdown were validated. The service milestone is recorded in commit `71ed1b5`. |
| `0.1.0-3` | The owner installed `nouveau-power-status-0.1.0-3-any.pkg.tar.zst` through pacman. It adds the read-only applet to the existing service and CLI. The initial missing-watcher warning was resolved by installing and enabling AppIndicator. [GNOME acceptance and package ownership evidence](applet-0.2.md#owner-confirmed-gnome-acceptance) |

Follow the [canonical installation guide](installation.md) for a fresh build, package inspection, installation and rollback. This document retains the service security review and historical validation.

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
```

Expect inactive and `b false` before the first snapshot. An eligible caller should receive a snapshot without a prompt, followed by an active unit and bus name ownership. Introspection should show `GetSnapshot` as the sole project method. If initial discovery returns AccessDenied, first record which launch path was used and inspect its session rather than relaxing policy.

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

For package removal and any required metadata reload, use the [canonical uninstallation procedure](installation.md#uninstallation). The package owns no persistent state or debugfs permission changes.

## Initial review before installation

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

The reviewed archive is `nouveau-power-status-0.1.0-1-any.pkg.tar.zst`, 65,023 bytes, SHA-256 `915e4e19b4b340d5c7a11aa5d23cb2dedd605c233176736363fc917a6596f2af`. The archive contains the console script, Python modules and installer-generated bytecode, package metadata and GPL-3.0 license, the fixed launcher, systemd unit, D-Bus configuration and the read-only Polkit action. Inspection verified an explicit archive allowlist, root:root ownership, 0755 directories and CLI executable, 0644 launcher/modules/policy files, and no symlinks. The build was unsigned and local. The owner installed the reviewed archive with pacman for the trial below.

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

The service denies the real GNOME Terminal and the tested GIO launch because their processes lack direct login-session attribution. This leaves real privileged snapshot reads, the raw debugfs comparison and confirmation that the capability-free sandbox can read debugfs blocked. Prove a desktop launch path with trustworthy direct attribution or review an authenticated session-delegation design before starting applet integration. Keep the current policy and capabilities until the owner approves any change. The package remains installed and the unit remains static. See the [canonical uninstallation procedure](installation.md#uninstallation) for removal.

The [desktop authorization review](service-authorization-0.2.md) records the verified same-UID SSH distinction. Polkit denied the direct SSH caller and granted a caller launched from that SSH login through the per-user manager. The installed direct-origin gate denied the latter. The owner has explicitly approved this read-only expansion in release 2. Historical release-1 matrix entries still describe the gate that was installed at the time.

## Approved upgrade to release 2

The inspected local archive is `nouveau-power-status-0.1.0-2-any.pkg.tar.zst`, 62,520 bytes, SHA-256 `4fcaa508570c8af984bf07e86e5535e9f0c905e94861a5c90516a04d99421ac9`. The archive contains the same installed paths as release 1. The service module and its compiled derivatives change; the unit, trusted launcher, bus policy, activation descriptor and Polkit action remain byte-for-byte unchanged. No runtime package dependencies changed.

The owner upgraded through pacman using the inspected release-2 archive.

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

The release-2 milestone acceptance checks passed on the reference system. The applet may proceed as a read-only client in 0.2.0c. Release-3 GNOME tray rendering is documented in the [applet acceptance record](applet-0.2.md#owner-confirmed-gnome-acceptance). Other desktops and future write authorization are outside the service trial.

## Release-4 candidate archive

The ordinary-user Arch build produced `nouveau-power-status-0.1.0-4-any.pkg.tar.zst` (94,517 bytes) with SHA-256 `706eda9fa4c6d1a0b6ed73be7945326054327dc88a61e352a791a28158dba29e`. Source verification passed. The archive owns files as root:root, with directory and CLI entry-point modes 0755, and runtime, policy and unit files at 0644. The bundled isolated launcher, activation descriptor and unit match release 3. The bus policy adds only the typed method route, and the Polkit file retains the previous read action and adds the dedicated write action. Build and runtime dependencies are the same as release 3. The owner installed release 4 on the reference machine. The archived package still matches the recorded SHA-256.

## Installed release-4 regression

On 2026-12-08, `pacman -Qkk nouveau-power-status` reported 65 files and zero altered. The privileged Python modules, launcher, systemd unit, bus configuration and Polkit policy were root:root mode 0644. The applet entry point was root:root mode 0755. The installed read and write policies reported `no/no/yes` and `no/no/auth_admin`, respectively. Introspection reported `GetSnapshot() → a(sas(sss)sa{su}s)` and `SetPState(ss) → sa(sas(sss)sa{su}s)`.

Before activation the unit was static and inactive with PID 0 and no bus name owner. An ordinary user's `GetSnapshot` returned an `ok` row for `0000:01:00.0` without authentication. The row listed `07`, `0a`, `0e`, `0f` and reported `07` for active, AC and DC selections, AC power, 405 MHz core and 837 MHz memory. After 35 seconds the service was inactive, with PID 0, no bus name owner and a successful result.

The installed applet registered with GNOME Shell's AppIndicator watcher as the ordinary user, with zero effective capabilities. Its exported DBusMenu contained all four radio choices, checked only `07`, showed AC and DC selections `07`, AC power, 405/837 MHz clocks and a 56 °C temperature. The service idled out while the applet was still registered. These are installed protocol checks. In a later attempt to verify Refresh, GNOME reported AppIndicator enabled but inactive, and the watcher no longer had a bus owner. That attempt could not exercise Refresh. Release-4 panel rendering, Refresh and the reason for the watcher loss remain owner checks in the active desktop session.

Action-only `pkcheck`, run without interaction in the active session, returned 0 for read and 2 for write. The write result was `auth_admin`, so the test received no write grant. This verifies the administrative challenge without invoking the writer. The owner subsequently confirmed successful interactive administrative authorization using the standalone probe below. Automated private-bus tests cover authority denial, dismissal and missing-agent behavior.

In the follow-up, AppIndicator 1:66-1 was enabled and active in an unlocked Wayland session. The watcher had an owner and registered the installed release-4 applet. The applet ran as UID 1000 with zero effective capabilities and its tooltip reported active state `07`. The shipped v66 extension metadata omits `session-modes`, so GNOME's default user mode applies. A locked session can explain a previously inactive extension and absent watcher, but the prior lock state was not recorded. If it recurs, capture `LockedHint`, `Active` and `State` using `loginctl show-session` alongside `gnome-extensions info` and the watcher query before changing anything. [GNOME session modes](https://gjs.guide/extensions/topics/session-modes.html) · [AppIndicator v66 metadata](https://raw.githubusercontent.com/ubuntu/gnome-shell-extension-appindicator/v66/metadata.json)

### Owner-confirmed administrative authorization

The owner confirmed that the system-wide AppIndicator extension `appindicatorsupport@rgcjonas.gmail.com` was enabled and active from `/usr/share/gnome-shell/extensions/appindicatorsupport@rgcjonas.gmail.com`. GNOME Shell owned `org.kde.StatusNotifierWatcher`.

The owner ran this standalone Polkit probe:

```sh
pkcheck \
  --action-id io.github.badorius.nouveaupower.set-pstate \
  --process "$$" \
  --allow-user-interaction
```

It printed `polkit\56result=auth_admin` and exited with status `0`. The owner confirmed successful administrative authorization. Interactive cancellation and details of the dialog were not recorded. This probe checked the owner's shell process; the service's write path checks the applet's authenticated unique system-bus sender. No `SetPState` call was used. For repeats, Stage B uses the PID, start time and UID together.

## Release-4 sandbox assessment

The installed service process reported UID 0, `CapEff=0000000000000000`, `CapBnd=0000000000000000`, `NoNewPrivs=1` and `Seccomp=2`. Its debugfs mount was `ro,nosuid,nodev,noexec,relatime` even though the debugfs superblock and the host mount were writable. The service's `/proc/sys` mount was also read-only. Host debugfs remained root:root mode 0700. The main process mountinfo also reported the top-level `/sys` mount and some preexisting child mounts as `rw`, even with the read-only directives configured. This is a separate baseline finding. Mount flags alone do not establish which writes kernel checks or file permissions would allow. The verified read-only controls include debugfs, tracing and `/proc/sys`. Resolve the broader sysfs exposure before declaring the sandbox suitable for production write use. The installed unit had `ReadOnlyPaths=-/sys`, `ProtectKernelTunables=yes`, `ProtectSystem=strict`, no drop-ins and no write paths. No diagnostic opened the real pstate file for writing.

Both `ReadOnlyPaths` and the kernel-tunable protection contribute to the mount setup. In systemd 262.2, `ProtectKernelTunables=yes` includes explicit read-only entries for sysfs, debugfs and tracing. A more specific `ReadWritePaths` can carve out a file inside a read-only parent when the underlying filesystem permits it. The expected effect is a writable bind mount of only the named file. Inspect the running namespace to confirm this and check the other original protections. Both proposed drop-ins passed static verification with the full package unit in an isolated temporary directory. The runtime mount and file open still require the owner-run check. The exception exposes that one kernel control file to all code running in the service. [systemd execution controls](https://www.freedesktop.org/software/systemd/man/262/systemd.exec.html) · [systemd 262.2 mount setup](https://raw.githubusercontent.com/systemd/systemd/v262.2/src/core/namespace.c)

The upstream Nouveau `pstate` open handler calls `single_open` to prepare a sequential file. The release handler frees that state. The P-State change and runtime power handling occur in the separate write callback. An `O_RDWR` open and immediate close without a read, write, truncate flag or ioctl can test mount permissions and the file open path. It cannot establish that the driver will accept a reclocking request or report the intended active state. This source review used upstream Nouveau. Match the running distribution's driver source if it contains local changes to these handlers. [Nouveau debugfs source](https://raw.githubusercontent.com/torvalds/linux/master/drivers/gpu/drm/nouveau/nouveau_debugfs.c)

### Why sysfs remains writable

The effective `/sys` mount and its sysfs superblock were both `rw`. In addition to `/sys` itself, mountinfo showed `rw` for preexisting efivarfs, securityfs, pstore, configfs and fusectl submounts. Debugfs, tracing and `/proc/sys` were `ro`. As a read-only metadata check, the GPU's sysfs `power/control` attribute was root:root mode 0644 and resolved to the writable sysfs mount in the service namespace. That mode permits the service UID to pass the ordinary owner-write permission check without capabilities. Some kernel attributes have additional capability, LSM or subsystem checks. The upstream runtime PM control handler illustrates an owner-writable attribute whose store routine has no explicit capability check. No unrelated control was opened for writing or modified. [Runtime PM sysfs source](https://raw.githubusercontent.com/torvalds/linux/master/drivers/base/power/sysfs.c)

The observed pattern matches a reported systemd mount interaction. `ProtectKernelTunables=yes` implies API VFS setup. The `MOUNT_BIND_SYSFS` entry for `/sys` has higher priority than the explicit `MOUNT_READ_ONLY` entry. If `/sys` is already mounted, the bind handler skips it and skipped entries do not get the later read-only remount. More specific entries such as debugfs can still be applied independently. This is a source-based diagnosis consistent with the host's mountinfo, rather than a live replay of the systemd mount sequence. [systemd 262.2 namespace source](https://raw.githubusercontent.com/systemd/systemd/v262.2/src/core/namespace.c) · [Corroborating systemd bug report](https://bugs.launchpad.net/bugs/2173130)

The smallest production candidate to test is an explicit recursive read-only bind, `BindReadOnlyPaths=/sys`, alongside the existing protections and exact per-device file exceptions. A bind entry takes precedence over the fallback API VFS bind. Verify the effective topmost mounts, including existing and propagated submounts, and verify that the single file exception can still be applied over the recursive bind. If those checks fail, keep write enablement blocked and evaluate explicit read-only binds or inaccessible mounts for unneeded subtrees. Keep the existing empty capability set. No production hardening change was applied. **An effective read-only boundary for unrelated sysfs and debugfs controls remains a production release acceptance gate.**

## Reference sandbox acceptance

The owner ran the integration validator against installed `0.1.0-4`. The complete local log was `/tmp/nouveau-power-sandbox.lziWTv.log`. The initial and final snapshots agreed. The device was `0000:01:00.0`, advertised `07`, `0a`, `0e`, `0f`, and reported active/AC/DC `07/07/07`, AC power, 405 MHz core and 837 MHz memory. The initial local hwmon read showed 60 °C. All four process samples retained zero effective and bounding capabilities, no-new-privileges and seccomp.

| Trial | Verified result |
| --- | --- |
| Original package unit | The effective top-level sysfs mount and several unrelated submounts were writable. Debugfs and the pstate leaf were read-only. |
| Independent `BindReadOnlyPaths=/sys` | Read-only snapshots succeeded. All examined sysfs and unrelated control paths, including the pstate leaf, were read-only. |
| Independent exact-file exception | The selected pstate leaf opened with `O_RDWR` and closed immediately. The parent debugfs directory stayed read-only. The original unrelated sysfs exposure remained. |
| Combined configuration | The exact pstate leaf opened and closed. All other examined sysfs and control paths remained read-only. The host mount and filesystem metadata matched baseline. |
| Rollback | The original unit, effective mounts and host metadata were restored. PID 0, release of the D-Bus name and removal of diagnostic runtime files were verified after idle. |

The result was `PASS integration validation (open-only; reclocking NOT TESTED)`. This qualifies the combined namespace on the reference installation. The driver later [accepted writes through the release-5 service](validation.md#live-validation-through-the-applet). Interactive cancellation through the applet remains untested.

## Automated sandbox validation

The owner can run the open-only validation from one ordinary Bash terminal in the active desktop session. Review the checkout, quit the Nouveau Power applet and let any existing service request idle out. Use the installed Arch release-4 candidate with its original unit and no administrator drop-ins. The validator uses the existing Bash, Python, Arch package tools, systemd tools and interactive sudo. It refuses to run as root. If there are multiple bound Nouveau display GPUs, pass `--gpu PCI_ADDRESS` with the full address shown by `nouveau-power list`.

```sh
./tests/integration/validate-sandbox.sh
```

The test checks the installed package, Polkit registration, existing applet ownership, service configuration and the selected canonical Nouveau pstate interface. It activates the service through `GetSnapshot` as the original desktop user, reads the baseline, and waits for idle shutdown before each configuration change. It first evaluates `BindReadOnlyPaths=/sys` independently, then the exact-file `ReadWritePaths` and open-only probe. It combines the two only if both independent tests pass. A failure remains a nonzero result even if rollback succeeds. The test compares active and configured states across phases and logs instantaneous clocks and optional hwmon temperatures separately.

The command prints the path to its mode-0600 log, normally `/tmp/nouveau-power-sandbox.XXXXXX.log`. Look for `PASS preflight`, `PASS independent read-only sysfs bind`, `PASS exact pstate exception and open-only probe`, `PASS combined read-only bind and exact open-only exception`, and the restored configuration and idle shutdown checks. If binding or opening fails, the log reports `FAIL` and records the relevant mount or unit evidence. The combined phase is `SKIP` when a prerequisite fails. Interactive Polkit cancellation and reclocking are `NOT TESTED`. Use the separate [Polkit action probe](#stage-b--native-authorization-without-gpu-access) to test cancellation.

### Privilege boundary

Run only a reviewed copy of the automation. An interactive sudo authorization permits a small isolated Python bootstrap to copy the reviewed diagnostic source into the exclusive root-owned directory `/run/nouveau-power-sandbox-validation`. Sudo then runs the copy by its fixed administrator-controlled path with `-IBS`. The helper checks root ownership and writable modes of its ancestors and installed hardware modules before importing the modules. It uses absolute system executable paths, derives a canonical GPU path using installed hardware discovery and ties rollback to the inode of the validator's own drop-in. Existing overrides, a running applet or service, and conflicting runtime files cause preflight failure. The scripts do not configure sudo or handle passwords.

The probe checks the service cgroup and invocation, UID, zero effective and bounding capabilities, no-new-privileges, seccomp and mount flags. It opens only the validated pstate leaf, with no truncation or device writes, and closes it immediately. Main-process checks use effective mount flags through its namespace, not just entries for an underlying mount. The validator checks the exposed sysfs mount paths and separately checks the cgroup mount root. It excludes per-service cgroup pseudo-files such as the pressure monitor from the sysfs comparison. Any claim that the system can reclock still requires a separately approved live test.

### Interrupted-run recovery

The validator traps normal exit, errors and interrupt signals. If cleanup cannot run, for example after SIGKILL, first confirm the original validator is no longer running and inspect the named runtime files. In an administrator Bash shell, run the validator's own checked rollback with the recorded ownership token:

```bash
root=/run/nouveau-power-sandbox-validation
/usr/bin/python3 -IBS "$root/probe.py" "$(cat "$root/owner")" finish
systemctl cat nouveau-power-status.service
systemctl show nouveau-power-status.service -p ActiveState -p MainPID \
    -p ControlPID -p DropInPaths -p ExecStartPost -p ReadWritePaths -p BindReadOnlyPaths
```

If bootstrapping was interrupted before the helper was written, inspect the runtime directory and discard only a partial validator copy. If the helper is unavailable but the validator drop-in exists, verify that it is the same inode as the validator's staged file before removing it. In an administrator shell:

```bash
root=/run/nouveau-power-sandbox-validation
conf=/run/systemd/system/nouveau-power-status.service.d/98-nouveau-power-sandbox-validation.conf
if [[ ! -L "$conf" && -f "$conf" && -f "$root/dropin" && "$conf" -ef "$root/dropin" ]]; then
    systemctl stop nouveau-power-status.service &&
        rm -- "$conf" &&
        systemctl daemon-reload
fi
# Only after confirming the path is absent, including a dangling symlink:
if [[ ! -e "$conf" && ! -L "$conf" && -d "$root" && ! -L "$root" ]]; then
    rm -f -- "$root/owner" "$root/probe.py" "$root/target" "$root/dropin" \
        "$root/created-dropin-directory" "$root/graphical.json" "$root/caller"
    rmdir -- "$root"
    systemctl daemon-reload
fi
systemctl cat nouveau-power-status.service
```

If the inode check fails for an existing drop-in, keep the conflicting administrator configuration and investigate. Reboot clears these runtime files. On recovery without reboot, re-run `GetSnapshot` as the ordinary user, confirm the prior state and effective mounts, and verify that the unit idles out. The detailed manual reference below uses different filenames and is useful for troubleshooting.

### Owner-run runtime exception and open-only probe

Use this manual reference only for diagnosis or when the automated validation is unavailable. The commands below refer to the separate manual probe.

Use two terminals, one administrator Bash shell and one ordinary active desktop shell. Quit the applet during the exception test. Keep state selection for Stage C. Each activation begins with an ordinary `GetSnapshot` as shown in Stage A. In the ordinary desktop Bash shell, save the baseline reply and keep the shell open.

```bash
read_snapshot() {
    busctl --system call io.github.badorius.NouveauPower \
        /io/github/badorius/NouveauPower io.github.badorius.NouveauPower1 GetSnapshot
}
gpu_before=$(read_snapshot)
printf '%s\n' "$gpu_before"
```

From the administrator shell, capture the baseline while that service process is still alive. Verify an `ok` row for the reviewed GPU in the desktop shell before continuing.

```bash
unit=nouveau-power-status.service
pstate=/sys/kernel/debug/dri/0000:01:00.0/pstate
dropin=/run/systemd/system/"$unit".d
probe_dir=/run/nouveau-power-open-probe
access_conf="$dropin/90-reference-pstate-access.conf"
probe_conf="$dropin/91-reference-pstate-probe.conf"

host_snapshot() {
    stat -c '%d:%i %a %u:%g %n' /sys/kernel/debug "$pstate"
    findmnt -T "$pstate" -n -o TARGET,FSTYPE,VFS-OPTIONS,FS-OPTIONS
}

service_snapshot() {
    local pid
    pid=$(systemctl show "$unit" -p MainPID --value)
    test "$pid" -gt 0 || return 1
    grep -E '^(Uid|CapEff|CapBnd|NoNewPrivs|Seccomp):' "/proc/$pid/status" >&2
    findmnt --task "$pid" -rn -o TARGET,FSTYPE,VFS-OPTIONS,FS-OPTIONS | sort
}

host_baseline=$(host_snapshot)
service_baseline=$(service_snapshot)
systemctl cat "$unit"
```

Wait until the unit is inactive. Run the following in the same **administrator** shell. The check refuses to overwrite an existing file or probe directory. The runtime files under `/run` disappear on reboot. The Python probe is a root-controlled `ExecStartPost` command with the same unit restrictions and isolated interpreter as the service. systemd constructs a namespace for each command, so the probe independently checks its restrictions and the main service namespace is inspected separately. The probe opens only the verified reference file and closes it immediately.

```bash
(
    set -e -o noclobber
    test "$(id -u)" -eq 0
    test "$(systemctl show "$unit" -p ActiveState --value)" = inactive
    test -f "$pstate"
    test "$(realpath -e -- "$pstate")" = "$pstate"
    [[ ! -e "$access_conf" && ! -L "$access_conf" ]]
    [[ ! -e "$probe_conf" && ! -L "$probe_conf" ]]
    mkdir -m 0700 -- "$probe_dir"
    test ! -L "$dropin"
    if [[ ! -d "$dropin" ]]; then
        mkdir -m 0755 -- "$dropin"
    fi

    cat > "$probe_dir/open-only.py" <<'PYPROBE'
import os
import stat
import sys
from pathlib import Path

sys.path.append(f"/usr/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
from nouveau_power.hardware import discover, open_pstate

pci = Path("/sys/bus/pci/devices")
dri = Path("/sys/kernel/debug/dri")
address = "0000:01:00.0"
target = dri / address / "pstate"

def read_only(path):
    return bool(os.statvfs(path).f_flag & os.ST_RDONLY)

status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
if os.geteuid() != 0 or any(int(status[key], 16) for key in ("CapEff", "CapBnd")):
    raise SystemExit("Open probe requires UID 0 and zero effective and bounding capabilities")
if status["NoNewPrivs"].strip() != "1" or status["Seccomp"].strip() != "2":
    raise SystemExit("Open probe requires no-new-privileges and seccomp filtering")
for control in (dri, Path("/proc/sys"), Path("/usr")):
    if not read_only(control):
        raise SystemExit(f"Unrelated control is writable: {control}")
if target.resolve(strict=True) != target or not stat.S_ISREG(target.lstat().st_mode):
    raise SystemExit("Expected the canonical reference pstate file")
checked = target.stat()
device = next((p for p in discover(pci) if p.name == address), None)
if device is None or read_only(target):
    raise SystemExit("The reference Nouveau GPU or writable file mount is unavailable")
with open_pstate(device, dri, access=os.O_RDWR) as (fd, path):
    if path != target or not os.path.samestat(os.fstat(fd), checked):
        raise SystemExit("The opened interface does not match the reviewed file")
print("pstate O_RDWR open and close succeeded. No GPU write issued. CapEff=CapBnd=0.")
PYPROBE
    chmod 0600 -- "$probe_dir/open-only.py"
    printf '[Service]\nReadWritePaths=%s\n' "$pstate" > "$access_conf"
    printf '[Service]\nExecStartPost=/usr/bin/python3 -IBS %s\n' "$probe_dir/open-only.py" > "$probe_conf"
    systemctl daemon-reload
    systemctl cat "$unit"
    systemctl show "$unit" -p ReadOnlyPaths -p ReadWritePaths -p ProtectKernelTunables \
        -p ProtectSystem -p CapabilityBoundingSet -p NoNewPrivileges
)
```

From the ordinary desktop terminal, call `GetSnapshot` again. Within the idle window, capture the running namespace in the administrator shell and require the open-and-close success message from **that invocation**. Once the service reports active and the probe has succeeded, capture the after snapshot from the same desktop shell used earlier.

```bash
gpu_after=$(read_snapshot)
diff -u <(printf '%s\n' "$gpu_before") <(printf '%s\n' "$gpu_after")
```

The same GPU, advertised list, active state and AC/DC selections should be observed. Check the power source and actual clocks separately, since instantaneous values can change through driver behavior even without a write. Investigate any unexplained state or selection change. In the administrator shell, compare the namespaces and host metadata. Expect just the exact file exception in the mount delta, with a writable file mount and preserved `nosuid,nodev,noexec` flags. Investigate any other difference before proceeding. Compare the raw mountinfo if the mount listing is ambiguous. An unchanged writable baseline entry is not evidence that the corresponding path is sandbox-protected. Check the probe journal message and zero capability masks. Identical host snapshots confirm that the recorded host permissions and mount options were preserved.

```bash
service_trial=$(service_snapshot)
diff -u <(printf '%s\n' "$service_baseline") <(printf '%s\n' "$service_trial")
test "$host_baseline" = "$(host_snapshot)" && printf '%s\n' 'Host metadata and mount unchanged'
invocation=$(systemctl show "$unit" -p InvocationID --value)
test -n "$invocation"
journalctl -b -u "$unit" "_SYSTEMD_INVOCATION_ID=$invocation" --no-pager
```

### Remove the diagnostic probe

After testing, remove the diagnostic for future launches. Retain the access exception only if it is needed for a subsequently approved hardware test. Otherwise use the full rollback immediately. In the same administrator shell:

```bash
systemctl stop "$unit"
rm -f -- "$probe_conf" "$probe_dir/open-only.py"
rmdir -- "$probe_dir"
systemctl daemon-reload
systemctl show "$unit" -p DropInPaths -p ExecStartPost -p ReadWritePaths
```

### Rollback

In the same administrator shell, stop the test service to discard its namespace. Remove only the two named runtime drop-ins and their root-controlled probe. Reload unit metadata. Once the ordinary user reactivates the service with `GetSnapshot`, repeat `service_snapshot` and compare against the original baseline. The target should again inherit the read-only debugfs mount.

```bash
systemctl stop "$unit"
rm -f -- "$access_conf" "$probe_conf" "$probe_dir/open-only.py"
if [[ -d "$probe_dir" ]]; then rmdir -- "$probe_dir"; fi
systemctl daemon-reload
systemctl cat "$unit"
systemctl show "$unit" -p ActiveState -p MainPID -p DropInPaths \
    -p ReadOnlyPaths -p ReadWritePaths -p CapabilityBoundingSet
test "$host_baseline" = "$(host_snapshot)"
```

## Production configuration proposal

The release-5 unit adds `BindReadOnlyPaths=/sys` and keeps the remaining restrictions, including `ReadOnlyPaths=-/sys`, kernel-tunable protection, isolated Python, no-new-privileges and the empty capability set. The packaged unit contains no writable path or reference PCI address. The owner has validated the hardening as a temporary drop-in on release 4. The packaged release-5 unit is installed on the reference machine. Keep effective mount inspection as a release acceptance check.

Writes need an administrator-managed exception for each GPU. The package includes `/usr/lib/nouveau-power/pstate-access.py`, which verifies the GPU and manages the drop-in `50-nouveau-pstate.conf`. [Enable or disable P-State changes](installation.md#enable-p-state-changes)

The drop-in contains only `ReadWritePaths=-/sys/kernel/debug/dri/<PCI-address>/pstate` entries. The optional prefix lets the unit start when the file is absent. It does not create the file or grant access to its parent. The writer rediscovers the GPU for each request and fails when the verified interface is unavailable. Restart the service after unbinding or replacing a GPU, because its namespace keeps the previous mount.

To inspect the effective configuration, run `systemctl cat nouveau-power-status.service` and `systemctl show nouveau-power-status.service -p BindReadOnlyPaths -p ReadWritePaths -p CapabilityBoundingSet`. The [automated sandbox validation](#automated-sandbox-validation) checks the effective mounts. It refuses to run with an existing drop-in, so run it before enabling writes or after `disable`.

The combined sandbox was validated on release 4 with systemd 262.2. On 2026-12-25 the owner repeated the full open-only validation on release 4 with systemd 263 and kernel 7.3.8, and every phase passed. In that run the original unit already had a read-only `/sys`, unlike the 262.2 baseline. The validation script has not been run on release 5. Release 5 is installed with the exception enabled, and its writes succeeded. [Applet validation record](validation.md#live-validation-through-the-applet)

## Graphical preparation and idle diagnosis

The owner's preparation log reached the read-only baseline and applet entry-point check. It then failed while waiting for idle, before the combined runtime drop-in was applied. Later collection attempts found no prepared trial. The rollback restored the original unit. The owner observed active/AC/DC `07/07/07`, 405 MHz core, 837 MHz memory and 62 °C after restoration, with the unit inactive and no write paths.

In the 66.151-second service lifetime beginning at 19:08:31.823, Polkit logged an unsuccessful authorization from the installed applet at 19:09:07.908. systemd recorded deactivation at 19:09:37.974, 30.065 seconds later. This is consistent with the normal idle interval following the end of the authorization. The journal for the other longer lifetimes lacks per-request timing. It cannot distinguish additional reads, pending work or a timer fault. No kernel write result can be inferred from those entries.

The validator now waits for both systemd and the broker to report shutdown, tolerates the brief gap between them and has a bounded wait that covers the 120-second write authorization timeout plus the 30-second idle timer. It reports the last state and journal tail on failure and refuses to apply the exception if the applet appeared during preparation. The [service journal events](service-0.2.md#service-journal) support diagnosis on the next packaged build. No change was made to the 30-second service timer.

## Owner-controlled graphical test

The temporary workflow uses the installed release-4 candidate or a reviewed hardened unit with no existing write exceptions or drop-ins. Start in an ordinary GNOME terminal with the tray applet closed. The `prepare` command requires active `07` and advertised `07` and `0e`. After a reboot the driver reports no active state until the first selection, so `prepare` refuses to run. It applies the combined configuration under `/run`, verifies effective mounts, process restrictions, the initial snapshot and the installed applet entry point and watcher. It leaves the narrow runtime exception in place. The preparation does not install an `ExecStartPost` probe or send a write request.

```sh
./tests/integration/validate-sandbox.sh prepare
```

If several Nouveau GPUs are bound, append `--gpu PCI_ADDRESS`. Keep the initial log. The scoped exception remains until cleanup or reboot, so quit the applet and clean up if the trial is postponed.

After separate approval for the real hardware trial, launch `nouveau-power-applet`. Ensure the observed initial state and both advertised states match the reference plan. Manual reclocking can destabilize the GPU. Prepare normal recovery before selecting a state.

1. Select `0e` in the GNOME tray and **cancel** the native administrator prompt. Close the menu and run the cancellation checkpoint. It compares all three state fields with the recorded initial snapshot. If it fails, stop and inspect.
2. Select `0e` once and authenticate. Verify the applet reports `0e` active. Close the menu and run the high checkpoint. Investigate any refused request or readback mismatch before continuing.
3. Select `07` once and authenticate. Verify the applet reports `07` active. Close the menu and run the restored checkpoint. Returning to `07` can still leave different clocks from the boot configuration.

```sh
./tests/integration/validate-sandbox.sh collect cancelled
./tests/integration/validate-sandbox.sh collect high
./tests/integration/validate-sandbox.sh collect restored
```

Run each checkpoint after its matching manual step. Each prints a log path and records the D-Bus state, configured AC/DC states, frequencies, available hwmon temperature, an independent read-only debugfs readback, relevant Nouveau/DRM kernel logs and service idle shutdown. The checkpoint checks the state and operating environment. The owner records the dialog and menu observations. No collection command selects a state. No checkpoint automatically retries a request.

Quit the applet and clean up:

```sh
./tests/integration/validate-sandbox.sh cleanup
```

Cleanup removes only the owned temporary configuration, compares the restored unit and mounts with baseline and checks the GPU state and idle exit. [Emergency recovery](#interrupted-run-recovery) applies if the ordinary cleanup command cannot run.

## Release-4 staged manual validation

The following stages are for the owner. Keep the system package, bus policy, Polkit policy and unit together when upgrading or rolling back. The candidate build has fixtures and private-bus evidence. Live writes were later [verified with release 5](validation.md#live-validation-through-the-applet).

### Stage A · Installation and read-only regression

1. Quit the old applet, wait for the service to idle out and install the exact reviewed release-4 archive using the [canonical Arch procedure](installation.md#full-arch-installation). Confirm `pacman -Qkk nouveau-power-status` reports zero altered files and `pkaction` shows the read and write policies. Leave the packaged sandbox as supplied.
2. As the ordinary desktop user, confirm `org.kde.StatusNotifierWatcher` is present and launch `nouveau-power-applet`. Open the GNOME menu and inspect the GPU identity, states, active marker, AC/DC selections, clocks, temperature and power source. Leave the radio choices untouched.
3. Choose Refresh and verify that it needs no prompt under the active read policy. Confirm the direct read call below also returns an `ok` row. Introspection should show both methods.
4. Close the menu and wait at least 35 seconds without refreshing. Verify the service is inactive with PID 0 and its name unowned. Refresh to confirm activation, and use Quit to verify applet exit.

```sh
service_name=io.github.badorius.NouveauPower
service_path=/io/github/badorius/NouveauPower
busctl --system call "$service_name" "$service_path" "${service_name}1" GetSnapshot
busctl --system introspect "$service_name" "$service_path"
# After the idle wait:
systemctl show nouveau-power-status.service -p ActiveState -p MainPID
busctl --system call org.freedesktop.DBus /org/freedesktop/DBus \
  org.freedesktop.DBus NameHasOwner s "$service_name"
```

### Stage B · Native authorization without GPU access

In Bash under the ordinary active graphical user, use the independent Polkit action probe. This tests the session agent for the given process without sending a method to Nouveau Power. First run the noninteractive checks. Then run the last command and dismiss the native prompt. Run it again and authenticate as an administrator if testing a grant. For an explicit denial test, run the noninteractive write probe from a genuinely inactive or remote session and record the actual decision. Polkit can classify some user-manager processes through the user's graphical session. The probe never requests its own text agent.

```bash
read_action=io.github.badorius.nouveaupower.read-status
write_action=io.github.badorius.nouveaupower.set-pstate
proc_stat=$(cat "/proc/$$/stat")
read -r -a proc_fields <<< "${proc_stat##*) }"
subject="$$,${proc_fields[19]},$(id -u)"
for action in "$read_action" "$write_action"; do
    pkaction --action-id "$action" --verbose
    pkcheck --action-id "$action" --process "$subject"
    printf '%s exit=%s\n' "$action" "$?"
done
pkcheck --action-id "$write_action" --process "$subject" --allow-user-interaction
printf 'Interactive write-action probe exit status: %s\n' "$?"
```

Record whether the native GNOME dialog appeared and requested administrator credentials. Exit 0 means grant, 1 means denial, 2 means authentication was needed but unavailable or interaction was omitted, and 3 means the user dismissed the request. Local policy overrides can change the decision. [pkcheck reference](https://polkit.pages.freedesktop.org/polkit/pkcheck.1.html)

### Stage C · Separately approved real transition

Proceed only after the open-only check and rollback have been verified, the baseline sysfs exposure has been reviewed and the owner separately approves a live transition. For that stage, recreate only the reviewed access exception. Leave the temporary ExecStartPost probe removed. Manual reclocking can destabilize the GPU. Prepare the machine's normal recovery procedure before testing. Keep the existing debugfs ownership, permissions and mounts.

1. On the reference MacBook, record the PCI address, reported initial state, advertised states, AC/DC selections, clocks, power source, temperature and test start time. If the observed starting state is different from `07`, or either reference state is absent, stop and reassess the procedure for that GPU.
2. Choose `0e` once through the tray. Check the native administrator prompt, authenticate, then inspect the reported active state and actual core and memory clocks. Compare the temperature and clock data with the trusted installed CLI's read-only `status --gpu 0000:01:00.0` and an authorized read of the matching raw debugfs `pstate`. Confirm that AC and DC selections changed as expected. Check `journalctl -k -b --since '<test start time>'` for Nouveau errors.
3. Return to `07` by selecting it once and authenticating. Repeat readback, CLI, debugfs and kernel-log comparisons. If a call times out or readback is uncertain, inspect first and decide how to recover without replaying the previous request. Selecting `07` can leave different clocks or AC/DC selections from the initial boot configuration.
4. Close the menu and confirm idle shutdown as in Stage A. Remove the runtime exception using the rollback commands. Retain the package revision, sandbox conditions, Polkit behavior, observed readings and any failure in the compatibility record.

Run the following read-only commands in an administrator shell before the transition and after each request. Set `test_started` once immediately before the test.

```bash
test_started=$(date --iso-8601=seconds)
gpu=0000:01:00.0
/usr/bin/nouveau-power list --gpu "$gpu"
/usr/bin/nouveau-power status --gpu "$gpu"
cat "/sys/kernel/debug/dri/$gpu/pstate"
journalctl -k -b --since "$test_started" --no-pager
```

`07` and `0e` are reference-only examples. The procedure does not request the maximum P-State. The open-only sandbox check and the actual hardware transition are separate tests. The latter requires explicit approval.
