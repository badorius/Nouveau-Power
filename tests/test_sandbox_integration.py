"""Orchestrator tests with fake system commands and no privilege or hardware access."""

import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).parent / "integration" / "validate-sandbox.sh"

MOCK = r'''
import json, os, signal, sys
from pathlib import Path

base = Path(os.environ["SANDBOX_FIXTURE"])
state_file = base / "state"
runtime = base / "runtime"
event_log = base / "events"
scenario = os.environ["SANDBOX_SCENARIO"]
name = Path(sys.argv[0]).name
args = sys.argv[1:]
mode = state_file.read_text() if state_file.exists() else "baseline"
gpu = "0000:01:00.0"
target = "/sys/kernel/debug/dri/" + gpu + "/pstate"

def event(message):
    with event_log.open("a") as log:
        print(message, file=log)

def snapshot():
    state = "0e" if scenario == "invalid-initial" or os.environ.get("CHECKPOINT") == "high" else "07"
    print(json.dumps({"data": [[[gpu, ["07", "0e"], [state] * 3, "AC",
                                      {"core": 405, "memory": 837}, "ok"]]]}))

if name == "sudo":
    if "-v" in args:
        event("sudo validate")
    elif "-c" in args:
        sys.stdin.buffer.read()
        runtime.mkdir()
        (runtime / "probe.py").touch()
        event("bootstrap")
    else:
        action = args[5]
        if action == "preflight":
            event("preflight")
            if scenario == "preflight":
                sys.exit(1)
            print(gpu)
        elif action == "configure":
            mode = args[6]
            state_file.write_text(mode)
            event("configure " + mode)
            if scenario == "interrupt" and mode == "bind":
                os.kill(os.getppid(), signal.SIGTERM)
        elif action == "inspect":
            mode = args[6]
            event("inspect " + mode)
            if scenario == "probe" and mode == "leaf":
                sys.exit(1)
            ro = 1
            if scenario == "mount" and mode == "bind":
                ro = 0
            print(json.dumps(dict(gpu=gpu, target=target, security="zero", host={},
                                  host_mount="host", pstate_readonly_bit=1,
                                  mounts={"/sys": ro if mode in {"bind", "combined", "graphical"} else 0,
                                          target: 0 if mode in {"leaf", "combined", "graphical"} else 1})))
        elif action == "record":
            (base / "record").write_text(json.dumps({"initial": json.loads(args[6]),
                                                    "baseline": json.loads(args[7]), "unit": args[8]}))
        elif action == "recorded":
            print((base / "record").read_text())
        elif action in {"kernel-log", "readback"}:
            print("simulated " + action)
        elif action in {"restore", "finish"}:
            state_file.write_text("baseline")
            event(action)
            if action == "finish":
                (runtime / "probe.py").unlink()
                runtime.rmdir()
        else:
            raise SystemExit(f"Unexpected admin action {action}")
elif name == "busctl":
    if "GetSnapshot" in args:
        event("unprivileged snapshot " + mode)
        if scenario == "activation" and mode == "bind":
            sys.exit(1)
        snapshot()
    elif scenario == "broker-race" and args[-1] == "io.github.badorius.NouveauPower" and not (base / "raced").exists():
        (base / "raced").touch()
        print("b true")
    elif args[-1] in {"org.freedesktop.PolicyKit1", "org.kde.StatusNotifierWatcher"}:
        print("b true")
    else:
        print("b false")
elif name == "systemctl":
    if "cat" in args:
        print("Original unit")
    elif "ActiveState" in args:
        print("ActiveState=inactive\nMainPID=0\nControlPID=0")
    else:
        print("0")
elif name == "pacman":
    print("nouveau-power-status: 65 total files, 0 altered files")
elif name == "pgrep":
    sys.exit(1)
'''


class SandboxOrchestrationTests(unittest.TestCase):
    def run_scenario(self, scenario, commands=((),)):

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            binary = base / "bin"
            binary.mkdir()
            for name in ("sudo", "systemctl", "busctl", "pkaction", "pacman", "pgrep",
                         "journalctl", "findmnt", "nouveau-power", "nouveau-power-applet", "sleep"):
                tool = binary / name
                tool.write_text("#!/usr/bin/python3\n" + MOCK)
                tool.chmod(0o700)
            (binary / "python3").symlink_to("/usr/bin/python3")
            (base / "sandbox-probe.py").write_text("# mock diagnostic input\n")
            script = base / SCRIPT.name
            body = SCRIPT.read_text().replace("/usr/bin/", f"{binary}/")
            body = body.replace("PATH=/usr/bin:/bin", f"PATH={binary}:/usr/bin:/bin")
            body = body.replace("/run/nouveau-power-sandbox-validation", str(base / "runtime"))
            body = body.replace("[[ $EUID != 0 ]]", "[[ 1 != 0 ]]")
            script.write_text(body)
            env = dict(os.environ, SANDBOX_FIXTURE=directory, SANDBOX_SCENARIO=scenario, TMPDIR=directory)
            results = []
            for args in commands:
                checkpoint = args[1] if args and args[0] == "collect" else ""
                result = subprocess.run(["bash", str(script), *args], env=dict(env, CHECKPOINT=checkpoint),
                                        text=True, capture_output=True, timeout=15)
                results.append(result)
            events = (base / "events").read_text()
            self.assertFalse((base / "runtime").exists(), result.stdout)
            self.assertIn("finish", events, result.stdout)
            self.assertNotIn("SetPState", events)
            return (result if len(results) == 1 else results), events

    def test_graphical_prepare_checkpoints_and_cleanup(self):
        results, events = self.run_scenario("success", (
            ("prepare",), ("collect", "cancelled"), ("collect", "high"),
            ("collect", "restored"), ("cleanup",),
        ))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("configure graphical", events)
        self.assertNotIn("configure combined", events)
        self.assertIn("PASS graphical checkpoint high", results[2].stdout)
        self.assertIn("PASS graphical configuration removed", results[-1].stdout)

    def test_graphical_prepare_waits_for_broker_to_release_name(self):
        results, events = self.run_scenario("broker-race", (("prepare",), ("cleanup",)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("configure graphical", events)

    def test_graphical_prepare_refuses_incompatible_initial_state(self):
        result, events = self.run_scenario("invalid-initial", (("prepare",),))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("configure", events)

    def test_success_and_rollback(self):
        result, events = self.run_scenario("success")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("configure combined", events)
        self.assertIn("PASS restored configuration", result.stdout)

    def test_failed_privileged_preflight_releases_its_runtime_directory(self):
        result, events = self.run_scenario("preflight")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("configure", events)
        self.assertNotIn("unprivileged snapshot", events)

    def test_failed_activation_probe_or_mount_rolls_back(self):
        for scenario in ("activation", "probe", "mount"):
            with self.subTest(scenario=scenario):
                result, events = self.run_scenario(scenario)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("configure combined", events)
                self.assertIn("PASS restored configuration", result.stdout)

    def test_interruption_rolls_back(self):
        result, events = self.run_scenario("interrupt")
        self.assertEqual(result.returncode, 143, result.stdout)
        self.assertIn("configure bind", events)
        self.assertNotIn("configure leaf", events)
        self.assertIn("PASS restored configuration", result.stdout)


class SandboxRollbackTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("sandbox_probe", SCRIPT.with_name("sandbox-probe.py"))
        self.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.probe)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.runtime = base / "runtime"
        self.runtime.mkdir()
        self.dropins = base / "service.d"
        self.dropins.mkdir()
        self.dropin = self.dropins / "98-validation.conf"
        self.staged = self.runtime / "dropin"
        self.staged.write_text("[Service]\nBindReadOnlyPaths=/sys\n")
        paths = patch.multiple(self.probe, RUNTIME=self.runtime, DROPINS=self.dropins, DROPIN=self.dropin)
        paths.start()
        self.addCleanup(paths.stop)

    def test_removes_only_hardlinked_dropin(self):
        os.link(self.staged, self.dropin)
        unrelated = self.dropins / "local.conf"
        unrelated.write_text("# administrator file\n")
        with patch.object(self.probe, "trusted"), patch.object(self.probe, "prop", return_value="inactive"), \
                patch.object(self.probe, "command") as command:
            self.probe.restore()
        self.assertFalse(self.dropin.exists())
        self.assertFalse(self.staged.exists())
        self.assertEqual(unrelated.read_text(), "# administrator file\n")
        self.assertEqual([call.args[:2] for call in command.call_args_list],
                         [("systemctl", "stop"), ("systemctl", "daemon-reload")])

    def test_preserves_replaced_dropin(self):
        self.dropin.write_text("# replacement\n")
        with patch.object(self.probe, "trusted"), patch.object(self.probe, "command") as command:
            with self.assertRaisesRegex(ValueError, "was replaced"):
                self.probe.restore()
        self.assertTrue(self.staged.exists())
        self.assertEqual(self.dropin.read_text(), "# replacement\n")
        command.assert_not_called()
