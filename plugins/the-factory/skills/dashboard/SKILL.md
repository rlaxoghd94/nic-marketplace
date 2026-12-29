---
name: dashboard
description: Open the-factory's live dashboard in a browser - an inbox of what waits on you across topics, each topic's tasks and what they are doing now, a review screen with the changed files and diffs of an attempt beside its report, the open items of the last health check, and cost per topic. Read-only; it never records a decision. Use /the-factory:dashboard [stop] [port].
argument-hint: "[stop] [port]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:dashboard [stop] [port]`. If the argument is `help`, show this line with one example and stop.

The dashboard is `${CLAUDE_SKILL_DIR}/server.py`, a Python standard-library server bound to 127.0.0.1. It reads `.the-factory/`, the `rex` CLI and, for a topic's changes, git with read-only commands, and pushes changes to the browser. It writes no factory file and adds no hook; its only action is focusing a rex pane. You change nothing either: this skill only starts or stops it.

## Steps

1. **Find the home** `H`: the nearest ancestor of the current directory that contains `.the-factory/PROJECT.md`; failing that, the path in `$(git rev-parse --path-format=absolute --git-common-dir)/info/the-factory-home`. If neither exists, tell the human to run `/the-factory:init` and stop.
2. **Already running?** `H/.the-factory/work/dashboard.url` holds the URL of a running dashboard. If it exists and `curl -fsS <url>api/state -o /dev/null` succeeds, it is running. With `stop`: go to step 5. Otherwise give the URL, open it (step 4) and stop. If the file exists but the URL does not answer, delete the file and continue.
3. **Start it** on the port given, else 8765 (the server tries the next ten if it is taken):
   - Inside rex (`REX_BLOCK` is set): `rex run --json --focus=false --label factory-dashboard -c "H" -- python3 "${CLAUDE_SKILL_DIR}/server.py" --home "H" --port <port>`. Keep the block ID (`.block_ids[0]`).
   - Otherwise: `nohup python3 "${CLAUDE_SKILL_DIR}/server.py" --home "H" --port <port> > "H/.the-factory/work/dashboard.log" 2>&1 &`.
   - Read its first line, `the-factory dashboard: <url>`: from `rex capture -b <block> --trim`, or from the log file. Wait up to ten seconds for it. Write the URL to `H/.the-factory/work/dashboard.url`, and the rex block ID or the process ID to `H/.the-factory/work/dashboard.pid` as `rex <block>` or `pid <n>`.
4. **Open it**: `rex open <url>` inside rex, otherwise `open <url>` on macOS or `xdg-open <url>`. Tell the human the URL and one line on what they can do there: see what waits on them in the inbox, follow each topic's tasks, read an attempt's changes and report on its review screen, read what the last `/the-factory:check-health` left open under `Health`, jump to an agent's pane. Approve and Give feedback only copy the reply and focus the orchestrator's pane: the decision is still typed by the human in the orchestrator session.
5. **Stop** (only with `stop`): read `H/.the-factory/work/dashboard.pid`. `rex <block>`: `rex block close <block>`. `pid <n>`: `kill <n>`. Delete `dashboard.url` and `dashboard.pid`, and say it is stopped.

Done when the human has a working URL, or was told the dashboard is stopped.
