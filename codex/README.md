# Observe Codex with Warm Winter

This example uses Codex lifecycle hooks to record advisory Gate decisions and
caller-reported tool outcomes. It runs in **shadow mode** and emits no permission
instruction. Codex retains its sandbox, approvals and hook trust. If the Gate
request fails, the hook leaves the normal permission flow in place.

The hook sends decision coordinates and limited metadata, such as the tool name
and a commit SHA when available. Prompts, file contents, command output and
tool responses stay local.

## Setup

1. Install the SDK and mint a Gate key from the signed-in
   [Warm Winter dashboard](https://www.warmwinter.io/dashboard).

   ```bash
   pip install warmwinter
   export WARMWINTER_API_KEY=ww_your_key
   ```

2. Copy `ww_codex_gate.py` to a stable location.
3. Merge [hooks.snippet.json](hooks.snippet.json) into `~/.codex/hooks.json` for
   trusted projects or `.codex/hooks.json` in the trusted repository you want to observe.
4. Replace the script-path placeholders for your platform.
5. Restart Codex, open `/hooks`, and review and trust the exact command.

Codex requires trust again if the hook definition changes. Project-local hooks
run only for trusted projects.

## Coverage and outcomes

| Codex tool | Warm Winter decision type | Stakes | Report |
|---|---|---:|---|
| `apply_patch`, `Edit`, `Write` | `file_edit` | low | weak tool result |
| ordinary `Bash` / `exec_command` | `shell_cmd` | medium | weak tool result |
| `git push` | `git_push` | high | open for a later CI report |
| deploy commands | `deploy` | high | open; this hook omits the SHA needed for a by-reference match |
| destructive commands | `destructive_cmd` | high | weak tool result |
| MCP tools | `mcp_tool` | medium | weak tool result |

Caller CI or health reports by commit SHA remain weak self-reports. Independent
CI evidence requires an authenticated protected observer and server-side
qualification. Hook coverage is limited to local events delivered by Codex that
match the configuration. Hosted tools such as web search are outside that path.
