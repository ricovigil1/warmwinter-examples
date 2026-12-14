#!/usr/bin/env python3
"""Observe supported Claude Code tool calls through Warm Winter in shadow mode.

PreToolUse requests an advisory Gate judgment and emits no permission decision
in shadow mode. PostToolUse reports a tool result or leaves the decision open
for a later caller report. Claude Code owns the permission flow.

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

# the published SDK: `pip install warmwinter`
from warmwinter import WarmWinter, WarmWinterError

STATE = os.path.join(tempfile.gettempdir(), "ww_gate_decisions.json")
DOMAIN = "agent_ops"
MODE = os.environ.get("WW_GATE_MODE", "shadow").lower()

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


def _key(tool_name, tool_input):
    return hashlib.sha1((tool_name + json.dumps(tool_input, sort_keys=True)).encode()).hexdigest()[:16]


def _ww():
    return WarmWinter(api_key=os.environ["WARMWINTER_API_KEY"],
                      base_url=os.environ.get("WARMWINTER_BASE_URL", "https://api.warmwinter.io"))


def _no_key() -> bool:
    """Check whether a Gate credential is available."""
    return not os.environ.get("WARMWINTER_API_KEY")


def pre(event):
    if _no_key():
        return observe() if MODE == "shadow" else emit("ask", "Warm Winter: no API key set.")
    tool_name, tool_input = event["tool_name"], event.get("tool_input", {})
    decision_type, stakes, conf = classify(tool_name, tool_input)
    # Attach the commit SHA so a later CI or health report can join the decision.
    # idempotency_key on the SHA makes a re-push of the same commit replay, not double-open.
    cmd_str = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    sha = _head_sha(cmd_str) if decision_type in STRONG_LABEL_TYPES else None
    ctx = {"tool": tool_name, "mode": MODE}
    if sha:
        ctx["commit_sha"] = sha
    try:
        d = _ww().decide(
            domain=DOMAIN, decision_type=decision_type, stated_confidence=conf,
            stakes=stakes, candidate_action=tool_name, context=ctx,
            idempotency_key=(f"{decision_type}:{sha}" if sha else None),
            on_ungrounded="escalate",   # ask Gate for an escalate verdict when ungrounded
        )
    except WarmWinterError:
        # In shadow, an unavailable Gate leaves Claude Code permissions untouched.
        return observe() if MODE == "shadow" else emit("ask", "Warm Winter unreachable — deferring to you.")

    # Keep the decision ID for PostToolUse outcome reporting.
    book = _load()
    book[_key(tool_name, tool_input)] = d.decision_id
    _save(book)

    # shadow: record only — emit NO permission decision, so Claude Code's normal
    # allow/ask flow is untouched.
    if MODE == "shadow":
        return observe()

    # Legacy permission mapping outside the public advisory integration.
    verdict_to_decision = {"act": "allow", "escalate": "ask", "abstain": "ask"}
    reason = f"gate: {d.verdict} · cell {d.cell_state}"
    if d.calibrated_confidence is not None:
        reason += f" · calib {d.calibrated_confidence:.2f}"
    if d.reasons:
        reason += f" · {d.reasons[0]}"
    return emit(verdict_to_decision.get(d.verdict, "ask"), reason)


def post(event):
    if _no_key():
        return
    tool_name, tool_input = event["tool_name"], event.get("tool_input", {})
    book = _load()
    decision_id = book.pop(_key(tool_name, tool_input), None)
    _save(book)
    if not decision_id:
        return
    # Leave deferred decisions open for a later caller report by commit SHA.
    # Reporting tool exit here would use the outcome slot.
    decision_type, _, _ = classify(tool_name, tool_input)
    if decision_type in STRONG_LABEL_TYPES:
        return
    # Report the immediate tool response as a weak caller outcome.
    resp = event.get("tool_response", {})
    errored = bool(resp.get("error")) if isinstance(resp, dict) else False
    try:
        _ww().outcome(decision_id, "failure" if errored else "success",
                      observed={"label_strength": "weak", "source": "tool_exit"})
    except WarmWinterError:
        pass


# ── Claude Code hook plumbing ────────────────────────────────────────────────────
def emit(permission_decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": permission_decision,
        "permissionDecisionReason": reason,
    }}))


def observe():
    """Shadow mode: emit no permission decision. Claude Code proceeds through its
    normal allow/ask flow exactly as if this hook weren't here — we only recorded."""
    return  # printing nothing leaves the permission flow untouched


def _load():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def _save(book):
    json.dump(book, open(STATE, "w"))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
    event = json.load(sys.stdin)
    (pre if mode == "pre" else post)(event)
