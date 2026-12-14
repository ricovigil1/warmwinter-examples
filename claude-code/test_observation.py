"""Offline regression tests for the public Claude Code observer and installer."""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


HERE = Path(__file__).resolve().parent
HOOK = HERE / "ww_claude_code_gate.py"
INSTALLER = HERE / "init.py"
SHELL = {"tool_name": "Bash", "tool_input": {"command": "npm test"}}


class GateUnavailable(Exception):
    pass


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.gate = Mock()
        self.sdk = SimpleNamespace(
            WarmWinter=Mock(return_value=self.gate), WarmWinterError=GateUnavailable
        )
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.state = Path(temp) / "ww_gate_decisions.json"
        self.enterContext(patch.object(tempfile, "gettempdir", return_value=temp))
        self.enterContext(patch.dict(sys.modules, {"warmwinter": self.sdk}))
        self.enterContext(patch.dict(os.environ, clear=True))

    def run_hook(self, event_arg, event):
        output = io.StringIO()
        with (
            patch.object(sys, "argv", [str(HOOK), event_arg]),
            patch.object(sys, "stdin", io.StringIO(json.dumps(event))),
            contextlib.redirect_stdout(output),
        ):
            runpy.run_path(str(HOOK), run_name="__main__")
        self.assertEqual(output.getvalue(), "")

    def test_modes_and_verdicts_never_produce_permission_output(self):
        os.environ["WARMWINTER_API_KEY"] = "ww_fixture"
        for mode in (None, "shadow", "enforce", "ENFORCE", "unknown", ""):
            for verdict in ("act", "escalate", "abstain"):
                with self.subTest(mode=mode, verdict=verdict):
                    if mode is not None:
                        os.environ["WW_GATE_MODE"] = mode
                    self.gate.decide.reset_mock()
                    self.gate.decide.return_value = SimpleNamespace(
                        decision_id="decision-1", verdict=verdict, cell_state="verified",
                        calibrated_confidence=0.9, reasons=["fixture"],
                    )
                    self.run_hook("pre", SHELL)
                    self.gate.decide.assert_called_once()
                    self.assertEqual(
                        self.gate.decide.call_args.kwargs["context"],
                        {"tool": "Bash", "mode": "shadow"},
                    )
                    self.assertEqual(list(json.loads(self.state.read_text()).values()), ["decision-1"])

    def test_observation_reports_success_and_failure(self):
        os.environ.update(WARMWINTER_API_KEY="ww_fixture", WW_GATE_MODE="enforce")
        self.gate.decide.return_value = SimpleNamespace(decision_id="decision-1")
        for outcome, response in (("success", {}), ("failure", {"error": "tool failed"})):
            with self.subTest(outcome=outcome):
                self.gate.outcome.reset_mock()
                self.run_hook("pre", SHELL)
                self.run_hook("post", {**SHELL, "tool_response": response})
                self.gate.outcome.assert_called_once_with(
                    "decision-1", outcome,
                    observed={"label_strength": "weak", "source": "tool_exit"},
                )
                self.assertEqual(json.loads(self.state.read_text()), {})

    def test_deferred_observation_preserves_the_revision_join(self):
        os.environ.update(WARMWINTER_API_KEY="ww_fixture", WW_GATE_MODE="enforce")
        self.gate.decide.return_value = SimpleNamespace(decision_id="decision-2")
        event = {"tool_name": "Bash", "tool_input": {"command": "git push origin example"}}
        with patch.object(subprocess, "check_output", return_value="abc123\n"):
            self.run_hook("pre", event)
        self.run_hook("post", event)
        request = self.gate.decide.call_args.kwargs
        self.assertEqual(request["context"]["commit_sha"], "abc123")
        self.assertEqual(request["idempotency_key"], "git_push:abc123")
        self.gate.outcome.assert_not_called()

    def test_missing_key_and_outage_leave_permission_flow_unaltered(self):
        os.environ["WW_GATE_MODE"] = "enforce"
        self.run_hook("pre", SHELL)
        self.run_hook("post", SHELL)
        self.sdk.WarmWinter.assert_not_called()

        os.environ["WARMWINTER_API_KEY"] = "ww_fixture"
        self.gate.decide.side_effect = GateUnavailable()
        self.run_hook("pre", SHELL)
        self.assertFalse(self.state.exists())
        self.run_hook("post", SHELL)
        self.gate.decide.assert_called_once()
        self.gate.outcome.assert_not_called()
        self.assertEqual(json.loads(self.state.read_text()), {})


class InstallerTests(unittest.TestCase):
    def setUp(self):
        path = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(path) / "home"
        self.project = Path(path) / "project"
        self.managed_hook = self.home / ".warmwinter" / "hook" / HOOK.name
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(Path, "cwd", return_value=self.project))
        self.enterContext(patch.dict(sys.modules, {"warmwinter": SimpleNamespace()}))
        self.enterContext(patch.dict(os.environ, clear=True))

    def run_installer(self, *args):
        with (
            patch.object(sys, "argv", [str(INSTALLER), *args]),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            runpy.run_path(str(INSTALLER), run_name="__main__")

    def test_enforce_flag_exits_before_writing_or_enrolling(self):
        with (
            patch("urllib.request.urlopen", side_effect=AssertionError("network request")),
            self.assertRaises(SystemExit) as exited,
        ):
            self.run_installer("--mode", "enforce", "--device")
        self.assertEqual(exited.exception.code, 2)
        self.assertFalse(self.home.exists())
        self.assertFalse(self.project.exists())

    def test_upgrade_replaces_managed_copy_and_resets_stale_settings(self):
        self.managed_hook.parent.mkdir(parents=True)
        self.managed_hook.write_text("# previous installed copy\n")
        for scope in ("global", "project"):
            with self.subTest(scope=scope):
                directory = (self.home if scope == "global" else self.project) / ".claude"
                directory.mkdir(parents=True)
                hooks_path = directory / "settings.json"
                env_path = hooks_path if scope == "global" else directory / "settings.local.json"
                permissions = {"ask": ["Bash"]}
                hooks_path.write_text(json.dumps({"permissions": permissions}))
                env = {"WW_GATE_MODE": "enforce", "UNRELATED": "keep"}
                previous = json.loads(env_path.read_text()) if env_path.exists() else {}
                env_path.write_text(json.dumps({**previous, "env": env}))

                self.run_installer("--key", "ww_fixture", "--mode", "shadow", "--scope", scope)
                self.run_installer("--key", "ww_fixture", "--scope", scope)

                self.assertEqual(self.managed_hook.read_bytes(), HOOK.read_bytes())
                self.assertEqual(json.loads(env_path.read_text())["env"]["WW_GATE_MODE"], "shadow")
                self.assertEqual(json.loads(env_path.read_text())["env"]["UNRELATED"], "keep")
                settings = json.loads(hooks_path.read_text())
                self.assertEqual(settings["permissions"], permissions)
                for event, arg in (("PreToolUse", "pre"), ("PostToolUse", "post")):
                    entries = settings["hooks"][event]
                    self.assertEqual(len(entries), 1)
                    command = entries[0]["hooks"][0]["command"]
                    self.assertTrue(command.endswith(f'"{self.managed_hook}" {arg}'))


if __name__ == "__main__":
    unittest.main()
