---
name: health-report
description: Show the result of the last finished health check of a repository again, without checking anything - as HTML, in the terminal, as PDF or as Markdown, filtered by severity, status or area. Use /the-factory:health-report [path] [html|cli|pdf|markdown] [filters].
argument-hint: "[path] [html|cli|pdf|markdown] [--severity <level>] [--status <status>] [--area <text>] [--summary]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:health-report [path] [html|cli|pdf|markdown] [--severity critical|high|medium|low] [--status new|open|resolved|ignored|all] [--area "area"] [--summary]`. If the argument is `help`, show this line with one example and stop.

`path` is a directory; without it the current directory is used. The format is `html` unless another is given. A request in plain words is turned into the format and filters: "only the urgent ones, here" is `cli --severity critical`, "what was fixed since last time, as PDF" is `pdf --status resolved`. A word that fits none of these and is not a directory: show the usage and stop.

Read Language and Repository in `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first. Its target, checks, brief and relaying do not apply, and a directory that is not a repository is passed on to the script, which lists the repositories that have records.

Run this and nothing else of the script, with the absolute path of the directory (`cd <dir> && pwd -P`):

```sh
sh "${CLAUDE_PLUGIN_ROOT}/scripts/hk" --repo "<absolute path>" report <format> <filters>
```

Do not check, ignore or restore anything, and send nothing anywhere.

- `cli`: show the output as printed. With `--summary` it has the counts and what was covered, without the single findings.
- `html`, `pdf`, `markdown`: the output is JSON. Give `path`, the file that was written, and `matched`, the number of findings in it. A filtered result goes to `selection.*` and leaves `report.*` as it is.
- Exit 2: show the message and stop. When there is no finished check, tell the human to run `/the-factory:health-check` (also where the message names another command). `pdf` needs Chrome or Chromium on this machine.
