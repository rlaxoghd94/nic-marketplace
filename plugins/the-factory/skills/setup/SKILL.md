---
name: setup
description: Check that this machine has what the-factory needs - python3, git, gh, the required and recommended skill plugins, rex and Obsidian - and print the install command for whatever is missing. Run once per machine, before /the-factory:init. Installs nothing.
disable-model-invocation: true
---

Check the machine and report. Install nothing and change no file; the human runs the commands you print.

Answer in the home's `language` if a factory home is found (the nearest ancestor with `.the-factory/PROJECT.md`, or the path in `<git-common-dir>/info/the-factory-home`); otherwise in the language the human is writing in.

## 1. Programs

Run this once:

```sh
for c in python3 git gh rex; do printf '%s: ' "$c"; command -v "$c" || echo MISSING; done
python3 --version; echo "REX_BLOCK=${REX_BLOCK:-unset}"
ls -d /Applications/Obsidian.app "$HOME/Applications/Obsidian.app" 2>/dev/null || command -v obsidian || echo "obsidian: MISSING"
```

## 2. Skills

Look in this session's available skills for each name below; a plugin prefix before `:` does not matter. A plugin installed during this session shows up only in a new session, so say that instead of reporting it missing twice.

## 3. Report

One table, one row per item, with `ok` or `MISSING`, and the install command only for missing rows.

| item | level | used for | without it | install |
| --- | --- | --- | --- | --- |
| `python3` | required | the gate hook | every guarded tool call asks or fails | system package manager |
| `git` | required | everything | nothing works | system package manager |
| skills `grilling`, `pr` | required | spec interview, PR body | - | `/plugin install mattpocock-skills@claude-plugins-official` |
| `gh` | recommended | `/the-factory:ship <topic> pr` | push works, pull requests do not | https://cli.github.com |
| skill `ponytail-review` | recommended | simplifier | its built-in ladder | `/plugin marketplace add DietrichGebert/ponytail` then `/plugin install ponytail@ponytail` |
| skill `impeccable` | recommended when a repository has screens | the designer's mocks, tasks that build a screen | they follow the repository's own screens and `DESIGN.md` only | install it as its author describes; any other design skill works too (`frontend-design`, `unslop`): write its name in the `design` row of PROJECT.md |
| skill `humanizer` | recommended | report, commit message, PR prose | drafts are used as written | `/plugin marketplace add blader/humanizer` then `/plugin install humanizer@humanizer` |
| `rex`, and this session inside it (`REX_BLOCK` set) | optional | one pane per agent | agents run in-process | install the Rex app and start the session in one of its terminals |
| `node`, and Playwright in a repository that has screens (`playwright` or `@playwright/test` among its dependencies, with a browser installed) | optional | the ui-reviewer's screen checks | screen checks are reported as not verified | https://nodejs.org, then `npm i -D playwright && npx playwright install chromium` in that repository |
| Obsidian app | optional | browsing the wiki | the wiki is plain Markdown; any editor reads it | https://obsidian.md |
| skill `obsidian-markdown` | optional | editing wiki pages by hand with Claude | the librarian does not need it | `/plugin marketplace add kepano/obsidian-skills` then `/plugin install obsidian@obsidian-skills` |

End with one line: `READY` if no required row is missing, otherwise `NOT READY` and the rows to fix. If it is ready and there is no factory home here, mention `/the-factory:init`.
