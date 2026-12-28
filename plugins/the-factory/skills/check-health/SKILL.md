---
name: check-health
description: Check a codebase's health on a regular basis - lint, pick the code that changed, have one agent review it, and report what to fix by severity, remembering earlier findings in HEALTH.md. Use /the-factory:check-health [path], scan [path] for the signals without an agent, or ignore <id> <reason> [path] to drop an item. Needs no init, but remembers nothing without it.
argument-hint: "[scan | ignore <id> <reason>] [path]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage:

- `/the-factory:check-health [path]`: the full check.
- `/the-factory:check-health scan [path]`: signals and ledger only, no agent.
- `/the-factory:check-health ignore <id> <reason> [path]`: move an open item to the ignored list. The path is written with a `/` here, like `./api`.

`path` is a repository or worktree directory; without it the current directory is used. `scan`, `ignore` and `help` as the first word are always modes; a folder with such a name is given as `./scan`. If the argument is `help`, or cannot be read as one of these, show the usage with one example and stop.

Read `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first; it defines the language, the repository and panes. Its target, checks and brief do not apply: `health.py` picks what to read and writes the brief.

`health.py` below is `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/health.py"`. Quote every path. Add `--lang <en|ko>` to each call; it counts only without a home. When a call exits 1, show its message and stop, except where step 5 says otherwise.

## Ignore

The word after `ignore` is the ID. The last word is the path when it names an existing directory and holds a `/` or is `.`; everything else is the reason. When it names an existing directory without either, run nothing yet: ask whether it is the path or part of the reason. When it starts with `./`, `../`, `/` or `~` but names no existing directory, run nothing and ask: it is probably a mistyped path, and the ID would be looked up in the current repository. Without a reason, record nothing and ask for one. Then run this, with the reason in the human's words and quoted for the shell, show its output, and stop:

```sh
health.py ignore "<Work dir>" <id> --reason '<reason>' --lang <en|ko>
```

## Scan only

Run `health.py scan "<Work dir>" --lang <en|ko>` with a Bash timeout of 600000 ms, show its output as printed, and stop. It writes no file. The default timeout is no longer than one linter may take, and a scan can start three.

## Check

1. **Files.** Find the home `H`: the nearest folder from the repository root upwards with `.the-factory/PROJECT.md`, else the path in the marker `<git-common-dir>/info/the-factory-home`. In a linked worktree whose own root has that file, the marker comes first. A marker whose folder has no `.the-factory/PROJECT.md` counts as no marker.
   - With a home, `<repo>` is the repository's name in the Repos table of `PROJECT.md`. Without a row there it is the path of its main worktree relative to `H`, like `work/api`, also when you are in a linked worktree; for a submodule that is its own folder, and when the repository is `H` itself it is the name of its folder. In a file name write `-` for each `/`. The files are `H/.the-factory/work/health-<repo>.scan.json`, `health-<repo>.brief.md` and `health-<repo>.md` (the work file). Create `work/` if it is missing.
   - If the work file already exists, an earlier check was not saved. Show it to the human and ask whether to overwrite it. On no, give the `save` command of step 4 if its scan file is still there, and stop. On yes, delete it, so that it cannot pass for this check's result.
   - Without a home, the files are `scan.json` and `brief.md` in a new folder from `mktemp -d`. There is no work file.

2. **Scan.** Run it with a Bash timeout of 600000 ms, as in Scan only. Leave `--work` out without a home:

   ```sh
   health.py scan "<Work dir>" --out "<scan.json>" --brief "<brief>" --work "<work file>" --lang <en|ko>
   ```

   If it says there is nothing to look at, show its output, clean up as in step 6 and stop. The scan wrote no brief then: one that is there is from an earlier check and stays.

3. **Review.** Dispatch one `the-factory:health-reviewer` with exactly this prompt; without a home leave the second sentence out. The path must be the one given to `save --work`, character for character: the cost is found by it.

   `Read your brief at <brief> and carry it out. Work file: <work file>`

   When the gate refuses the Agent tool, follow Panes in `standalone.md` with these files and this prompt. Skip `usage.py open`. Keep the session ID for `--session` in step 4, and keep the pane open until `save` has succeeded.

   The gate goes by the session's folder, so it may refuse although this repository has no home. Then open no pane. Show the scan's output, say that the review needs `/the-factory:init` for this repository or a session started outside the other home, clean up as in step 6, and stop.

4. **Save**, with a home. Add `--session <uuid>` only for a pane:

   ```sh
   health.py save "<Work dir>" --scan "<scan.json>" --work "<work file>" --lang <en|ko>
   ```

   Show the report as printed. Without a home, show instead the agent's reply as it came, then from the scan's output the lint result, what was not checked and what did not fit. Say that nothing is remembered, and that `/the-factory:init` changes that.

5. **A malformed result.** When the message of `save` starts with the path of the work file, send it to the same agent once, ask it to correct the format of its work file, and run `save` again. Besides the format it may only fill an empty cell from what it saw, turn `resolved` into `unchecked`, or remove a finding that has no scenario. In a pane, an exit 2 of the wait is such a result too: run `save` for the message. `touch` the brief before you send and wait again, so that the wait does not end on the old file. Do not correct the file yourself.

6. **Clean up.** After success, close the pane if there is one and delete the files this check made, nothing else; without a home, delete the temporary folder with them. On any failure (no work file, a second malformed result, a ledger that cannot be read) keep the files and an open pane, and give the paths and the reason. `HEALTH.md` is then unchanged. Once a human has repaired a broken `HEALTH.md`, the same `save` command finishes the check.

Do not fix, ignore or commit anything. The human picks the items and asks for the work separately.

Done when the human has the report, the statement that there is nothing to look at, or the reason for a failure with the paths of the files that were kept.
