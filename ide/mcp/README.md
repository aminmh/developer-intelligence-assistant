# Developer Assistant MCP server

Lets a coding agent (Claude Code, Codex, or any MCP client) ask Developer Assistant to **independently verify** its change before it reports the work as done. Developer Assistant compares the change with its base commit, checks it against the agent's declared intent, and answers `pass`, `attention`, `block` or `incomplete`, with the evidence behind it.

The server is one Python file with no dependencies (Python 3.9+). It runs on your machine over stdio and calls the Developer Assistant IDE API with your IDE token. It stores nothing.

## Before you start

1. **A personal IDE token.** Create one in Developer Assistant under **Settings → IDE tokens**. To start verifications you need operator access to the project.
2. **Working-tree sync** for the folder the agent edits. Start it in the desktop helper, so uncommitted changes reach Developer Assistant. Without it, verify a pushed commit instead (`candidate` = its SHA).

## Claude Code

```bash
claude mcp add developer-assistant \
  --env DIA_URL=https://dia.example.com --env DIA_TOKEN=ide_… \
  -- python3 /path/to/ide/mcp/dia_mcp.py
```

## Codex

In `~/.codex/config.toml`:

```toml
[mcp_servers.developer-assistant]
command = "python3"
args = ["/path/to/ide/mcp/dia_mcp.py"]
env = { DIA_URL = "https://dia.example.com", DIA_TOKEN = "ide_…" }
```

`DIA_PROJECT` is optional. Without it, the project is matched from the folder's `origin` git remote.

## Tools

| Tool | What it does |
|---|---|
| `validate_changes` | Verifies the candidate (default: the synced working tree) against its base commit. Waits up to `wait_seconds` (default 180) for the verdict. Optional `intent`: `summary`, `paths`, `symbols`, `contract` (`none`, `additive`, `breaking`), `prediction_id`. |
| `get_verification` | Reads a verification again, for example when it was still running. |
| `get_impact` | Predicts which symbols, routes and tests a change to given paths or symbols affects. Pass its `prediction_id` in the intent of `validate_changes`. |
| `submit_test_results` | Uploads JUnit XML from your test run (`junit_path` or `junit_xml`), so test results count as evidence. Developer Assistant never runs tests itself. |

## Reading the verdict

- `block`: deterministic evidence says the change is wrong. Examples: a breaking API change the intent ruled out, a new ERROR-level Semgrep finding, a forbidden module dependency, or a failing uploaded test. Fix it.
- `attention`: someone should look. Examples: a risky contract change, or replayed responses that differ.
- `pass`: nothing blocks. The `unverified` list says what could not be checked.
- `incomplete`: not finished, or evidence was missing. It is never a pass.

Model judgments and Sentry history are advisory: they inform, but they never decide the verdict.

## Test

```bash
python3 -m unittest ide/mcp/test_dia_mcp.py
```
