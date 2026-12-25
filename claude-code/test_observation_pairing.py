"""Offline tests: each tool call keeps its own decision and at most one result."""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
HOOK = HERE / "ww_claude_code_gate.py"
INSTALLER = HERE / "init.py"
WEAK = {"label_strength": "weak", "source": "tool_exit"}
OK = {"stdout": "", "stderr": ""}


class GateError(Exception):
    pass


class FakeGate:
    def __init__(self):
        self.issued, self.reports = [], []
        self.down = self.reject_outcomes = False
        self.same_id = self.verdict = None

    def decide(self, **kwargs):
        if self.verdict:
            print(self.verdict)
        if self.down:
            raise GateError()
        self.issued.append(self.same_id or f"d{len(self.issued) + 1}")
        return SimpleNamespace(decision_id=self.issued[-1])

    def outcome(self, decision_id, outcome, observed=None):
        if observed != WEAK:
            raise AssertionError("not a weak tool-exit label")
        self.reports.append((decision_id, outcome))
        if self.reject_outcomes:
            raise GateError()


def call(command="pwd", use_id=None, session="s1"):
    event = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": command}}
    if use_id:
        event["tool_use_id"] = use_id
    return event


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.gate = FakeGate()
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.temp / "ww_gate_decisions.json"
        sdk = SimpleNamespace(WarmWinter=lambda **kwargs: self.gate, WarmWinterError=GateError)
        self.enterContext(patch.object(tempfile, "gettempdir", return_value=str(self.temp)))
        self.enterContext(patch.dict(sys.modules, {"warmwinter": sdk}))
        self.enterContext(patch.dict(os.environ, {"WARMWINTER_API_KEY": "ww_fixture"}, clear=True))

    def run_hook(self, mode, stdin):
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", [str(HOOK), mode]),
            patch.object(sys, "stdin", io.StringIO(stdin)),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(errors),
        ):
            runpy.run_path(str(HOOK), run_name="__main__")
        self.assertEqual(output.getvalue(), "")
        return errors.getvalue()

    def pre(self, event):
        return self.run_hook("pre", json.dumps({**event, "hook_event_name": "PreToolUse"}))

    def post(self, event, response=OK):
        return self.run_hook("post", json.dumps(
            {**event, "hook_event_name": "PostToolUse", "tool_response": response}))

    def report_failure(self, event, interrupted=False, mode="failure"):
        # The documented PostToolUseFailure shape: no tool_response, top-level error.
        return self.run_hook(mode, json.dumps(
            {**event, "hook_event_name": "PostToolUseFailure",
             "error": "Exit code 1\nfixture", "is_interrupt": interrupted, "duration_ms": 5}))

    def book(self):
        return json.loads(self.state.read_text())

    # ── calls that carry an identity ────────────────────────────────────────────
    def test_identical_overlapping_calls_complete_in_either_order(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.gate.issued.clear(), self.gate.reports.clear()
                calls = [call(use_id=f"a{reverse}"), call(use_id=f"b{reverse}")]
                for event in calls:
                    self.pre(event)
                for event in reversed(calls) if reverse else calls:
                    self.post(event)
                expected = [("d1", "success"), ("d2", "success")]
                self.assertEqual(self.gate.reports, expected[::-1] if reverse else expected)
                self.assertEqual(self.book(), {})

    def test_different_commands_and_different_sessions(self):
        calls = [call("pwd", "one"), call("ls", "two"),
                 call("pwd", "same", "s1"), call("pwd", "same", "s2")]
        for event in calls:
            self.pre(event)
        for event in reversed(calls):
            self.post(event)
        self.assertEqual([d for d, _ in self.gate.reports], ["d4", "d3", "d2", "d1"])

    def test_repeated_callback_before_the_other_result_takes_nothing(self):
        first, second = call(use_id="a"), call(use_id="b")
        self.pre(first), self.pre(second)
        self.post(second), self.post(second), self.report_failure(second)
        self.assertEqual(self.gate.reports, [("d2", "success")])
        self.post(first)
        self.assertEqual(self.gate.reports, [("d2", "success"), ("d1", "success")])

    def test_call_that_never_reports_is_not_credited_to_a_later_one(self):
        self.pre(call(use_id="denied"))          # permission denial: no result event
        self.pre(call(use_id="later"))
        self.post(call(use_id="later"))
        self.assertEqual(self.gate.reports, [("d2", "success")])
        self.assertEqual([v["decisions"] for v in self.book().values()], [[["d1", "shell_cmd"]]])

    def test_call_the_gate_could_not_judge_takes_no_other_decision(self):
        self.pre(call(use_id="judged"))
        self.gate.down = True
        self.pre(call(use_id="unjudged"))
        self.post(call(use_id="unjudged"))
        self.assertEqual(self.gate.reports, [])
        self.post(call(use_id="judged"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_rejected_outcome_report_is_not_retried_or_moved(self):
        self.pre(call(use_id="a")), self.pre(call(use_id="b"))
        self.gate.reject_outcomes = True
        self.post(call(use_id="a")), self.post(call(use_id="a"))
        self.post(call(use_id="b"))
        self.assertEqual(self.gate.reports, [("d1", "success"), ("d2", "success")])

    def test_call_judged_twice_gives_each_decision_one_result(self):
        # The same hook in the user's settings and in the project's.
        self.pre(call(use_id="a")), self.pre(call(use_id="a")), self.pre(call(use_id="b"))
        self.post(call(use_id="b"))
        for _ in range(3):
            self.report_failure(call(use_id="a"))
        self.assertEqual(self.gate.reports, [("d3", "success"), ("d1", "failure"), ("d2", "failure")])
        self.assertEqual(self.book(), {})

    def test_second_delivery_that_could_not_be_judged_keeps_the_first(self):
        self.pre(call(use_id="a"))
        self.gate.down = True
        self.pre(call(use_id="a"))
        self.post(call(use_id="a")), self.post(call(use_id="a"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_one_identity_for_two_different_calls_reports_neither(self):
        self.pre(call(use_id="reused")), self.pre(call("ls", "reused"))
        self.post(call(use_id="reused")), self.post(call("ls", "reused"))
        self.assertEqual(self.gate.reports, [])

    # ── failure events ──────────────────────────────────────────────────────────
    def test_documented_failure_event_reports_one_weak_failure(self):
        for mode in ("failure", "post"):         # the event name decides, not the argument
            with self.subTest(mode=mode):
                self.gate.issued.clear(), self.gate.reports.clear()
                self.pre(call(use_id=f"a-{mode}")), self.pre(call(use_id=f"b-{mode}"))
                self.report_failure(call(use_id=f"a-{mode}"), mode=mode)
                self.report_failure(call(use_id=f"a-{mode}"), mode=mode)
                self.post(call(use_id=f"b-{mode}"))
                self.assertEqual(self.gate.reports, [("d1", "failure"), ("d2", "success")])

    def test_interrupted_call_stays_open(self):
        self.pre(call(use_id="a"))
        self.report_failure(call(use_id="a"), interrupted=True)
        self.assertEqual(self.gate.reports, [])
        self.assertEqual(self.book(), {})

    def test_error_text_on_post_tool_use_is_left_to_the_failure_event(self):
        self.pre(call(use_id="a"))
        self.post(call(use_id="a"), "Exit code 1")
        self.assertEqual(self.gate.reports, [])
        self.report_failure(call(use_id="a"))
        self.assertEqual(self.gate.reports, [("d1", "failure")])

    def test_deferred_types_stay_open_on_both_result_events(self):
        push = "git push origin example"
        with patch.object(subprocess, "check_output", return_value="abc123\n"):
            for use_id in ("a", "b", "c"):
                self.pre(call(push, use_id))
        self.post(call(push, "a"))
        self.report_failure(call(push, "b"))
        self.post(call("echo rewritten", "c"))   # input rewritten after PreToolUse
        self.assertEqual(self.gate.reports, [])

    # ── calls without identity ──────────────────────────────────────────────────
    def test_distinct_calls_without_identity_still_report(self):
        self.pre(call("pwd")), self.pre(call("ls"))
        self.post(call("ls")), self.post(call("pwd"))
        self.assertEqual(self.gate.reports, [("d2", "success"), ("d1", "success")])

    def test_identical_calls_without_identity_report_nothing(self):
        self.pre(call()), self.pre(call())
        self.post(call()), self.post(call()), self.post(call())
        self.assertEqual(self.gate.reports, [])
        self.assertEqual(self.book(), {})
        self.pre(call()), self.post(call())      # unambiguous again once both are done
        self.assertEqual(self.gate.reports, [("d3", "success")])

    def test_unreported_call_without_identity_blocks_guessing_from_then_on(self):
        self.pre(call())                         # never reports back
        for _ in range(3):
            self.pre(call()), self.post(call())
        self.assertEqual(self.gate.reports, [])

    def test_unjudged_call_without_identity_never_takes_another_decision(self):
        for first_down in (True, False):
            for first_finishes_first in (True, False):
                with self.subTest(first_down=first_down, first=first_finishes_first):
                    command = f"echo {first_down} {first_finishes_first}"
                    self.gate.down = first_down
                    self.pre(call(command))
                    self.gate.down = not first_down
                    self.pre(call(command))
                    self.gate.down = False
                    self.post(call(command)), self.post(call(command))
                    self.assertEqual(self.gate.reports, [])

    def test_identity_missing_on_one_side_reports_nothing(self):
        self.pre(call("pwd", "a"))
        self.post(call("pwd"))                   # result lost its identity
        self.pre(call("ls"))
        self.post(call("ls", "b"))               # result gained one
        self.pre(call("id", "c")), self.pre(call("id"))
        self.post(call("id"))                    # could be either open call
        self.assertEqual(self.gate.reports, [])
        self.post(call("pwd", "a"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_replayed_gate_decision_is_kept_once(self):
        self.gate.same_id = "d-same"
        self.pre(call(use_id="a")), self.pre(call(use_id="a"))
        self.post(call(use_id="a")), self.post(call(use_id="a"))
        self.assertEqual(self.gate.reports, [("d-same", "success")])

    # ── bookkeeping faults ──────────────────────────────────────────────────────
    def test_book_holds_no_tool_input_or_identifiers(self):
        self.pre(call("echo PRIVATE-INPUT", "PRIVATE-USE-ID", "PRIVATE-SESSION"))
        self.pre(call("echo PRIVATE-OTHER", session="PRIVATE-SESSION"))
        files = [p for p in self.temp.rglob("*") if p.is_file()]
        self.assertGreaterEqual(len(files), 2)
        for path in files:
            self.assertNotIn("PRIVATE", path.name)
            if path.suffix != ".lock":
                self.assertNotIn(b"PRIVATE", path.read_bytes())

    def test_old_identity_entries_are_dropped(self):
        self.pre(call(use_id="old"))
        week_later = time.time() + 8 * 24 * 3600
        with patch.object(time, "time", return_value=week_later):
            self.pre(call(use_id="new"))
        self.assertEqual([v["decisions"] for v in self.book().values()], [[["d2", "shell_cmd"]]])

    def test_damaged_book_and_leftover_partial_write_do_not_stop_the_hook(self):
        self.state.write_text('{"id:trunc')
        (self.temp / "ww_gate_decisions.json.dead.tmp").write_text("{")
        self.pre(call(use_id="a")), self.post(call(use_id="a"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_odd_entries_in_the_book_do_not_stop_the_rest(self):
        for entry in ({"decision_id": "d", "at": "yesterday"}, {"decisions": [["d", "t"]], "input": "x", "at": None},
                      {"decisions": [], "input": "x", "at": 9e9}, {"decisions": ["d"], "input": "x", "at": 9e9}, {}, [], 7, None):
            with self.subTest(entry=entry):
                self.gate.issued.clear(), self.gate.reports.clear()
                self.state.write_text(json.dumps({"id:odd": entry}))
                self.assertEqual(self.pre(call(use_id="a")) + self.post(call(use_id="a")), "")
                self.assertEqual(self.gate.reports, [("d1", "success")])
                self.assertEqual(self.book(), {})

    def test_what_the_sdk_prints_stays_off_stdout(self):
        self.gate.verdict = "[warmwinter] ESCALATE"
        self.assertIn("ESCALATE", self.pre(call(use_id="a")))   # run_hook checks stdout

    def test_blocked_replace_is_retried_then_abandoned_without_losing_the_book(self):
        real_replace, blocked = os.replace, [PermissionError(), PermissionError()]

        def flaky(src, dst):
            if blocked:
                raise blocked.pop()
            real_replace(src, dst)

        with patch.object(os, "replace", side_effect=flaky):
            self.pre(call(use_id="a"))
        before = self.state.read_text()
        started = time.monotonic()
        with patch.object(os, "replace", side_effect=PermissionError()):
            self.assertIn("PermissionError", self.pre(call(use_id="b")))
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(self.state.read_text(), before)
        self.assertEqual(list(self.temp.glob("*.tmp")), [])

    def test_unreadable_input_and_unwritable_book_stay_silent(self):
        self.run_hook("pre", "not json")
        self.run_hook("post", "{}")
        self.state.mkdir()                       # neither readable nor replaceable
        self.pre(call(use_id="a")), self.post(call(use_id="a"))
        self.assertEqual(self.gate.reports, [])

    def test_held_lock_is_waited_for_briefly_and_released_when_its_owner_dies(self):
        holder = subprocess.Popen(
            [sys.executable, "-I", "-c", (
                "import os, sys, time\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                "if os.name == 'nt':\n"
                "    import msvcrt; msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)\n"
                "else:\n"
                "    import fcntl; fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "print('held', flush=True)\n"
                "time.sleep(60)\n"), str(self.state) + ".lock"],
            stdout=subprocess.PIPE, text=True, env=dict(SYSTEM_ENV))
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            started = time.monotonic()
            self.pre(call(use_id="blocked"))
            self.assertLess(time.monotonic() - started, 15)
            self.assertFalse(self.state.exists())
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        self.pre(call(use_id="a")), self.post(call(use_id="a"))
        self.assertEqual(self.gate.reports, [("d2", "success")])


# Only what the interpreter needs to start: no credentials or live settings.
SYSTEM_ENV = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}

STUB_SDK = '''\
import json, os, types, uuid


class WarmWinterError(Exception):
    pass


class WarmWinter:
    def __init__(self, **kwargs):
        pass

    def decide(self, **kwargs):
        return types.SimpleNamespace(decision_id="decision-" + os.environ["FIXTURE_CALL"])

    def outcome(self, decision_id, outcome, observed=None):
        report = os.path.join(os.environ["FIXTURE_REPORTS"], uuid.uuid4().hex)
        with open(report, "x") as out:
            json.dump([os.environ["FIXTURE_CALL"], decision_id, outcome], out)
'''

# Imports first and then reports ready, so that the hook's next step is reading its
# event. Writing the events releases every process into the book at once.
LAUNCHER = '''\
import runpy, sys
stubs, ready, hook, mode = sys.argv[1:]
sys.path.insert(0, stubs)
import json, hashlib, tempfile, subprocess, contextlib, warmwinter
open(ready, "x").close()
sys.argv = [hook, mode]
runpy.run_path(hook, run_name="__main__")
'''


class ConcurrentProcessTests(unittest.TestCase):
    """Real processes, as Claude Code runs them, released at the same moment.

    32 writers per phase is twice the 16 cores of a large developer machine and
    far more than a CI runner has, so the operating system must preempt some of
    them inside a read-modify-write. All three kinds of call share one book.
    A book without a lock or atomic replace loses entries under this load.
    """

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.temp / "stubs").mkdir()
        (self.temp / "reports").mkdir()
        (self.temp / "stubs" / "warmwinter.py").write_text(STUB_SDK)
        (self.temp / "launcher.py").write_text(LAUNCHER)

    def wave(self, mode, events):
        processes, ready = [], []
        try:
            for number in range(len(events)):
                ready.append(self.temp / f"ready-{mode}-{number}")
                env = {**SYSTEM_ENV, "TEMP": str(self.temp), "TMP": str(self.temp),
                       "TMPDIR": str(self.temp), "FIXTURE_CALL": str(number),
                       "FIXTURE_REPORTS": str(self.temp / "reports"),
                       "WARMWINTER_API_KEY": "ww_fixture",
                       "WARMWINTER_BASE_URL": "http://127.0.0.1:9"}
                process = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-B", str(self.temp / "launcher.py"),
                     str(self.temp / "stubs"), str(ready[-1]), str(HOOK), mode],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env=env, text=True)
                processes.append(process)
            # The limits only stop a hang: one slow processor needs about 30 seconds here.
            deadline = time.monotonic() + 120
            while not all(path.exists() for path in ready):
                self.assertLess(time.monotonic(), deadline, "processes did not start")
                time.sleep(0.01)
            for process, event in zip(processes, events):
                process.stdin.write(json.dumps(event))
                process.stdin.close()
                process.stdin = None
            for process in processes:
                output, errors = process.communicate(timeout=120)
                # The unrepaired hook can raise here; the pairing assertion below
                # is what reports the damage, so only stdout is asserted per process.
                self.assertEqual(output, "", errors)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_simultaneous_processes_lose_no_change_and_guess_nothing(self):
        identified = [call(use_id=f"toolu_{n}") for n in range(12)]   # identical input
        distinct = [call(f"echo {n}") for n in range(12)]             # no identity
        ambiguous = [call("ls") for _ in range(8)]                    # no identity
        events = identified + distinct + ambiguous
        self.wave("pre", [{**e, "hook_event_name": "PreToolUse"} for e in events])
        self.wave("post", [{**e, "hook_event_name": "PostToolUse", "tool_response": OK}
                           for e in events])
        reports = sorted(
            (json.loads(p.read_text()) for p in (self.temp / "reports").iterdir()),
            key=lambda report: int(report[0]))
        # Every attributable call gets exactly its own result; the rest get none.
        expected = [[str(n), f"decision-{n}", "success"] for n in range(24)]
        own = [sum(r in expected[first:first + 12] for r in reports) for first in (0, 12)]
        self.assertTrue(reports == expected, (
            f"own result: {own[0]}/12 identical with identity, {own[1]}/12 distinct "
            f"without; {len(reports) - sum(own)} results credited wrongly or guessed"))
        self.assertEqual(json.loads((self.temp / "ww_gate_decisions.json").read_text()), {})


class InstallerFailureHookTests(unittest.TestCase):
    def test_upgrade_adds_only_the_missing_failure_hook(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings_file = path / "home" / ".claude" / "settings.json"
        settings_file.parent.mkdir(parents=True)
        old = {event: [{"matcher": "Bash", "hooks": [{"type": "command", "command":
               f'"python" "/old/ww_claude_code_gate.py" {arg}'}]}]
               for event, arg in (("PreToolUse", "pre"), ("PostToolUse", "post"))}
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}
        settings_file.write_text(json.dumps({"hooks": {**old, "PostToolUseFailure": [other]}}))
        with (
            patch.object(Path, "home", return_value=path / "home"),
            patch.object(Path, "cwd", return_value=path / "project"),
            patch.dict(sys.modules, {"warmwinter": SimpleNamespace()}),
            patch.dict(os.environ, clear=True),
            patch.object(sys, "argv", [str(INSTALLER), "--key", "ww_fixture"]),
        ):
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()):
                    runpy.run_path(str(INSTALLER), run_name="__main__")
        hooks = json.loads(settings_file.read_text())["hooks"]
        self.assertEqual(hooks["PreToolUse"], old["PreToolUse"])
        self.assertEqual(hooks["PostToolUse"], old["PostToolUse"])
        self.assertEqual(hooks["PostToolUseFailure"][0], other)
        self.assertEqual(len(hooks["PostToolUseFailure"]), 2)
        self.assertTrue(hooks["PostToolUseFailure"][1]["hooks"][0]["command"]
                        .endswith('ww_claude_code_gate.py" failure'))

    def test_manual_snippet_registers_all_three_events(self):
        hooks = json.loads((HERE / "settings.snippet.json").read_text())["hooks"]
        matchers = set()
        for event, arg in (("PreToolUse", "pre"), ("PostToolUse", "post"),
                           ("PostToolUseFailure", "failure")):
            [entry] = hooks[event]
            matchers.add(entry["matcher"])
            self.assertTrue(entry["hooks"][0]["command"].endswith(f".py {arg}"))
        self.assertEqual(len(matchers), 1)


if __name__ == "__main__":
    unittest.main()
