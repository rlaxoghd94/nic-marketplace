---
name: init
description: Set up or refresh the-factory in a folder - a single repository, or a workspace folder holding several repositories (symlinks are fine). Chooses the working language (English or Korean), detects each repository's format/lint/test/build commands, registers the repositories with the push gate, and resolves the skill integrations. Run once per home before /the-factory:spec, after /the-factory:setup has passed on this machine.
argument-hint: "[single|workspace] [path] [refresh]"
disable-model-invocation: true
---

Set up a factory home. Arguments: `$ARGUMENTS` (optional mode `single` or `workspace`, optional path, optional `refresh`).

Usage: `/the-factory:init [single|workspace] [path] [refresh]`. If the argument is `help`, or contains a word that is neither one of these keywords nor an existing folder, show this line with one example and stop. Do not guess what was meant. Templates are in `${CLAUDE_PLUGIN_ROOT}/templates/`.

The **home** `H` is the folder that will hold `.the-factory/`. It is either a git repository root (`mode: single`) or a plain folder whose children are git repositories (`mode: workspace`).

## Steps

1. **Pick the home.** Start from the path argument, or the current directory. If a mode argument was given, use that mode; otherwise the mode follows from the folder: inside a git repository it is `single`, anywhere else it is `workspace`.
   - `single`: the folder must be inside a git repository. `H` is that repository's root. If it is not in a repository, say so, mention `/the-factory:init workspace`, and stop.
   - `workspace`: `H` is the folder itself, even when the folder is a git repository of its own. Look at its immediate children, following symlinks, and keep those where `git -C <child> rev-parse --show-toplevel` succeeds and resolves to the child itself, not to `H`. Those are its repositories. If there are none, say so and stop.

2. **Existing setup.** If `H/.the-factory/PROJECT.md` exists and `refresh` was not given, show it, mention `/the-factory:init refresh`, and stop. On `refresh`, keep `language`, `tracked-in-git`, Limits and every command a human filled in; redo steps 5 to 7. A slot or a table the template has and this PROJECT.md lacks (the `design` row, the UI table) is added with the template's default. A repository that appeared since last time is added; one that disappeared is reported, not silently dropped.

3. **Ask the human** with one AskUserQuestion call, each question in both English and Korean:
   - Working language / 작업 언어: `English` or `한국어`. It decides the language of every question, spec, report and commit message draft.
   - Only when `H` is itself a git repository: keep `.the-factory/` local or commit it / 로컬 전용 또는 커밋. Local is recommended.

   From here on, talk to the human in the chosen language. In workspace mode, also state which repositories you found and that they can drop any of them in step 8.

4. **Create the folder.** `mkdir -p H/.the-factory/work`. Copy `templates/<language>/PROJECT.md` there and set `language`, `mode`, `tracked-in-git`. When `H` is itself a git repository, add to its `.git/info/exclude` (never `.gitignore`): `.the-factory/` when local, or only `.the-factory/work/`, `.the-factory/*/work/` and `.the-factory/*/wt/` when tracked.

5. **Register each repository.** For each one, resolve its physical path (`cd <path> && pwd -P`) and its common git directory (`git rev-parse --path-format=absolute --git-common-dir`), then write the absolute path of `H` into `<common-dir>/info/the-factory-home`. This is how the gate recognises the repository when it is reached by its real path or from a worktree. If that file already names a different home, tell the human and ask before replacing it.

6. **Detect the profiles.** Dispatch one `the-factory:explorer` per repository, in one message, in profile mode. Brief: `Repo`, its physical path as `Work dir`, `Language`, `Work file: H/.the-factory/work/profile-<repo>.md`, and the fields a Repos row and a Conventions line need. If the gate refuses the Agent tool because the session runs inside rex, start them as panes (`${CLAUDE_PLUGIN_ROOT}/skills/run/reference/panes.md`), with each brief file next to its work file; there is no `STATE.md` here, so close each pane as soon as its work file is read. Fill the Repos table, Conventions and, for a repository with screens, a row of the UI table from what they found (`widths` defaults to `390,1440`; `pages` to `/` and the routes found, at most six). A repository with no screens gets no UI row. Leave `UNKNOWN` where they reported `UNKNOWN`; do not guess from the stack.

7. **Resolve integrations.** For each row of the Integrations table, look in this session's available skills for one whose name after the last `:` equals the `skill` column. Write `resolved: <full name>` or `missing`. Do not install anything. If any is missing, name them and point to `/the-factory:setup`, which lists the install command for each and says which are required.

8. **Confirm with the human.** Show PROJECT.md. Ask them to correct commands, fill in the `UNKNOWN` ones they know, and remove repositories the factory should not touch. Apply their corrections; for a removed repository also delete its `the-factory-home` file.

9. **Finish.** Delete `H/.the-factory/work/profile-*.md`. Tell the human that the gate is active for this home and every registered repository (each `git push` and state-changing `gh` command will ask for confirmation), and that `/the-factory:spec <topic> <request>` starts a topic from `H` or from inside any registered repository.

Done when PROJECT.md has a language and a mode, every repository row has its commands confirmed or `UNKNOWN`, every repository with screens has a UI row the human has seen, every repository is registered, and every integration row reads `resolved`, `missing` or `off`.
