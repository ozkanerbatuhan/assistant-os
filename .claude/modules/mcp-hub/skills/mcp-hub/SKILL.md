---
name: mcp-hub
description: Set up or manage the MCP hub - one local proxy that starts rarely used MCP servers on demand and stops them when idle. Run when the user says "set up the MCP hub", "too many MCP servers", "MCP uses too much RAM", "move this server to the hub", "undo the hub", when adding a new MCP server (the guard reminds you), or when hub tools (mcp__hub__*) do not connect.
---

# MCP hub

Each Claude Code terminal starts its own copy of every configured MCP server. With several
terminals and a dozen servers that is a lot of idle processes and a long tool list. The hub
(avelino/mcp, MIT) keeps ONE proxy: a server starts on its first call and stops after 1–5 idle
minutes. Tools become `mcp__hub__<server>__<tool>`.

## This module works OUTSIDE the project folder — say so before acting
It changes `~/.claude.json` (global Claude Code config, backed up first), writes
`~/.config/mcp/servers.json`, puts a binary under `~/.mcp-proxy/`, and can add a login autostart
entry. Show the user the plan and get an explicit yes. Every command is a dry run without `--apply`.

## Set up (`PY` = python on Windows, python3 elsewhere)
```
PY .claude/scripts/mcp_hub.py plan                 # your global servers, 30-day usage, recommendation
```
Show the table. Rule: remote (HTTP) → stays direct; ≥ 300 calls in 30 days → stays direct;
the rest → hub. The user picks; do not move a server they use all day.

```
PY .claude/scripts/mcp_hub.py install              # shows release + asset; add --apply to download
PY .claude/scripts/mcp_hub.py move <server> [...]  # shows what will be written; add --apply
PY .claude/scripts/mcp_hub.py start
PY .claude/scripts/mcp_hub.py autostart            # start at login; add --apply
PY .claude/scripts/mcp_hub.py status
```
Then: **restart Claude Code**. In the new session the moved servers' tools appear as
`mcp__hub__<server>__…`. Call one to confirm (first call is slow: the server is starting).

Update anything that names the old tool names (skills, CLAUDE.md, permission allowlists in
settings): `mcp__kicad__x` is now `mcp__hub__kicad__x`.

## Adding a new MCP server later
```
PY .claude/scripts/mcp_placement.py --name <name> -- <command...>     # add --remote for HTTP
```
It measures RAM (Windows) and usage and says HUB or DIRECT. Show the one-line result, get the
OK, then add the server globally and `mcp_hub.py move <name> --apply` if the verdict was HUB.

## When hub tools do not connect
1. `curl http://127.0.0.1:8765/health` — no answer → `PY .claude/scripts/mcp_hub.py start`.
2. Still failing → read the end of `~/.mcp-proxy/serve.log`.
3. A server that runs through `npx` / `uvx` fails with "program not found" on Windows → the
   binary predates the fix (merged upstream 2026-11-09). `mcp_hub.py install --apply` picks the
   newest release on Windows.
4. A server needs an API key → it must be in that server's `env` in `~/.config/mcp/servers.json`.
   Never print that file's contents into the chat.

## Undo
```
PY .claude/scripts/mcp_hub.py restore [<server> ...] --apply    # back to ~/.claude.json
PY .claude/scripts/mcp_hub.py autostart --remove --apply
```
Each `move` / `restore` leaves a timestamped backup next to `~/.claude.json`.
