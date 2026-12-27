#!/usr/bin/env python3
"""Observe Codex tool calls through Warm Winter without changing permissions.

A result is matched to its decision by session and tool_use_id. Without an ID it is
matched by tool and input, and only when no other call could own it. When the match is
uncertain, the decision stays open and nothing is reported.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from warmwinter import WarmWinter, WarmWinterError

DOMAIN = "agent_ops"
# In a folder for this user alone: in a shared one, others could read, hold or replace the
# state. If the place is unknown, the path stays relative and _folder refuses it.
STATE = Path(
    os.environ.get("TEMP", "") if os.name == "nt" else os.path.expanduser("~/.local/state"),
    "ww_codex_gate", "decisions.json",
)
# Bounded waits, below the 15 seconds that hooks.snippet.json gives a hook. With a virus
# scanner one update of the book can take 0.1 seconds, and many calls can stand in line.
LOCK_WAIT_SECONDS = 10.0
REPLACE_WAIT_SECONDS = 1.0
# A denied or interrupted call never reports back. With an ID it is in nobody's way. Without
# one it keeps identical calls from being credited, so its marker is dropped sooner.
KEEP_ENTRY_SECONDS = 7 * 24 * 3600
KEEP_MARKER_SECONDS = 24 * 3600
# Only these can outlive their turn. Codex sends their result without the exit status.
SHELL_TOOLS = ("Bash", "exec_command")
# Legacy name for types left open for a later caller report.
STRONG_LABEL_TYPES = {"git_push", "deploy"}


def _command(tool_input: dict) -> str:
    return str(tool_input.get("cmd") or tool_input.get("command") or "")


def _segments(command: str) -> list[str]:
    return re.split(r"&&|\|\||[;\n|]", command or "")


def _git_subcommand(segment: str) -> str | None:
    tokens = segment.split()
    while tokens and re.match(r"^\w+=", tokens[0]):
        tokens = tokens[1:]
    if not tokens or tokens[0] != "git":
        return None
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"):
            index += 2
        elif token.startswith("-"):
            index += 1
        else:
            return token
    return None


def _head_sha(cwd: str | None) -> str | None:
    try:
        return subprocess.check_output(
            ["git", *( ["-C", cwd] if cwd else [] ), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def classify(tool_name: str, tool_input: dict) -> tuple[str, str, float]:
    if tool_name in ("apply_patch", "Edit", "Write"):
        return "file_edit", "low", 0.8
    if tool_name in SHELL_TOOLS:
        command = _command(tool_input)
        segments = _segments(command)
        if any(_git_subcommand(segment) == "push" for segment in segments):
            return "git_push", "high", 0.7
        lowered = command.lower()
        if any(token in lowered for token in ("vercel deploy", "render deploy", "kubectl apply")):
            return "deploy", "high", 0.65
        if any(token in lowered for token in ("rm -rf", "drop table", "git reset --hard", "--force")):
            return "destructive_cmd", "high", 0.6
        return "shell_cmd", "medium", 0.75
    if tool_name.startswith("mcp__"):
        return "mcp_tool", "medium", 0.75
    return "tool_call", "medium", 0.75


# The book of open decisions. Each hook event is its own process and calls overlap, so every
# read-change-write holds an OS lock (released by the OS if the process dies) and replaces the
# file atomically. It holds digests, decision IDs, types and times only.
#
#   "id-<sha256>"     one call, by session and tool_use_id
#   "input-<sha256>"  a call without an ID, by session, tool and input, while it is the only one
#
# A call without an ID also leaves an empty marker file, which stays for a day. A second marker
# for the same input shows that a result could belong to either call. That holds even if a call
# was never judged, its result was already seen or the book was damaged. An entry names its call
# by the turn, or by the marker if there is no ID.


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _keys(event: dict) -> tuple[str | None, str, str]:
    """Digests of the call (None without a tool_use_id), of what it invokes and of its turn."""
    session, use_id = event.get("session_id"), event.get("tool_use_id")
    # Without the turn: a shell command that outlives its turn reports under a later turn_id.
    identity = "id-" + _digest(session, use_id) if use_id and isinstance(use_id, str) else None
    input_key = "input-" + _digest(session, event.get("tool_name"), event.get("tool_input"))
    return identity, input_key, _digest(event.get("turn_id"))


def _record(event: dict, marker: str | None, decision: list | None) -> None:
    """Keep the decision for the result of this call. A call without a decision counts too."""
    identity, input_key, turn = _keys(event)
    with _locked():
        book = _load()
        if identity:
            held = book.setdefault(identity, {"call": turn, "input": input_key, "decisions": []})
            if (held["call"], held["input"]) != (turn, input_key):
                held.update(call=None, decisions=[])     # one ID for two calls: credit neither
            elif decision and decision not in held["decisions"]:
                # A hook that is installed twice judges one call twice. The result then
                # arrives twice as well, so each decision takes one.
                held["decisions"].append(decision)
            held["at"] = time.time()
        elif decision and _markers(input_key) == [marker]:
            book[input_key] = {"call": marker, "input": input_key, "decisions": [decision],
                               "at": time.time()}
        elif not book.pop(input_key, None):
            return
        _save(book)


def _claim(event: dict) -> list | None:
    """Take the [decision ID, type] that this result belongs to, or None if uncertain."""
    identity, input_key, turn = _keys(event)
    with _locked():
        book = _load()
        if identity:
            held = book.get(identity)
            # A result can name a rewritten input, and that of a shell command a later turn.
            # Otherwise the ID came back for another call and this is a result of the earlier one.
            later = event.get("tool_name") in SHELL_TOOLS and held and held["input"] == input_key
            if not held or (held["call"] != turn and not later):
                return None
            claimed = held["decisions"].pop(0) if held["decisions"] else None
            if held["call"] and not held["decisions"]:
                del book[identity]
        else:
            marks, held = _markers(input_key), book.pop(input_key, None)
            if not marks:
                _mark(input_key)     # its call was missed, so a later one is not the only one
            if not held:
                return None
            alone = marks == [held["call"]] and all(e["input"] != input_key for e in book.values())
            claimed = held["decisions"].pop(0) if alone and held["decisions"] else None
        _save(book)
    return claimed


def _mark(input_key: str) -> str:
    """Leave the marker of a call that has no ID, and return its name."""
    name = f"{input_key}.{int(time.time())}.{os.urandom(8).hex()}.call"
    os.close(os.open(_folder() / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    return name


def _markers(input_key: str) -> list[str]:
    """The calls without an ID that had this input within a day."""
    found = []
    for name in os.listdir(STATE.parent):
        marker = re.fullmatch(r"(input-\w+)\.(\d+)\.\w+\.call", name)
        if marker and abs(time.time() - int(marker[2])) > KEEP_MARKER_SECONDS:
            with contextlib.suppress(OSError):
                os.remove(STATE.parent / name)
        elif marker and marker[1] == input_key:
            found.append(name)
    return found


def _folder() -> Path:
    """The state folder, made if missing. Raises OSError unless it is this user's alone."""
    folder = STATE.parent
    if not folder.is_absolute():
        raise FileNotFoundError("no folder for the state of this user")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        found = folder.lstat()
        if found.st_uid != os.geteuid() or found.st_mode & 0o077:
            raise PermissionError("the state folder is not private to this user")
    return folder


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """Exclusive lock on the book. Raises OSError rather than wait without limit."""
    fd = os.open(_folder() / f"{STATE.name}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            _retry(lambda: msvcrt.locking(fd, msvcrt.LK_NBLCK, 1), LOCK_WAIT_SECONDS)
            try:
                yield
            finally:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            _retry(lambda: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB), LOCK_WAIT_SECONDS)
            yield                                        # closing the descriptor releases it
    finally:
        os.close(fd)


def _retry(operation: Callable[[], object], seconds: float) -> None:
    """Run an operation that another process can briefly block, for a bounded time."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            operation()
            return
        except (PermissionError, BlockingIOError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def _load() -> dict:
    # Only a missing or damaged book reads as empty. Any other error propagates, so that a
    # book which cannot be read is never overwritten.
    try:
        book = json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        book = {}
    # Leave out what is too old or not from this version. One odd entry must not stop the rest.
    now, entries = time.time(), book.items() if isinstance(book, dict) else ()
    return {key: held for key, held in entries
            if _sound(held) and abs(now - held["at"]) < KEEP_ENTRY_SECONDS}


def _sound(held: object) -> bool:
    return (isinstance(held, dict) and isinstance(held.get("at"), (int, float))
            and isinstance(held.get("call", 0), (str, type(None)))
            and isinstance(held.get("input"), str) and isinstance(held.get("decisions"), list)
            and all(isinstance(d, list) and len(d) == 2 for d in held["decisions"]))


def _save(book: dict) -> None:
    fd, partial = tempfile.mkstemp(prefix=f"{STATE.name}.", suffix=".tmp", dir=STATE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as state_file:
            json.dump(book, state_file)
        # Windows refuses the replace while a scanner or reader holds the target.
        _retry(lambda: os.replace(partial, STATE), REPLACE_WAIT_SECONDS)
    finally:
        with contextlib.suppress(OSError):
            os.remove(partial)


def _client() -> WarmWinter:
    return WarmWinter(
        api_key=os.environ["WARMWINTER_API_KEY"],
        base_url=os.environ.get("WARMWINTER_BASE_URL", "https://api.warmwinter.io"),
        log_verdicts=False,
    )


def pre(event: dict) -> None:
    """Record an advisory decision and emit no Codex permission output."""
    # A review_only event is about a call that does not run and has no result.
    if not os.environ.get("WARMWINTER_API_KEY") or event.get("review_only"):
        return
    tool_name = str(event.get("tool_name") or "tool_call")
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    identity, input_key, _ = _keys(event)
    marker = None
    if not identity:
        # Before asking the Gate: a call that it never judged still counts, so that its
        # result cannot be credited to another decision.
        with contextlib.suppress(OSError):
            marker = _mark(input_key)
    decision_type, stakes, confidence = classify(tool_name, tool_input)
    sha = _head_sha(event.get("cwd")) if decision_type == "git_push" else None
    context = {"tool": tool_name, "surface": "codex", "mode": "shadow"}
    if sha:
        context["commit_sha"] = sha
    decision_id = None
    try:
        decision_id = _client().decide(
            domain=DOMAIN,
            decision_type=decision_type,
            stated_confidence=confidence,
            stakes=stakes,
            candidate_action=tool_name,
            context=context,
            idempotency_key=f"codex:gitpush:{sha}" if sha else None,
            on_ungrounded="escalate",
        ).decision_id
    except (WarmWinterError, OSError):
        pass
    _record(event, marker, [decision_id, decision_type] if decision_id else None)


def _outcome(tool_name: str, response: object) -> str | None:
    """What a result says about its call, or None when it does not say how the call ended."""
    if isinstance(response, dict):
        failed = any(response.get(key) for key in ("error", "isError", "exit_code"))
        return "failure" if failed else "success"
    # Codex sends the output of a shell command as plain text and leaves out its exit status,
    # also when the command failed. The text of other tools is sent only on success.
    if response is None or tool_name in SHELL_TOOLS:
        return None
    return "success"


def post(event: dict) -> None:
    """Close the loop with a weak tool-execution label."""
    if not os.environ.get("WARMWINTER_API_KEY"):
        return
    claimed = _claim(event)
    if not claimed:
        return
    decision_id, judged_type = claimed
    tool_name = str(event.get("tool_name") or "tool_call")
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    decision_type, _, _ = classify(tool_name, tool_input)
    if decision_type in STRONG_LABEL_TYPES or judged_type in STRONG_LABEL_TYPES:
        return
    outcome = _outcome(tool_name, event.get("tool_response"))
    if not outcome:
        return
    try:
        _client().outcome(
            decision_id,
            outcome,
            observed={"label_strength": "weak", "source": "codex_tool_exit"},
        )
    except (WarmWinterError, OSError):
        pass


def main() -> None:
    phase = sys.argv[1] if len(sys.argv) > 1 else "pre"
    # Observation is advisory: whatever goes wrong, print nothing on stdout and exit 0.
    try:
        with contextlib.redirect_stdout(sys.stderr):
            event = json.load(sys.stdin)
            (pre if phase == "pre" else post)(event)
    except Exception as error:
        print(f"warmwinter observer skipped: {type(error).__name__}", file=sys.stderr)


if __name__ == "__main__":
    main()
