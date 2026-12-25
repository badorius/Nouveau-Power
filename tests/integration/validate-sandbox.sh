#!/usr/bin/bash
# Runs only on an owner's explicit invocation. D-Bus requests use the desktop UID.
set -uo pipefail
export PATH=/usr/bin:/bin LC_ALL=C

die() { printf 'FAIL %s\n' "$*" >&2; exit 1; }
[[ $EUID != 0 ]] || die 'Run from the ordinary desktop session'
mode=validate
case "${1:-}" in
    prepare|collect|cleanup) mode=$1; shift ;;
esac
selector=
stage=
if [[ $mode == collect && $# == 1 && $1 =~ ^(cancelled|high|restored)$ ]]; then
    stage=$1
elif [[ $mode =~ ^(validate|prepare)$ && $# == 2 && $1 == --gpu && $2 =~ ^[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]$ ]]; then
    selector=$2
elif [[ $# != 0 || $mode == collect ]]; then
    die "Usage: $0 [prepare] [--gpu PCI_ADDRESS] | collect {cancelled|high|restored} | cleanup"
fi

umask 077
log=$(mktemp "${TMPDIR:-/tmp}/nouveau-power-sandbox.XXXXXX.log") || exit 1
printf 'Diagnostic log: %s\n' "$log"
exec > >(tee -a "$log") 2>&1
unit=nouveau-power-status.service
service=io.github.badorius.NouveauPower
object=/io/github/badorius/NouveauPower
runtime=/run/nouveau-power-sandbox-validation
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || exit 1
probe="$here/sandbox-probe.py"

for dependency in sudo python3 systemctl busctl pkaction pacman pgrep journalctl findmnt; do
    [[ -x /usr/bin/$dependency ]] || die "Missing /usr/bin/$dependency"
done
[[ -r $probe ]] || die 'Missing diagnostic probe'
integrity=$(pacman -Qkk nouveau-power-status 2>&1) || die "$integrity"
[[ $integrity == *', 0 altered files'* ]] ||
    die 'Installed Nouveau Power package failed integrity verification'
pkaction --action-id io.github.badorius.nouveaupower.read-status --verbose ||
    die 'Polkit read action is unavailable'
pkaction --action-id io.github.badorius.nouveaupower.set-pstate --verbose ||
    die 'Polkit write action is unavailable'
owner_of() {
    busctl "$1" call org.freedesktop.DBus /org/freedesktop/DBus         org.freedesktop.DBus NameHasOwner s "$2"
}
[[ $(owner_of --system org.freedesktop.PolicyKit1) == 'b true' ]] || die 'Polkit authority is unavailable'
if [[ $mode != collect ]]; then
    [[ $(owner_of --user "$service.Applet") == 'b false' ]] ||
        die 'Quit the applet and use a terminal in the desktop session'
    if pgrep -af '(^|[[:space:]/])[n]ouveau-power-applet([[:space:]]|$)'; then
        die 'Quit running Nouveau Power applets before testing'
    fi
fi
systemctl cat "$unit" || die 'Installed service is unavailable'
if [[ $mode == validate || $mode == prepare ]]; then
    [[ $(systemctl show "$unit" -p MainPID --value) == 0 ]] ||
        die 'Wait for the existing service to idle out'
fi

token=$(/usr/bin/python3 -IBS -c 'import secrets; print(secrets.token_hex(16))') || exit 1
claimed=no
baseline=
initial=
original_unit=
snapshot() {
    /usr/bin/busctl --system --json=short --timeout=12s call "$service" "$object" "${service}1" GetSnapshot
}
admin() {
    /usr/bin/sudo -n /usr/bin/python3 -IBS "$runtime/probe.py" "$token" "$@"
}
wait_idle() {
    # A write authorization may hold the service for 120s before the 30s idle period.
    local second state name_owner=unknown
    for ((second = 0; second < 160; second++)); do
        state=$(systemctl show "$unit" -p ActiveState -p MainPID -p ControlPID) || return 1
        if grep -qx 'ActiveState=inactive' <<< "$state" &&
           grep -qx 'MainPID=0' <<< "$state" &&
           grep -qx 'ControlPID=0' <<< "$state"; then
            # systemd and the broker can report the exit at slightly different times.
            name_owner=$(owner_of --system "$service") || name_owner=unknown
            [[ $name_owner == 'b false' ]] && return 0
        elif grep -qx 'ActiveState=failed' <<< "$state"; then
            break
        fi
        sleep 1
    done
    printf 'Service did not reach idle shutdown: %s\nLast observed bus owner check: %s\n' "$state" "$name_owner" >&2
    journalctl -b -u "$unit" -n 15 --no-pager >&2 || true
    return 1
}

gpu_equal() {
    /usr/bin/python3 -IBS -c '
import json, sys

def rows(text):
    rows, = json.loads(text)["data"]
    if not any(row[0] == sys.argv[3] and row[-1] == "ok" and row[1] for row in rows):
        raise SystemExit("Selected GPU has no usable D-Bus snapshot")
    return {row[0]: (row[1], row[2], row[-1]) for row in rows}

if rows(sys.argv[1]) != rows(sys.argv[2]):
    raise SystemExit("GPU identities, advertised states, selections or result codes changed")
' "$1" "$2" "$gpu"
}
compare_environment() {
    /usr/bin/python3 -IBS -c '
import json, sys
base, trial = map(json.loads, sys.argv[1:3])
target = base["target"]
ro = base["pstate_readonly_bit"]
for key in ("gpu", "target", "security", "host", "host_mount"):
    if base[key] != trial[key]:
        raise SystemExit(f"Unexpected change in {key}")
before, after = base["mounts"], trial["mounts"]
if before.keys() != after.keys():
    raise SystemExit("The set of inspected effective mount paths changed")
for path in before:
    wanted = before[path]
    if sys.argv[3] in ("bind", "combined", "graphical") and path.startswith("/sys"):
        wanted |= ro
    if sys.argv[3] in ("leaf", "combined", "graphical") and path == target:
        wanted &= ~ro
    if after[path] != wanted:
        raise SystemExit(f"Unexpected mount flags for {path}: {before[path]} -> {after[path]}")
' "$baseline" "$1" "$2"
}
record_field() {
    /usr/bin/python3 -IBS -c '
import json, sys
data = json.loads(sys.argv[1])
value = data[sys.argv[2]]
print(value if isinstance(value, str) else json.dumps(value))
' "$record" "$1"
}
check_stage() {
    /usr/bin/python3 -IBS -c '
import json, sys
address, stage = sys.argv[3:]
def device(text):
    rows, = json.loads(text)["data"]
    matches = [row for row in rows if row[0] == address and row[-1] == "ok"]
    if len(matches) != 1:
        raise SystemExit("Selected GPU is unavailable")
    return matches[0]
before, current = map(device, sys.argv[1:3])
if before[1] != current[1] or not {"07", "0e"}.issubset(current[1]) or before[2][0] != "07":
    raise SystemExit("The reference 07 to 0e to 07 plan does not match the hardware")
expected = {"prepare": before[2], "cancelled": before[2], "high": ["0e"] * 3,
            "restored": ["07"] * 3}[stage]
if current[2] != expected:
    raise SystemExit(f"Expected active/AC/DC {expected}, observed {current[2]}")
' "$initial" "$1" "$gpu" "$2"
}
cleanup() {
    local result=$? restored final config
    trap - EXIT
    trap '' INT TERM HUP
    if [[ $claimed != no && -d $runtime ]]; then
        if ! /usr/bin/sudo -n -v; then
            printf 'Rollback needs administrator authorization again.\n'
            /usr/bin/sudo -v || result=1
        fi
        if admin restore; then
            if [[ -n $baseline ]]; then
                if final=$(snapshot) && restored=$(admin inspect baseline) &&
                   config=$(systemctl cat "$unit") && [[ $config == "$original_unit" ]] &&
                   gpu_equal "$initial" "$final" && compare_environment "$restored" baseline; then
                    printf 'PASS restored configuration, mounts, host metadata and GPU selections\n'
                    printf 'Restored snapshot: %s\nRestored environment: %s\n' "$final" "$restored"
                else
                    printf 'FAIL restored-state verification\n'
                    result=1
                fi
                if wait_idle; then
                    printf 'PASS service idle shutdown and D-Bus name release\n'
                else
                    printf 'FAIL service idle shutdown\n'
                    result=1
                fi
            else
                printf 'NOT TESTED restored-state comparison (no complete baseline)\n'
                if ! wait_idle; then
                    printf 'FAIL service idle shutdown\n'
                    result=1
                fi
            fi
            if admin finish && [[ ! -e $runtime && ! -L $runtime ]]; then
                printf 'PASS temporary diagnostic files removed\n'
            else
                printf 'FAIL cleanup incomplete; use documented emergency rollback\n'
                result=1
            fi
        else
            printf 'FAIL rollback incomplete; use documented emergency rollback\n'
            result=1
        fi
    fi
    if (( result == 0 )); then
        if [[ $mode == cleanup ]]; then
            printf 'PASS graphical configuration removed\n'
        else
            printf 'PASS integration validation (open-only; reclocking NOT TESTED)\n'
        fi
    else
        printf 'FAIL integration validation (reclocking NOT TESTED)\n'
    fi
    printf 'Diagnostic log: %s\n' "$log"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

if [[ $mode == collect || $mode == cleanup ]]; then
    [[ -d $runtime ]] || die 'No prepared graphical test'
    /usr/bin/sudo -v || die 'Administrator authorization failed'
    token=-
    record=$(admin recorded) || die 'Cannot read the prepared graphical test'
    if [[ $mode == cleanup ]]; then
        claimed=yes
    fi
    initial=$(record_field initial) || die 'Invalid recorded snapshot'
    baseline=$(record_field baseline) || die 'Invalid recorded environment'
    original_unit=$(record_field unit) || die 'Invalid recorded unit'
    gpu=$(/usr/bin/python3 -IBS -c 'import json, sys; print(json.loads(sys.argv[1])["gpu"])' "$baseline") ||
        die 'Invalid recorded GPU'
    if [[ $mode == cleanup ]]; then
        exit 0
    fi
    trap - EXIT
    current=$(snapshot) || die 'GetSnapshot failed'
    printf 'Recorded initial snapshot: %s\nCurrent snapshot: %s\n' "$initial" "$current"
    /usr/bin/nouveau-power status --gpu "$gpu" || printf 'SKIP privileged CLI fields unavailable to desktop user\n'
    env=$(admin inspect graphical) || die 'Graphical sandbox inspection failed'
    printf 'Graphical environment: %s\n' "$env"
    outcome=0
    compare_environment "$env" graphical || outcome=1
    check_stage "$current" "$stage" || outcome=1
    printf 'Independent read-only debugfs readback:\n'
    admin readback "$current" || outcome=1
    admin kernel-log || outcome=1
    if wait_idle; then
        printf 'PASS service idle shutdown and D-Bus name release\n'
    else
        printf 'FAIL service idle shutdown\n'
        outcome=1
    fi
    if (( outcome == 0 )); then
        printf 'PASS graphical checkpoint %s\n' "$stage"
    else
        printf 'FAIL graphical checkpoint %s\n' "$stage"
    fi
    exit "$outcome"
fi

[[ ! -e $runtime && ! -L $runtime ]] || die 'A validator or stale runtime directory already exists'
/usr/bin/sudo -v || die 'Administrator authorization failed'
claimed=attempted
# The only bootstrapping code run as root is this fixed standard-library copy.
# Run the diagnostic from the resulting protected /run path with isolated Python.
/usr/bin/sudo -n /usr/bin/python3 -IBS -c '
from pathlib import Path
import os, sys
root = Path("/run/nouveau-power-sandbox-validation")
data = sys.stdin.buffer.read(65537)
if not data or len(data) > 65536:
    raise SystemExit("Invalid diagnostic source size")
os.umask(0o077)
root.mkdir(mode=0o700)
try:
    (root / "owner").write_text(sys.argv[1])
    (root / "caller").write_text(os.environ["SUDO_UID"])
    (root / "probe.py").write_bytes(data)
except BaseException:
    (root / "probe.py").unlink(missing_ok=True)
    (root / "owner").unlink(missing_ok=True)
    (root / "caller").unlink(missing_ok=True)
    root.rmdir()
    raise
' "$token" < "$probe" || die 'Could not reserve and populate the root-owned runtime directory'
claimed=yes

gpu=$(admin preflight "$selector") || die 'Privileged preflight failed'
original_unit=$(systemctl cat "$unit") || die 'Cannot read original unit'
printf 'PASS preflight, selected GPU %s\n' "$gpu"
initial=$(snapshot) || die 'Baseline GetSnapshot failed'
gpu_equal "$initial" "$initial" || die 'Baseline does not contain usable GPU state'
baseline=$(admin inspect baseline) || die 'Baseline namespace inspection failed'
printf 'PASS baseline snapshot: %s\nBaseline environment: %s\n' "$initial" "$baseline"
if /usr/bin/python3 -IBS -c '
import json, sys
record = json.loads(sys.argv[1])
raise SystemExit(bool(record["mounts"]["/sys"] & record["pstate_readonly_bit"]))
' "$baseline"; then
    printf 'BASELINE ISSUE /sys is writable in the effective service namespace\n'
fi
/usr/bin/nouveau-power status --gpu "$gpu" || printf 'SKIP optional unprivileged CLI fields unavailable\n'
printf 'NOT TESTED interactive Polkit cancellation (separate manual action probe)\n'

if [[ $mode == prepare ]]; then
    check_stage "$initial" prepare || die 'Initial state does not match the graphical test plan'
    [[ $(owner_of --user org.kde.StatusNotifierWatcher) == 'b true' ]] ||
        die 'GNOME tray watcher is unavailable'
    /usr/bin/nouveau-power-applet --help || die 'The installed applet entry point is unavailable'
    wait_idle || die 'Service did not idle before applying the temporary exception'
    [[ $(owner_of --user "$service.Applet") == 'b false' ]] ||
        die 'An applet started during prepare; quit it and retry'
    admin configure graphical || die 'Cannot apply the temporary combined sandbox'
    active=$(snapshot) || die 'GetSnapshot failed with the combined sandbox'
    environment=$(admin inspect graphical) || die 'Combined sandbox inspection failed'
    printf 'Graphical snapshot: %s\nGraphical environment: %s\n' "$active" "$environment"
    compare_environment "$environment" graphical && gpu_equal "$initial" "$active" ||
        die 'Initial mount protections or GPU state did not match'
    admin record "$initial" "$baseline" "$original_unit" || die 'Could not record the graphical trial'
    claimed=no
    trap - EXIT
    printf 'PASS graphical test prepared; launch nouveau-power-applet as the desktop user\n'
    printf 'Runtime exception will remain until cleanup or reboot. Log: %s\n' "$log"
    exit 0
fi

phase() {
    local mode=$1 before active after environment result=0
    before=$(snapshot) || return 1
    gpu_equal "$initial" "$before" || return 1
    printf '%s before: %s\n' "$mode" "$before"
    wait_idle || return 1
    if admin configure "$mode"; then
        if active=$(snapshot); then
            printf '%s activation: %s\n' "$mode" "$active"
            if environment=$(admin inspect "$mode"); then
                printf '%s environment: %s\n' "$mode" "$environment"
                compare_environment "$environment" "$mode" || result=1
                after=$(snapshot) && gpu_equal "$before" "$after" || result=1
                printf '%s after probe: %s\n' "$mode" "$after"
            else
                result=1
            fi
        else
            admin inspect "$mode" >&2 || true
            result=1
        fi
    else
        result=1
    fi
    admin restore || die 'Could not restore the unit between phases'
    after=$(snapshot) && gpu_equal "$before" "$after" || result=1
    printf '%s after restoring the unit: %s\n' "$mode" "$after"
    return "$result"
}

failed=0
bind_pass=no
if phase bind; then
    bind_pass=yes
    printf 'PASS independent read-only sysfs bind\n'
else
    failed=1
    printf 'FAIL independent read-only sysfs bind; production confinement remains blocked\n'
fi
leaf_pass=no
if phase leaf; then
    leaf_pass=yes
    printf 'PASS exact pstate exception and open-only probe\n'
else
    failed=1
    printf 'FAIL exact pstate exception or open-only probe\n'
fi
if [[ $bind_pass == yes && $leaf_pass == yes ]]; then
    if phase combined; then
        printf 'PASS combined read-only bind and exact open-only exception\n'
    else
        failed=1
        printf 'FAIL combined read-only bind or exact open-only exception\n'
    fi
else
    printf 'SKIP combined test because a prerequisite failed\n'
fi
exit "$failed"
