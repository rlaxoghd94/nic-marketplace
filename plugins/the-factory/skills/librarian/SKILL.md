---
name: librarian
description: Ask the-factory's librarian what the wiki knows, or have it file a shipped topic or a document into the wiki. Use /the-factory:librarian <question>, /the-factory:librarian ingest <topic | file>, or /the-factory:librarian note <text>. Needs a factory home.
argument-hint: "<question> | ingest <topic | file> | note <text>"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:librarian <question>`, `/the-factory:librarian ingest <topic | file>` or `/the-factory:librarian note <text>`. If the argument is `help` or empty, show this line with one example of each and stop.

`ship` files a topic by itself when it closes it. `ingest` and `note` are for everything that does not go through `ship`: a topic you pushed by hand, a document, or something you want remembered now.

## Steps

1. **Find the home and the wiki.** The factory home `H` is the nearest ancestor of the current directory that contains `.the-factory/PROJECT.md`; failing that, the path stored in `$(git rev-parse --path-format=absolute --git-common-dir)/info/the-factory-home`. If neither exists, tell the human to run `/the-factory:init` and stop. The wiki is the `wiki:` line of PROJECT.md, relative to `H` unless it is absolute; without that line it is `H/.the-factory/wiki`. Use its physical path.

2. **Brief.** First word `ingest` or `note`: ingest mode; anything else is a question, in query mode.

   ```
   Standalone run. No Work file: reply with the full result.
   Language: <language from PROJECT.md>
   Wiki: <absolute path>
   Mode: query | ingest
   Question: <the human's words>                      (query)
   Sources: <absolute paths>                          (ingest)
   Statement: <the human's words, verbatim, and today's date>   (note)
   Scope: decisions only                              (ingest of a topic not yet approved)
   As-of: <repo>=<short sha of its HEAD>, ...         (ingest)
   ```

   - Ingest of a topic: the sources are `H/.the-factory/<topic>/spec.md` and every file in its `attempts/`. Its spec must be `status: confirmed`; before that nothing is settled, so say that and stop. If its `phase` is neither `approved` nor `shipped`, add `Scope: decisions only` and tell the human why: what they decided is worth keeping, but the code was never approved.
   - `note`: no sources. The statement is the human speaking, so it is filed as a `decision`.
   - Ingest of a file: the source is that file. It must exist; do not go looking for one that might have been meant.
   - `As-of` lists every repository in PROJECT.md's Repos table.

3. **Dispatch** `the-factory:librarian` with the brief. If the gate refuses the Agent tool, follow `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md`, Panes.

4. **Relay** the result as it came back. For a query, add nothing from your own knowledge of the code: `Leads` are as old as their `as-of` says, and you say so. For an ingest, list the pages changed, or that there was nothing to file.

Done when the human has the answer with the pages it came from, or the list of pages changed.
