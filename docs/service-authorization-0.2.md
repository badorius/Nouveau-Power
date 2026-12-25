# Read-only desktop authorization review

## Owner-approved policy (0.1.0-2 and 0.1.0-3)

The owner has approved Polkit as the authority for read-only `GetSnapshot()`. A caller must use an authenticated unique system-bus name, receive an explicit noninteractive Polkit grant for the installed read action and still own the same connection at collection. This deliberately includes an SSH-origin user-manager caller when Polkit grants access. The existing `no/no/yes` defaults and administrator overrides remain unchanged. The service no longer asks for ProcessFD or direct logind session attribution. Future writes will use a separate action with explicit administrative authorization, validation and readback after independent review.

## Why the two checks disagree

On the reference system, the graphical login has its own `session-*.scope`. The GNOME Terminal server is instead a unit under `user@*.service/app.slice`. A process created by that server is in the per-user service tree. The owner verified that the Terminal-launched probe connects with an authenticated unique system-bus name and receives a broker ProcessFD, yet logind returns `NoSessionForPID`. The Gio desktop-entry and transient user-manager probes report the same absence. The identity of each caller is established by D-Bus. What is absent is a direct association between the process and a particular graphical login. [systemd user manager and session scopes](https://www.freedesktop.org/software/systemd/man/latest/user@.service.html)

The service passes the authenticated unique sender to Polkit as a `system-bus-name` subject with no interaction. Polkit's systemd implementation attempts direct process-to-session resolution and can fall back to the UID's display session. Its locality test checks for a seat. The upstream active-state check can use the state of the UID across its sessions. The installed policy's `allow_any=no`, `allow_inactive=no` and `allow_active=yes` defaults act on the classification returned by this machinery. They do not constrain how a desktop process entered its current scope. An observed authorized decision is consistent with the active-local fallback. The public check reply does not expose a definitive local/active classification or the desktop scope that Polkit picked. [Polkit systemd session backend](https://github.com/polkit-org/polkit/blob/main/src/polkitbackend/polkitbackendsessionmonitor-systemd.c) · [Polkit default policy](https://polkit.pages.freedesktop.org/polkit/polkit.8.html) · [Polkit Authority interface](https://polkit.pages.freedesktop.org/polkit/eggdbus-interface-org.freedesktop.PolicyKit1.Authority.html)

The owner tested both paths from a real same-UID loopback SSH login while GNOME remained active. The direct SSH client had a remote TTY session and Polkit denied it. From that same SSH login, launching the probe through the per-user manager removed its direct logind association. Polkit granted the actual Nouveau action without a challenge. The installed service denied both requests. This directly demonstrates that a Polkit-only implementation would admit the SSH-origin manager request under the installed defaults. A unique sender and ProcessFD authenticate the connection and originating process. Neither alone proves desktop origin.

## Actual action test matrix

Each completed grant probe queried `io.github.badorius.nouveaupower.read-status` for the process's own unique system-bus name and issued `GetSnapshot()` on that same connection. No authorization used request-supplied identity. Unique connection identifiers and personal account information are omitted here.

| Caller context | Broker ProcessFD | Direct logind session | Polkit result | Installed service |
| --- | --- | --- | --- | --- |
| Actual GNOME Terminal, owner-run | Present | None | Granted, no challenge | Denied by direct-origin gate |
| Gio desktop entry from inspection shell | Present | None | Granted, no challenge | Denied by direct-origin gate |
| GNOME app-grid entry | Pending manual launch | Unverified | Unverified | Unverified |
| systemd user-manager service | Present | None | Granted, no challenge | Denied by direct-origin gate |
| Unattributed inspection client | Present | None | Granted, no challenge | Denied by direct-origin gate |
| Direct same-UID SSH (authenticated loopback) | Present | TTY, active, remote | Denied, no challenge | Denied by Polkit |
| Manager process launched from that same SSH login | Present | None | Granted, no challenge | Denied by direct-origin gate |
| Local text console, inactive graphical session, separate unauthorized user | No such caller used in this review | Unverified | Unverified | Unverified |
| Disconnected caller | No authenticated sender survives the broker disconnect | Not observed for the live race | Not observable after closing the connection | A live read request was sent then the connection closed; broker confirmed the name disappeared. The existing private-bus test confirms cancellation and ignores a late grant. No live authority timing is inferred. |

## Alternatives considered before the decision

| Model | Trade-off |
| --- | --- |
| Keep the direct-origin requirement | Preserves the current safety boundary. Blocks GNOME Terminal and the tested launch paths. A desktop applet needs a demonstrably eligible launch path or a separately reviewed handoff. Used in release 1 before the owner accepted Polkit classification for reads. |
| Polkit-only, explicitly accepting system classification | Smallest implementation and compatible with the observed desktop grants. Prompt-free typed read data becomes visible to processes Polkit classifies as active local, including the observed user-manager process launched from an SSH login. This fails the current remote-origin restriction. Owner approved this exposure for reads. Release 2 implements it. |
| Require separate trusted session delegation | Might preserve graphical-origin semantics while supporting manager-launched apps. Needs a trusted display/session component to authenticate and narrowly delegate to the client. A same-UID secret, shell environment or simple group is insufficient. This adds an integration and security review. |
| Explicitly authenticated read or keep readout local | Administrative approval for a deliberate snapshot changes the prompt-free UX and needs review. The dependency-free CLI and unprivileged hwmon remain available while the service boundary is unresolved. |

A broker-supplied ProcessFD was necessary for the release-1 direct-process session check and prevents numeric PID reuse there. The release-2 service has no need to obtain one simply to authorize a unique bus sender, watch its name, cancel an outstanding check or avoid replying to a disconnected connection. Its disconnect watch and final broker-owner check provide connection liveness. A process FD can additionally track the originating process's exit when a connection is transferred, which is a different guarantee. Polkit may still use a broker ProcessFD internally to resolve its subject. Any future write requires a different Polkit action, explicit administrative authentication, hardened identifier and descriptor validation, readback and separate review. [D-Bus credentials and names](https://dbus.freedesktop.org/doc/dbus-specification.html)

## Reproducing the probes and testing remaining contexts

Use the read-only diagnostic already staged on the reference host. It prints a sanitized direct session summary, the broker ProcessFD presence, the actual installed Polkit action decision, and the final service response.

```sh
env -u PYTHONPATH /usr/bin/python3 -IB /tmp/nouveau-power-live.HJ3Tu3/probe.py
systemd-run --user --wait --pipe --collect /usr/bin/python3 -IB /tmp/nouveau-power-live.HJ3Tu3/probe.py
```

For the SSH case, leave the same account's GNOME login active. Run both commands above **from the SSH login** in order. The first measures the SSH process and the second a service launched by that account's user manager. On this host the owner can use the previously verified loopback host key and the normal interactive authentication method:

```sh
ssh -t -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/tmp/nouveau-auth-review.diQYRQ/known_hosts 127.0.0.1
```

From an actual local text-console login run the first command. For an inactive graphical session, schedule the first command with a short `sleep` before switching to another session and capture output to a temporary file. For a separate local user, make a reviewed copy of the diagnostic accessible to that user, then have them run it from their own session. For GNOME's app grid use the temporary user desktop-entry procedure in the [installation runbook](service-installation-0.2.md#launch-and-policy-matrix), with the first command's interpreter and probe path in the entry. Record each launch mechanism separately. None of these diagnostics changes GPU state.

The table above records the release-1 evidence that informed the decision. Those checks subsequently passed during the installed release-2 repeat below.

### Release-2 installed repeat

The owner repeated the same-UID SSH probes against release 2. Direct SSH kept its remote TTY session and received a Polkit denial and AccessDenied. The SSH-origin user-manager client lacked direct attribution, received a Polkit grant, and returned the real snapshot. GNOME Terminal, Gio desktop entry and local user-manager clients also returned the snapshot after noninteractive grants. These outcomes match the approved read policy. See the [release-2 installed acceptance record](service-installation-0.2.md#release-2-installed-acceptance).

The installed release-3 applet uses the same read policy. The owner confirmed prompt-free Refresh in GNOME. [Applet acceptance](applet-0.2.md#owner-confirmed-gnome-acceptance)


## Release-4 write action

The candidate adds `io.github.badorius.nouveaupower.set-pstate` with defaults `no` for any caller, `no` for an inactive caller and `auth_admin` for an active caller. It neither requests retained authentication nor changes the read action. The service calls Polkit with the authenticated unique system-bus name and flag `1` for explicitly requested writes. Any administrator-defined override applies. The native session agent handles credentials and the applet never receives them.

Polkit chooses session eligibility. A user-manager process can be classified using its account's graphical session even if launched through SSH. An interactive write grant still needs the applicable administrator authentication or an administrator-defined override. The authority may return a challenge without completing authentication when an agent is unavailable. Denial, dismissal, timeout and authority failure fail closed. The cancellation path and agent-unavailable decision are fixture-tested. Installed noninteractive checks confirmed a read grant and an `auth_admin` challenge for writes. The owner also confirmed successful standalone interactive administrative authorization with exit status 0. Authorization through the installed applet was [verified with release 5](validation.md#live-validation-through-the-applet). Interactive cancellation remains unverified. [Owner-confirmed probe](service-installation-0.2.md#owner-confirmed-administrative-authorization) [Upstream authorization behavior](https://raw.githubusercontent.com/polkit-org/polkit/master/src/polkitbackend/polkitbackendinteractiveauthority.c)
