---
name: init
description: Set up or refresh the-factory in a folder - a single repository, or a workspace folder holding several repositories (symlinks are fine). Chooses the working language (English or Korean), detects each repository's format/lint/test/build commands, registers the repositories with the push gate, and resolves the optional skill integrations. Run once per home before /the-factory:spec.
argument-hint: "[path] [refresh]"
disable-model-invocation: true
---

Set up a factory home. Arguments: `$ARGUMENTS` (optional path, optional `refresh`). Templates are in `${CLAUDE_PLUGIN_ROOT}/templates/`.

The **home** `H` is the folder that will hold `.the-factory/`. It is either a git repository root (`mode: single`) or a plain folder whose children are git repositories (`mode: workspace`).

## Steps

1. **Pick the home.** Start from the path argument, or the current directory.
   - Inside a git repository: `H` is its root, `mode: single`.
   - Not a git repository: look at its immediate children, following symlinks, and keep those where `git -C <child> rev-parse --show-toplevel` succeeds. If there are any, `H` is this folder, `mode: workspace`, and those children are its repositories. If there are none, say so and stop.

2. **Existing setup.** If `H/.the-factory/PROJECT.md` exists and `refresh` was not given, show it, mention `/the-factory:init refresh`, and stop. On `refresh`, keep `language`, `tracked-in-git`, Limits and every command a human filled in; redo steps 5 to 7. A repository that appeared since last time is added; one that disappeared is reported, not silently dropped.

3. **Ask the human** with one AskUserQuestion call, each question in both English and Korean:
   - Working language / 작업 언어: `English` or `한국어`. It decides the language of every question, spec, report and commit message draft.
   - `mode: single` only: keep `.the-factory/` local or commit it / 로컬 전용 또는 커밋. Local is recommended. A workspace home is not a repository, so this is not asked.

   From here on, talk to the human in the chosen language. In workspace mode, also state which repositories you found and that they can drop any of them in step 8.

4. **Create the folder.** `mkdir -p H/.the-factory/work`. Copy `templates/<language>/PROJECT.md` there and set `language`, `mode`, `tracked-in-git`. In single mode, add to `.git/info/exclude` (never `.gitignore`): `.the-factory/` when local, or only `.the-factory/work/`, `.the-factory/*/work/` and `.the-factory/*/wt/` when tracked.

5. **Register each repository.** For each one, resolve its physical path (`cd <path> && pwd -P`) and its common git directory (`git rev-parse --path-format=absolute --git-common-dir`), then write the absolute path of `H` into `<common-dir>/info/the-factory-home`. This is how the gate recognises the repository when it is reached by its real path or from a worktree. If that file already names a different home, tell the human and ask before replacing it.

6. **Detect the profiles.** Dispatch one `the-factory:explorer` per repository, in one message, in profile mode. Brief: `Repo`, its physical path as `Work dir`, `Language`, `Work file: H/.the-factory/work/profile-<repo>.md`, and the fields a Repos row and a Conventions line need. Fill the Repos table and Conventions from what they found. Leave `UNKNOWN` where they reported `UNKNOWN`; do not guess from the stack.

7. **Resolve integrations.** For each row of the Integrations table, look in this session's available skills for one whose name after the last `:` equals the `skill` column. Write `resolved: <full name>` or `missing`. Do not install anything. For missing ones, give the install commands and say what happens without them:

   | slot | default skill | install | without it |
   | --- | --- | --- | --- |
   | interview, pr-body | `grilling`, `pr` | `/plugin install mattpocock-skills@claude-plugins-official` | plain numbered questions; plain PR body |
   | simplify | `ponytail-review` | `/plugin marketplace add DietrichGebert/ponytail` then `/plugin install ponytail@ponytail` | the simplifier's built-in ladder |
   | prose | `humanizer` | `/plugin marketplace add blader/humanizer` then `/plugin install humanizer@humanizer` | drafts are used as written |

8. **Confirm with the human.** Show PROJECT.md. Ask them to correct commands, fill in the `UNKNOWN` ones they know, and remove repositories the factory should not touch. Apply their corrections; for a removed repository also delete its `the-factory-home` file.

9. **Finish.** Delete `H/.the-factory/work/profile-*.md`. Tell the human that the gate is active for this home and every registered repository (each `git push` and state-changing `gh` command will ask for confirmation), and that `/the-factory:spec <topic> <request>` starts a topic from `H` or from inside any registered repository.

Done when PROJECT.md has a language and a mode, every repository row has its commands confirmed or `UNKNOWN`, every repository is registered, and every integration row reads `resolved`, `missing` or `off`.
