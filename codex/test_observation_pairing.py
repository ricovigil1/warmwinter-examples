"""Offline tests: each Codex call keeps its own decision and at most one result."""

import contextlib
import errno
import importlib.util
import io
import itertools
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
HOOK = HERE / "ww_codex_gate.py"
CLAUDE_HOOK = HERE.parent / "claude-code" / "ww_claude_code_gate.py"
WEAK = {"label_strength": "weak", "source": "codex_tool_exit"}
OK = {"content": [], "isError": False}
FAILED = {"error": "failed"}
HOUR = 3600


class GateError(Exception):
    pass


class FakeGate:
    def __init__(self, label=WEAK):
        self.issued, self.reports, self.requests, self.label = [], [], [], label
        self.down = self.reject_outcomes = False
        self.same_id = self.verdict = None

    def decide(self, **kwargs):
        self.requests.append(kwargs)
        if self.verdict:
            print(self.verdict)
        if self.down:
            raise GateError()
        self.issued.append(self.same_id or f"d{len(self.issued) + 1}")
        return SimpleNamespace(decision_id=self.issued[-1])

    def outcome(self, decision_id, outcome, observed=None):
        if observed != self.label:
            raise AssertionError("not a weak tool-exit label")
        self.reports.append((decision_id, outcome))
        if self.reject_outcomes:
            raise GateError()


def call(use_id=None, path="a.txt", session="s1", turn="t1", **fields):
    """One event with the fields Codex sends. An MCP tool, because its result says how it ended."""
    event = {"session_id": session, "turn_id": turn, "cwd": "/PRIVATE-CWD", "model": "m",
             "permission_mode": "default", "transcript_path": None,
             "tool_name": "mcp__files__read", "tool_input": {"path": path}, **fields}
    if use_id is not None:
        event["tool_use_id"] = use_id
    return event


def shell(command, use_id=None, **fields):
    return call(use_id, tool_name="Bash", tool_input={"command": command}, **fields)


class HookTestCase(unittest.TestCase):
    def setUp(self):
        self.gate = FakeGate()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.shared, self.home = self.root / "tmp", self.root / "home"
        self.shared.mkdir(), self.home.mkdir()
        sdk = SimpleNamespace(WarmWinter=lambda **kwargs: self.gate, WarmWinterError=GateError)
        self.enterContext(patch.object(tempfile, "gettempdir", return_value=str(self.shared)))
        self.enterContext(patch.dict(sys.modules, {"warmwinter": sdk}))
        self.enterContext(patch.dict(os.environ, {
            "WARMWINTER_API_KEY": "ww_fixture", "HOME": str(self.home),
            "TEMP": str(self.shared)}, clear=True))

    def run_hook(self, mode, stdin, hook=HOOK):
        """The whole hook program, inside this process. It must never print on stdout or fail."""
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", [str(hook), mode]),
            patch.object(sys, "stdin", io.StringIO(stdin)),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(errors),
        ):
            runpy.run_path(str(hook), run_name="__main__")
        self.assertEqual(output.getvalue(), "")
        return errors.getvalue()

    def pre(self, event, **kwargs):
        return self.run_hook("pre", json.dumps(
            {**event, "hook_event_name": "PreToolUse"}), **kwargs)

    def post(self, event, response=OK, **kwargs):
        return self.run_hook("post", json.dumps(
            {**event, "hook_event_name": "PostToolUse", "tool_response": response}), **kwargs)

    def book_file(self):
        [path] = self.root.rglob("*decisions.json")
        return path

    def open_decisions(self):
        """The decisions that a later result could still claim."""
        return [d for d in self.gate.issued if f'"{d}"' in self.book_file().read_text()]

    def forget(self):
        self.gate.issued.clear(), self.gate.reports.clear()


class CallsWithIdTests(HookTestCase):
    def test_overlapping_calls_complete_in_either_order(self):
        for path in ("a.txt", "b.txt"):          # identical input, then distinct input
            for reverse in (False, True):
                with self.subTest(second=path, reverse=reverse):
                    self.forget()
                    calls = [call(f"1-{path}-{reverse}"), call(f"2-{path}-{reverse}", path)]
                    for event in calls:
                        self.pre(event)
                    for event in reversed(calls) if reverse else calls:
                        self.post(event)
                    expected = [("d1", "success"), ("d2", "success")]
                    self.assertEqual(self.gate.reports, expected[::-1] if reverse else expected)
                    self.assertEqual(self.open_decisions(), [])

    def test_two_sessions_and_two_turns(self):
        calls = [call("same", session="s1"), call("same", session="s2"),
                 call("x", turn="t1"), call("y", turn="t2")]
        for event in calls:
            self.pre(event)
        for event in reversed(calls):
            self.post(event)
        self.assertEqual([d for d, _ in self.gate.reports], ["d4", "d3", "d2", "d1"])

    def test_command_that_outlives_its_turn_reports_in_a_later_one(self):
        # A later poll sends the first call's event: its own ID, but the turn of the poll.
        self.pre(shell("make", "long", turn="t1")), self.pre(call("next", turn="t2"))
        self.post(shell("make", "long", turn="t2")), self.post(call("next", turn="t2"), FAILED)
        self.assertEqual(self.gate.reports, [("d1", "success"), ("d2", "failure")])

    def test_repeated_and_late_callbacks_take_nothing_else(self):
        self.pre(call("a")), self.post(call("a"))
        self.pre(call("b"))
        self.post(call("a"))                     # the first result once more
        self.assertEqual(self.gate.reports, [("d1", "success")])
        self.post(call("b"), FAILED), self.post(call("b"))
        self.assertEqual(self.gate.reports, [("d1", "success"), ("d2", "failure")])

    def test_denied_or_dropped_call_leaves_the_next_one_alone(self):
        self.pre(call("denied")), self.pre(call("later"))
        self.post(call("later"))
        self.assertEqual(self.gate.reports, [("d2", "success")])
        self.assertEqual(self.open_decisions(), ["d1"])

    def test_interrupt_is_no_result_and_a_background_command_can_still_report(self):
        self.pre(shell("make", "a"))
        # The Interrupt event names no call. It is not registered, and harmless if it were.
        interrupt = {"session_id": "s1", "turn_id": "t1", "hook_event_name": "Interrupt"}
        self.run_hook("post", json.dumps(interrupt))
        self.pre(call("b", turn="t2")), self.post(call("b", turn="t2"))
        self.assertEqual(self.gate.reports, [("d2", "success")])
        self.post(shell("make", "a", turn="t2"))
        self.assertEqual(self.gate.reports, [("d2", "success"), ("d1", "success")])

    def test_call_the_gate_could_not_judge_takes_no_other_decision(self):
        self.pre(call("judged"))
        self.gate.down = True
        self.pre(call("unjudged"))
        self.post(call("unjudged"))
        self.assertEqual(self.gate.reports, [])
        self.post(call("judged"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_rejected_report_is_not_retried_or_moved(self):
        self.pre(call("a")), self.pre(call("b"))
        self.gate.reject_outcomes = True
        self.post(call("a")), self.post(call("a")), self.post(call("b"))
        self.assertEqual(self.gate.reports, [("d1", "success"), ("d2", "success")])

    def test_hook_installed_twice_gives_each_decision_one_result(self):
        self.pre(call("a")), self.pre(call("a")), self.pre(call("b"))
        self.post(call("b"))
        for _ in range(3):
            self.post(call("a"), FAILED)
        self.assertEqual(self.gate.reports,
                         [("d3", "success"), ("d1", "failure"), ("d2", "failure")])
        self.assertEqual(self.open_decisions(), [])
        self.forget()
        self.gate.same_id = "replayed"           # the Gate answers both with one decision
        self.pre(call("c")), self.pre(call("c"))
        self.post(call("c")), self.post(call("c"))
        self.assertEqual(self.gate.reports, [("replayed", "success")])

    def test_one_id_for_two_different_calls_credits_neither(self):
        # Codex passes the provider's ID on unchecked, so it can come back.
        for name, second in (("input", call("x", "b.txt")), ("turn", call("x", turn="t2"))):
            with self.subTest(other=name):
                first, second = ({**e, "session_id": name} for e in (call("x"), second))
                self.pre(first), self.pre(second)
                self.post(second), self.post(first)
                self.assertEqual(self.gate.reports, [])

    def test_id_that_comes_back_does_not_pick_up_the_older_result(self):
        # Also with the same input: only a shell command can report in a later turn.
        for path in ("b.txt", "a.txt"):
            with self.subTest(second_input=path):
                self.forget()
                first, second = call("x", session=path), call("x", path, session=path, turn="t2")
                self.pre(first), self.post(first)
                self.pre(second)
                self.post(first)                 # the first result once more
                self.post(second, FAILED)
                self.assertEqual(self.gate.reports, [("d1", "success"), ("d2", "failure")])

    def test_result_with_rewritten_input_still_has_its_id(self):
        self.pre(call("a", "a.txt"))
        self.post(call("a", "uploaded-1"))       # MCP reports the input it really used
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_review_without_execution_opens_nothing(self):
        self.pre(call("a", review_only=True))
        self.assertEqual(self.gate.requests, [])
        self.pre(call("a")), self.post(call("a"))
        self.assertEqual(self.gate.reports, [("d1", "success")])


class ResultTests(HookTestCase):
    def test_stated_results(self):
        patch_call = {"tool_name": "apply_patch", "tool_input": {"command": "*** Begin Patch"}}
        for name, fields, response, expected in (
            ("mcp ok", {}, OK, "success"),
            ("mcp error", {}, {"content": [], "isError": True}, "failure"),
            ("error", {}, FAILED, "failure"),
            ("exit code", {"tool_name": "Bash"}, {"exit_code": 2, "output": ""}, "failure"),
            ("exit zero", {"tool_name": "Bash"}, {"exit_code": 0, "output": ""}, "success"),
            ("patch", patch_call, "Success. Updated the following files:", "success"),
        ):
            with self.subTest(name):
                self.forget()
                self.pre(call(name, **fields)), self.post(call(name, **fields), response)
                self.assertEqual(self.gate.reports, [("d1", expected)])

    def test_output_text_of_a_shell_command_is_no_evidence_of_success(self):
        # Codex sends the same event for exit status 0 and 1: the output, without the status.
        for number, output in enumerate(("3 passed", "bash: nope: command not found", "", None)):
            with self.subTest(output=output):
                self.pre(shell("make test", f"c{number}"))
                self.post(shell("make test", f"c{number}"), output)
                self.assertEqual(self.gate.reports, [])
                self.assertEqual(self.open_decisions(), [])

    def test_push_and_deploy_stay_open_for_a_later_report(self):
        with patch.object(subprocess, "check_output", return_value="abc123\n"):
            for use_id, command in (("a", "git push origin x"), ("b", "kubectl apply -f x"),
                                    ("c", "git push origin x")):
                self.pre(shell(command, use_id))
        self.assertEqual(self.gate.requests[0]["idempotency_key"], "codex:gitpush:abc123")
        self.post(shell("git push origin x", "a"), {"exit_code": 0})
        self.post(shell("kubectl apply -f x", "b"), {"exit_code": 0})
        self.post(shell("echo rewritten", "c"), {"exit_code": 0})
        self.assertEqual(self.gate.reports, [])


class CallsWithoutIdTests(HookTestCase):
    def test_single_calls_still_report(self):
        for missing in (None, "", 7):
            with self.subTest(tool_use_id=missing):
                self.forget()
                first, second = call(missing, f"1{missing}"), call(missing, f"2{missing}")
                self.pre(first), self.pre(second)
                self.post(second, FAILED), self.post(first)
                self.assertEqual(self.gate.reports, [("d2", "failure"), ("d1", "success")])

    def test_identical_calls_in_two_sessions_are_not_confused(self):
        self.pre(call(session="s1")), self.pre(call(session="s2"))
        self.post(call(session="s2"), FAILED), self.post(call(session="s1"))
        self.assertEqual(self.gate.reports, [("d2", "failure"), ("d1", "success")])

    def test_identical_calls_report_nothing(self):
        for turn in ("t1", "t2"):                # a result can name a later turn than its call
            with self.subTest(second_call_in=turn):
                first, second = call(session=turn), call(session=turn, turn=turn)
                self.pre(first), self.pre(second)
                self.post(second), self.post(first), self.post(first)
                self.assertEqual(self.gate.reports, [])
                self.assertEqual(self.open_decisions(), [])

    def test_late_repeat_of_a_finished_call_is_not_credited_to_an_identical_one(self):
        self.pre(call()), self.post(call())      # the first one succeeds
        self.pre(call())                         # an identical one starts
        self.post(call())                        # the first result once more
        self.post(call(), FAILED)                # the second one fails
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_repeat_without_a_known_call_is_not_credited_to_a_later_one(self):
        self.post(call())                        # its call was never recorded
        self.pre(call()), self.post(call())
        self.assertEqual(self.gate.reports, [])

    def test_denied_call_stops_identical_ones_for_a_day_and_not_forever(self):
        start = time.time()
        self.pre(call())                         # denied: nothing ever reports back
        for hours, expected in ((1, []), (30, [("d3", "success")])):
            with patch.object(time, "time", return_value=start + hours * HOUR):
                self.pre(call()), self.post(call())
            self.assertEqual(self.gate.reports, expected)

    def test_call_that_began_beside_an_identical_one_stays_open(self):
        start = time.time()
        for hours, step in ((0, self.pre), (23, self.pre), (25, self.post)):
            with patch.object(time, "time", return_value=start + hours * HOUR):
                step(call())
        self.assertEqual(self.gate.reports, [])  # the first one may have run for 25 hours

    def test_identical_call_whose_record_failed_still_counts(self):
        start = time.time()
        for hours in (0, 30):                    # after 30 hours the first marker is gone
            with self.subTest(hours=hours):
                event = call(session=f"s{hours}")
                self.pre(event)
                with patch.object(time, "time", return_value=start + hours * HOUR):
                    with patch.object(json, "dump", side_effect=OSError(errno.ENOSPC, "full")):
                        self.pre(event)
                    self.post(event)
                self.assertEqual(self.gate.reports, [])

    def test_unjudged_call_never_takes_another_decision(self):
        for first_down, second_id in ((True, None), (False, None), (True, "x"), (False, "y")):
            with self.subTest(first_down=first_down, second_id=second_id):
                event = call(path=f"{first_down}-{second_id}")
                self.gate.down = first_down
                self.pre(event)
                self.gate.down = not first_down
                self.pre({**event, "tool_use_id": second_id})
                self.gate.down = False
                self.post(event), self.post(event)       # both results come without an ID
                self.assertEqual(self.gate.reports, [])

    def test_no_order_of_two_identical_calls_credits_the_wrong_one(self):
        """Every order of two calls with two callbacks each, with the ID present, missing or
        lost on one side. A dropped callback is covered too: it is one that comes last."""
        spec = importlib.util.spec_from_file_location("ww_codex_gate_under_test", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        book = {}                                # in memory: only the matching is of interest here
        hook._locked, hook._load, hook._save = contextlib.nullcontext, lambda: book, lambda _: None
        hook.STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        orders = sorted(o for o in set(itertools.permutations("AAABBB")) if o[0] == "A")
        sides = list(itertools.product((True, False), repeat=2))   # on the call, on its results
        wrong, lost = [], []
        for number, (order, a, b) in enumerate(itertools.product(orders, sides, sides)):
            has_id, started, credited = {"A": a, "B": b}, set(), []
            for name in order:
                event = call(name if has_id[name][name in started] else None, session=f"s{number}")
                if name not in started:
                    started.add(name)
                    self.gate.same_id = name     # the decision is named after its call
                    hook.pre(event)
                    continue
                self.gate.reports.clear()
                hook.post({**event, "tool_response": OK})
                credited += [decision for decision, _ in self.gate.reports]
                if any(decision != name for decision, _ in self.gate.reports):
                    wrong.append(("".join(order), has_id))
            if len(credited) != len(set(credited)):
                wrong.append(("".join(order), has_id))
            lost += [("".join(order), name) for name in "AB"
                     if all(has_id[name]) and name not in credited]
        self.assertEqual((len(wrong), wrong[:2]), (0, []), "results credited to the wrong call")
        self.assertEqual((len(lost), lost[:2]), (0, []), "calls with an ID that lost their result")


class BookkeepingTests(HookTestCase):
    def test_nothing_private_is_stored_or_sent(self):
        for event in (call("PRIVATE-ID", "PRIVATE-PATH", "PRIVATE-SESSION", "PRIVATE-TURN"),
                      shell("echo PRIVATE-INPUT", session="PRIVATE-SESSION")):
            self.pre(event), self.pre({**event, "tool_name": "mcp__files__write"})
            self.post(event, {"output": "PRIVATE-OUTPUT"})
        self.assertNotIn("PRIVATE", repr(self.gate.requests))
        self.assertNotIn("PRIVATE", self.book_file().read_text())
        self.assertNotIn("PRIVATE", " ".join(p.name for p in self.root.rglob("*")))

    def test_without_a_key_nothing_is_asked_or_written(self):
        del os.environ["WARMWINTER_API_KEY"]
        self.pre(call("a")), self.post(call("a"))
        self.assertEqual((self.gate.requests, self.gate.reports), ([], []))
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [])

    def test_call_with_an_id_is_remembered_for_a_week(self):
        start = time.time()
        self.pre(call("a")), self.pre(call("b"))
        for days, use_id in ((6, "a"), (8, "b")):
            with patch.object(time, "time", return_value=start + days * 24 * HOUR):
                self.post(call(use_id))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_damaged_book_loses_results_but_never_misplaces_them(self):
        for number, damage in enumerate(("", '{"id-trunc', "[]", "7", "\x00" * 64)):
            with self.subTest(damage=damage):
                self.forget()
                before, after = call(session=f"s{number}"), call("a", session=f"s{number}")
                self.pre(before)                 # its record is lost
                self.book_file().write_text(damage)
                self.pre(before)                 # looks like the only one
                self.pre(after)
                self.post(before), self.post(after)
                self.assertEqual(self.gate.reports, [("d3", "success")])

    def test_odd_entries_do_not_stop_the_rest(self):
        self.pre(call("a"))
        good = {"call": "c", "input": "i", "decisions": [["d", "t"]], "at": time.time()}
        for number, entry in enumerate([
                None, 7, "d", [], {**good, "decisions": ["d"]},
                *({**good, field: {}} for field in good),
                *({k: v for k, v in good.items() if k != field} for field in good)]):
            with self.subTest(entry=entry):
                self.forget()
                book = json.loads(self.book_file().read_text())
                book.update({"id-odd": entry, "input-odd": entry})
                self.book_file().write_text(json.dumps(book))
                for event in (call("b"), call(path=str(number))):
                    self.assertEqual(self.pre(event) + self.post(event), "")
                self.assertEqual(self.gate.reports, [("d1", "success"), ("d2", "success")])

    def test_book_that_cannot_be_read_is_not_overwritten(self):
        self.pre(call("a"))
        with patch.object(Path, "read_text", side_effect=PermissionError()):
            self.assertIn("PermissionError", self.pre(call("b", "b.txt")))
        self.post(call("a"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_blocked_replace_is_retried_then_abandoned_without_losing_the_book(self):
        real_replace, blocked = os.replace, [PermissionError(), PermissionError()]

        def flaky(src, dst):
            if blocked:
                raise blocked.pop()
            real_replace(src, dst)

        with patch.object(os, "replace", side_effect=flaky):
            self.pre(call("a"))
        before = self.book_file().read_text()
        started = time.monotonic()
        with patch.object(os, "replace", side_effect=PermissionError()):
            self.assertIn("PermissionError", self.pre(call("b")))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.book_file().read_text(), before)
        self.assertEqual(list(self.root.rglob("*.tmp")), [])

    def test_full_disk_and_unusable_folder_only_leave_decisions_open(self):
        self.pre(call("a"))
        with patch.object(json, "dump", side_effect=OSError(errno.ENOSPC, "full")):
            self.assertIn("OSError", self.pre(call("b")))
            self.assertIn("OSError", self.post(call("a")))
        self.assertEqual((self.gate.issued, self.gate.reports), (["d1", "d2"], []))
        self.post(call("a"))                     # the record from before is intact
        self.assertEqual(self.gate.reports, [("d1", "success")])
        folder = self.book_file().parent
        for path in folder.iterdir():
            path.unlink()
        folder.rmdir(), folder.write_text("not a folder")
        for event in (call("c"), call()):        # the Gate is still asked
            self.pre(event), self.post(event)
        self.assertEqual((len(self.gate.issued), len(self.gate.reports)), (4, 1))

    def test_without_a_known_folder_the_gate_is_still_asked(self):
        self.enterContext(contextlib.chdir(self.home))
        del os.environ["HOME"], os.environ["TEMP"]
        with patch.object(os.path, "expanduser", side_effect=lambda path: path):
            self.pre(call("a")), self.pre(call()), self.post(call("a"))
        self.assertEqual(len(self.gate.requests), 2)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_unreadable_event_is_skipped(self):
        for stdin in ("", "not json", "[]", "7", "{}"):
            self.run_hook("pre", stdin), self.run_hook("post", stdin)
        self.assertEqual(self.gate.reports, [])

    def test_what_the_sdk_prints_stays_off_stdout(self):
        self.gate.verdict = "[warmwinter] ESCALATE"
        self.assertIn("ESCALATE", self.pre(call("a")))   # run_hook checks stdout

    def test_held_lock_is_waited_for_briefly_and_released_when_its_owner_dies(self):
        self.pre(call("a"))
        locks = list(self.root.rglob("*.lock"))
        self.assertEqual(len(locks), 1, "the book has no lock")
        holder = subprocess.Popen(
            [sys.executable, "-I", "-c", (
                "import os, sys, time\n"
                "fd = os.open(sys.argv[1], os.O_RDWR)\n"
                "if os.name == 'nt':\n"
                "    import msvcrt; msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)\n"
                "else:\n"
                "    import fcntl; fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "print('held', flush=True)\n"
                "time.sleep(60)\n"), str(locks[0])],
            stdout=subprocess.PIPE, text=True, env=dict(SYSTEM_ENV))
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            started = time.monotonic()
            self.post(call("a"))
            self.assertLess(time.monotonic() - started, 15)
            self.assertEqual(self.gate.reports, [])
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        self.post(call("a"))
        self.assertEqual(self.gate.reports, [("d1", "success")])

    def test_claude_example_keeps_its_own_state(self):
        codex, claude = self.gate, FakeGate({"label_strength": "weak", "source": "tool_exit"})
        claude.same_id, event = "claude", call("same")
        self.pre(event)
        ours = {p for p in self.root.rglob("*") if p.is_file()}
        self.gate = claude
        self.pre(event, hook=CLAUDE_HOOK)
        theirs = {p for p in self.root.rglob("*") if p.is_file()} - ours
        self.assertTrue(theirs and not {p.parent for p in ours} & {p.parent for p in theirs})
        self.post(event, hook=CLAUDE_HOOK), self.post(event, hook=CLAUDE_HOOK)
        self.gate = codex
        self.post(event), self.post(event)
        self.assertEqual(claude.reports, [("claude", "success")])
        self.assertEqual(codex.reports, [("d1", "success")])

    @unittest.skipIf(os.name == "nt", "Windows has no permission bits")
    def test_state_is_for_its_user_alone(self):
        self.shared.chmod(0o1777)
        self.pre(call("a")), self.pre(call())
        self.assertEqual(list(self.shared.iterdir()), [])
        folder = self.book_file().parent
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for path in folder.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
        with patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            self.assertIn("PermissionError", self.post(call("a")))    # it belongs to another user
        folder.chmod(0o755)
        self.assertIn("PermissionError", self.post(call("a")))        # others could have been in it
        self.assertEqual(self.gate.reports, [])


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
import contextlib, hashlib, json, pathlib, subprocess, tempfile, warmwinter
open(ready, "x").close()
sys.argv = [hook, mode]
runpy.run_path(hook, run_name="__main__")
'''


class ConcurrentProcessTests(unittest.TestCase):
    """Real processes, as Codex runs them, released at the same moment.

    32 writers per phase is twice the 16 cores of a large developer machine and far more
    than a CI runner has, so the operating system must preempt some of them inside a
    read-change-write. All three kinds of call share one session and one book.
    """

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("stubs", "reports", "home", "tmp"):
            (self.temp / name).mkdir()
        (self.temp / "stubs" / "warmwinter.py").write_text(STUB_SDK)
        (self.temp / "launcher.py").write_text(LAUNCHER)

    def wave(self, name, mode, events):
        """Run one process per (number, event), handing out the events in the order given."""
        processes, ready = [], []
        try:
            for number, _ in events:
                ready.append(self.temp / f"ready-{name}-{mode}-{number}")
                env = {**SYSTEM_ENV, "HOME": str(self.temp / "home"),
                       **dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(self.temp / "tmp")),
                       "FIXTURE_CALL": str(number), "FIXTURE_REPORTS": str(self.temp / "reports"),
                       "WARMWINTER_API_KEY": "ww_fixture",
                       "WARMWINTER_BASE_URL": "http://127.0.0.1:9"}
                processes.append(subprocess.Popen(
                    [sys.executable, "-I", "-S", "-B", str(self.temp / "launcher.py"),
                     str(self.temp / "stubs"), str(ready[-1]), str(HOOK), mode],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env=env, text=True))
            # The limits are for a hang only: a slow machine takes its time to start 32 processes.
            deadline = time.monotonic() + 120
            while not all(path.exists() for path in ready):
                self.assertLess(time.monotonic(), deadline, "processes did not start")
                time.sleep(0.01)
            for process, (_, event) in zip(processes, events):
                process.stdin.write(json.dumps(event))
                process.stdin.close()
                process.stdin = None
            results = [process.communicate(timeout=120) for process in processes]
            self.assertEqual({output for output, _ in results}, {""})
            return [(process.returncode, errors) for process, (_, errors) in zip(processes, results)
                    if process.returncode or errors]
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_simultaneous_processes_lose_no_change_and_guess_nothing(self):
        for order in ("started", "reversed"):
            with self.subTest(completion=order):
                same_input = [call(f"call_{n}", session=order) for n in range(12)]
                without_id = [call(path=str(n), session=order) for n in range(12)]
                ambiguous = [call(path="same", session=order) for _ in range(8)]
                events = list(enumerate(same_input + without_id + ambiguous))
                trouble = self.wave(order, "pre", [
                    (n, {**e, "hook_event_name": "PreToolUse"}) for n, e in events])
                trouble += self.wave(order, "post", [
                    (n, {**e, "hook_event_name": "PostToolUse", "tool_response": OK})
                    for n, e in (events if order == "started" else reversed(events))])
                reports = []
                for path in (self.temp / "reports").iterdir():
                    reports.append(json.loads(path.read_text()))
                    path.unlink()
                reports.sort(key=lambda report: int(report[0]))
                # Every attributable call gets exactly its own result; the other eight get none.
                expected = [[str(n), f"decision-{n}", "success"] for n in range(24)]
                own = [sum(r in expected[first:first + 12] for r in reports) for first in (0, 12)]
                self.assertTrue(reports == expected, (
                    f"own result: {own[0]}/12 identical with ID, {own[1]}/12 distinct without; "
                    f"{len(reports) - sum(own)} results credited wrongly or guessed; "
                    f"{len(trouble)} processes failed or complained: {set(trouble)}"))
                self.assertEqual(trouble, [])


if __name__ == "__main__":
    unittest.main()
