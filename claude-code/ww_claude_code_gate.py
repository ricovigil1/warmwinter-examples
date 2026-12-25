#!/usr/bin/env python3
"""Observe supported Claude Code tool calls through Warm Winter in shadow mode.

PreToolUse records an advisory Gate judgment and emits no permission decision.
PostToolUse reports a tool result or leaves the decision open for a later caller
report; PostToolUseFailure reports a failed call. Claude Code owns the permission
flow.

A result is matched to its decision by session and tool_use_id. Without that
identity it is matched by tool name and input, only while one such call is open.
When the match is uncertain, the decision stays open and nothing is reported.

See settings.snippet.json for the hook configuration. Set WARMWINTER_API_KEY
and optionally WARMWINTER_BASE_URL (defaults to https://api.warmwinter.io).
"""
import sys
import os
import re
import json
import hashlib
import tempfile
import subprocess
import time
import contextlib

if os.name == "nt":
    import msvcrt
else:
    import fcntl

# the published SDK: `pip install warmwinter`
from warmwinter import WarmWinter, WarmWinterError

STATE = os.path.join(tempfile.gettempdir(), "ww_gate_decisions.json")
DOMAIN = "agent_ops"

# Bounded waits: hook bookkeeping must never stall the user's tool call.
LOCK_WAIT_SECONDS = 5.0
REPLACE_WAIT_SECONDS = 1.0
# A denied or cancelled call never reports back. Its identity entry can be dropped
# by age because no other call can claim it.
IDENTITY_TTL_SECONDS = 7 * 24 * 3600

# These types use a later CI, merge check, or health result. Leave the decision
# open because a tool-exit report would consume the outcome slot. The legacy
# constant name does not describe evidence strength. Caller by-ref reports are weak.
STRONG_LABEL_TYPES = {"git_push", "pr_merge", "deploy"}


def _repo_dir_from_cmd(command: str):
    """The dir the push actually runs in. An agent invokes a push as `cd <dir> &&
    git push` (or `git -C <dir> push`), but the hook is a SEPARATE process whose own
    cwd is the Claude Code session dir — frequently NOT the repo being pushed (and
    often not a repo at all). So parse the target dir out of the command instead of
    trusting the hook's cwd. Without this, HEAD resolves to nothing, the decision is
    minted with no commit_sha, and CI cannot match it through /outcome/by-ref."""
    m = (re.search(r'git\s+-C\s+("[^"]+"|\'[^\']+\'|\S+)', command or "")
         or re.search(r'(?:^|;|&&|\|\|)\s*cd\s+("[^"]+"|\'[^\']+\'|\S+)', command or ""))
    if not m:
        return None
    d = m.group(1).strip('"\'')
    if d.startswith("~"):
        d = os.path.expanduser(d)
    # MSYS/Git-Bash path (/c/Users/...) → Windows drive path (C:/Users/...) so a
    # native git.exe accepts it; a no-op on POSIX where paths already start with /.
    return re.sub(r'^/([a-zA-Z])/', lambda x: x.group(1).upper() + ':/', d)


def _head_sha(command: str = ""):
    """The commit being pushed — the join key CI will report back on. Best-effort:
    a git failure leaves the SHA unset.
    Resolves HEAD in the repo the push runs in (see _repo_dir_from_cmd), not the
    hook's own cwd."""
    d = _repo_dir_from_cmd(command)
    args = ["git"] + (["-C", d] if d else []) + ["rev-parse", "HEAD"]
    try:
        return subprocess.check_output(
            args, text=True, stderr=subprocess.DEVNULL).strip() or None
    except Exception:
        return None


# ── classify a tool call into (decision_type, stakes, confidence) ────────────────
# These coarse example priors use observable action features to estimate
# different outcomes, such as a shell exit or a later CI result. Evaluate their
# calibration on comparable, resolved cases in your own workload.

def _shell_confidence(cmd: str) -> float:
    """Example prior that a shell command exits 0, from what the command is.
    The three levels are illustrative."""
    c = cmd.strip().lower()
    flaky = ("npm install", "npm ci", "pnpm", "yarn ", "pip install", "uv pip",
             "apt ", "apt-get", "brew ", "curl ", "wget ", "git fetch", "git pull",
             "git clone", "docker build", "docker run", "make ", "cargo build", "go build")
    read_only = ("ls", "pwd", "echo ", "cat ", "head ", "tail ", "wc ", "stat ",
                 "which ", "whoami", "date", "printenv", "git status", "git log",
                 "git diff", "git branch", "git remote", "git show", "cd ")
    if any(k in c for k in flaky):                       # network / build
        return 0.6
    if any(c.startswith(k) for k in read_only):          # reads
        return 0.9
    return 0.8                                           # everything else


def _edit_confidence(tool_name: str, ti: dict) -> float:
    """Example prior that a file edit applies clean: writes rarely fail, edits can miss."""
    return 0.9 if tool_name == "Write" else 0.8


# Classify on what a segment actually INVOKES, not on substrings. `grep "git push"`,
# `echo "run git push later"`, and `git commit -m "…git push…"` must NOT count as
# pushes — a misclassified push can open a decision that never receives a CI result
# and distort the reported coverage. Split into
# pipeline/operator segments and inspect each segment's leading program.

def _segments(command: str):
    """Pipeline/operator segments of a shell command (`a && b | c` → [a, b, c])."""
    return re.split(r'&&|\|\||[;\n|]', command or "")


def _lead_tokens(segment: str):
    """A segment's leading program + args, skipping any `VAR=val` env prefixes."""
    toks = segment.split()
    while toks and re.match(r'^\w+=', toks[0]):
        toks = toks[1:]
    return toks


def _git_subcommand(segment: str):
    """If the segment INVOKES git, its subcommand (e.g. 'push'), skipping git's
    global options and the args they consume (-C <dir>, -c <cfg>). Else None."""
    toks = _lead_tokens(segment)
    if not toks or toks[0] != "git":
        return None
    i = 1
    while i < len(toks):
        t = toks[i]
        if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"):
            i += 2                                   # option consumes its argument
        elif t.startswith("-"):
            i += 1
        else:
            return t
    return None


def _is_pr_merge(segment: str) -> bool:
    """True only when the segment actually invokes `gh pr merge`."""
    toks = _lead_tokens(segment)
    return len(toks) >= 3 and toks[:3] == ["gh", "pr", "merge"]


def _pr_merge_confidence(segment: str) -> float:
    """Example prior that the merged revision clears its downstream checks.
    The estimate varies with command flags."""
    toks = _lead_tokens(segment)
    if "--admin" in toks:
        return 0.5
    if "--match-head-commit" in toks or "--auto" in toks:
        return 0.8
    return 0.7


def classify(tool_name: str, tool_input: dict):
    if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return "file_edit", "low", _edit_confidence(tool_name, tool_input)
    if tool_name in ("WebFetch", "WebSearch"):
        # WebSearch almost always returns; WebFetch can 404 / time out / redirect / 999.
        return "external_read", "low", (0.9 if tool_name == "WebSearch" else 0.8)
    if tool_name == "Bash":
        raw = tool_input.get("command") or ""
        segs = _segments(raw)
        merge = next((s for s in segs if _is_pr_merge(s)), None)
        if merge is not None:
            return "pr_merge", "high", _pr_merge_confidence(merge)
        if any(_git_subcommand(s) == "push" for s in segs):
            return "git_push", "high", 0.7          # later CI result
        leads = [tuple(_lead_tokens(s)[:2]) for s in segs]
        if any(l in {("vercel", "deploy"), ("render", "deploy"), ("kubectl", "apply")}
               for l in leads):
            return "deploy", "high", 0.65           # later health result
        low = raw.lower()
        if (any(_git_subcommand(s) == "reset" and "--hard" in s for s in segs)
                or "rm -rf" in low or "drop table" in low or "--force" in low):
            return "destructive_cmd", "high", 0.6
        return "shell_cmd", "medium", _shell_confidence(low)
    return "tool_call", "medium", 0.75


def _key(tool_name, tool_input, session_id=None):
    """Hash of what was invoked: the only join for events that carry no identity."""
    body = tool_name + json.dumps(tool_input, sort_keys=True)
    if session_id:
        body = json.dumps(session_id) + body
    return hashlib.sha1(body.encode()).hexdigest()[:16]


def _identity(event):
    """Book key for this one invocation, or None when the event has no tool_use_id."""
    use_id = event.get("tool_use_id")
    if not isinstance(use_id, str) or not use_id:
        return None
    scoped = json.dumps([event.get("session_id"), use_id])
    return "id:" + hashlib.sha256(scoped.encode()).hexdigest()


def _ww():
    return WarmWinter(api_key=os.environ["WARMWINTER_API_KEY"],
                      base_url=os.environ.get("WARMWINTER_BASE_URL", "https://api.warmwinter.io"))


def _no_key() -> bool:
    """Check whether a Gate credential is available."""
    return not os.environ.get("WARMWINTER_API_KEY")


def pre(event):
    if _no_key():
        return
    tool_name, tool_input = event["tool_name"], event.get("tool_input", {})
    identity = _identity(event)
    input_key = _key(tool_name, tool_input, event.get("session_id"))
    if identity is None:
        # Before asking the Gate: a call it never judged still counts as open, so
        # its result cannot be credited to an earlier decision.
        _mark_open(input_key)
    decision_type, stakes, conf = classify(tool_name, tool_input)
    # Attach the commit SHA so a later CI or health report can join the decision.
    # idempotency_key on the SHA makes a re-push of the same commit replay, not double-open.
    cmd_str = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    sha = _head_sha(cmd_str) if decision_type in STRONG_LABEL_TYPES else None
    ctx = {"tool": tool_name, "mode": "shadow"}
    if sha:
        ctx["commit_sha"] = sha
    decision_id = None
    try:
        decision_id = _ww().decide(
            domain=DOMAIN, decision_type=decision_type, stated_confidence=conf,
            stakes=stakes, candidate_action=tool_name, context=ctx,
            idempotency_key=(f"{decision_type}:{sha}" if sha else None),
            on_ungrounded="escalate",   # ask Gate for an escalate verdict when ungrounded
        ).decision_id
    except WarmWinterError:
        pass
    # Keep the decision ID for PostToolUse outcome reporting.
    _record(identity, input_key, decision_id, decision_type)


def post(event, failed=False):
    if _no_key():
        return
    tool_name, tool_input = event["tool_name"], event.get("tool_input", {})
    resp = event.get("tool_response", {})
    if not failed and isinstance(resp, str):
        # Claude Code documents a string here as a failed call's error text. Do not
        # call it a success; leave the decision for PostToolUseFailure.
        return
    claimed = _claim(_identity(event),
                     _key(tool_name, tool_input, event.get("session_id")))
    if not claimed:
        return
    decision_id, judged_type = claimed
    # An abort is not a result of the action: leave that decision open.
    if failed and event.get("is_interrupt"):
        return
    # Leave deferred decisions open for a later caller report by commit SHA.
    # Reporting tool exit here would use the outcome slot.
    decision_type, _, _ = classify(tool_name, tool_input)
    if decision_type in STRONG_LABEL_TYPES or judged_type in STRONG_LABEL_TYPES:
        return
    # Report the immediate tool response as a weak caller outcome.
    errored = failed or (bool(resp.get("error")) if isinstance(resp, dict) else False)
    try:
        _ww().outcome(decision_id, "failure" if errored else "success",
                      observed={"label_strength": "weak", "source": "tool_exit"})
    except WarmWinterError:
        pass


# ── the pending-decision book ────────────────────────────────────────────────────
# Each hook event is its own process and calls overlap, so every read-modify-write
# of the book holds an OS lock (released by the OS if the process dies) and replaces
# the file atomically. It holds hashes, decision IDs, types and times only.
#
#   "id:<sha256>" -> {...}       one invocation, matched by session and tool_use_id
#   "<sha1>"      -> decision ID  a call without identity, while it is the only one
#
# Calls without identity also leave one empty marker file each, so that two open
# calls with the same input are seen as ambiguous even if neither could be judged.

def _record(identity, input_key, decision_id, decision_type):
    with _locked():
        book = _load()
        if identity:
            held = book.get(identity)
            if held and held["input"] != input_key:
                held["mixed"] = True         # one identity for two different calls: use neither
            elif not decision_id or (held and [decision_id, decision_type] in held["decisions"]):
                return
            else:
                # A hook that is installed twice judges one call twice. The result then
                # arrives twice as well, so each decision takes one.
                held = book.setdefault(identity, {"decisions": [], "input": input_key, "at": time.time()})
                held["decisions"].append([decision_id, decision_type])
        elif decision_id and book.get(input_key) == decision_id:
            return                           # the Gate replayed the same decision
        elif (decision_id and input_key not in book and len(_open_markers(input_key)) == 1
              and not _identified_open(book, input_key)):
            book[input_key] = decision_id
        elif book.pop(input_key, None) is None:
            return
        _save(book)


def _claim(identity, input_key):
    """Take the (decision ID, type) this result belongs to, or None if uncertain."""
    claimed = None
    with _locked():
        book = _load()
        if identity:
            held = book.get(identity)
            if held and not held.get("mixed"):
                claimed = tuple(held["decisions"].pop(0))
                if not held["decisions"]:
                    del book[identity]
        else:
            markers = _open_markers(input_key)
            decision_id = book.pop(input_key, None)
            if decision_id and len(markers) == 1 and not _identified_open(book, input_key):
                claimed = decision_id, None
            if markers:
                os.remove(markers[0])
        _save(book)
    return claimed


def _identified_open(book, input_key):
    """Whether a call that does carry identity is also open for this input."""
    return any(isinstance(v, dict) and v.get("input") == input_key for v in book.values())


def _mark_open(input_key):
    with contextlib.suppress(OSError):
        os.makedirs(STATE + ".open", exist_ok=True)
        name = f"{input_key}.{os.urandom(8).hex()}"
        with open(os.path.join(STATE + ".open", name), "x"):
            pass


def _open_markers(input_key):
    try:
        names = os.listdir(STATE + ".open")
    except FileNotFoundError:
        return []
    return [os.path.join(STATE + ".open", n) for n in names
            if n.startswith(input_key + ".")]


@contextlib.contextmanager
def _locked():
    """Exclusive lock on the book. Raises OSError rather than wait without limit."""
    fd = os.open(STATE + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            _retry(lambda: msvcrt.locking(fd, msvcrt.LK_NBLCK, 1), LOCK_WAIT_SECONDS)
            try:
                yield
            finally:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            _retry(lambda: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB), LOCK_WAIT_SECONDS)
            yield                            # closing the descriptor releases it
    finally:
        os.close(fd)


def _retry(operation, seconds):
    """Run an operation that another process can briefly block, for a bounded time."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return operation()
        except (PermissionError, BlockingIOError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


# ── Claude Code hook plumbing ────────────────────────────────────────────────────
def _load():
    # Only a missing or damaged book reads as empty. Any other error propagates, so
    # that a book which cannot be read is never overwritten.
    try:
        with open(STATE) as state_file:
            book = json.load(state_file)
    except (FileNotFoundError, ValueError):
        return {}
    # Drop anything this version did not write, so that one odd entry cannot stop the rest.
    return {k: v for k, v in book.items() if _sound(v)} if isinstance(book, dict) else {}


def _sound(entry):
    if isinstance(entry, str):
        return True
    return (isinstance(entry, dict) and isinstance(entry.get("at"), (int, float))
            and isinstance(entry.get("input"), str)
            and isinstance(entry.get("decisions"), list) and bool(entry["decisions"])
            and all(isinstance(d, list) and len(d) == 2 for d in entry["decisions"]))


def _save(book):
    expired = time.time() - IDENTITY_TTL_SECONDS
    book = {k: v for k, v in book.items()
            if not isinstance(v, dict) or v["at"] >= expired}
    fd, partial = tempfile.mkstemp(prefix=os.path.basename(STATE) + ".",
                                   suffix=".tmp", dir=os.path.dirname(STATE))
    try:
        with os.fdopen(fd, "w") as state_file:
            json.dump(book, state_file)
        # Windows refuses the replace while a scanner or reader holds the target.
        _retry(lambda: os.replace(partial, STATE), REPLACE_WAIT_SECONDS)
    finally:
        with contextlib.suppress(OSError):
            os.remove(partial)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
    # Observation is advisory: whatever goes wrong, print nothing on stdout, make no
    # permission decision and exit 0. The SDK prints Gate verdicts, so those go to stderr.
    try:
        with contextlib.redirect_stdout(sys.stderr):
            event = json.load(sys.stdin)
            if mode == "pre":
                pre(event)
            else:
                post(event, failed=(mode == "failure"
                                    or event.get("hook_event_name") == "PostToolUseFailure"))
    except Exception as error:
        print(f"warmwinter observer skipped: {type(error).__name__}", file=sys.stderr)
