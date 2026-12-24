---
name: handoff
description: Write a one-page handoff file so a new session, in another folder or on another device, can continue this work from that file alone. Use /the-chat-utils:handoff [topic] [directions].
argument-hint: "[topic] [directions]"
disable-model-invocation: true
allowed-tools: Read(/${CLAUDE_SKILL_DIR}/**)
---

Arguments: `$ARGUMENTS`

Write a handoff document for this conversation's work, show the draft, and save it as a file after the human confirms. Write in the language the human is writing in.

If the argument is `help`, print the usage line `/the-chat-utils:handoff [topic] [directions]` with one example, and stop.

## 1. Read the arguments

- The first word is the topic. The rest is directions in free text: where or how to save, what to emphasise, which language.
- If the arguments read as one instruction sentence and not as a topic followed by directions, treat all of it as directions.
- No topic given: choose one from the conversation.

Turn the topic into a short file-name slug: keep letters (Korean included) and digits, replace spaces with `-`, drop `/` and other path characters.

## 2. Decide the file path

Unless the directions say otherwise:

- Folder: the directory this session was started in, not a folder you later changed into.
- Name: `handoff-YYYYMMDD-<topic>-NNN.md`. Get the date from `date +%Y%m%d`. `NNN` is a three-digit counter that starts at `001`.
- List the folder for `handoff-YYYYMMDD-<topic>-*.md` and use the highest existing number plus one. Never overwrite an existing handoff file.

Directions about the location or the name win over these defaults.

## 3. Draft

Read `${CLAUDE_SKILL_DIR}/template.md` and fill it in. Follow the file as it is now; the human edits it. If you cannot read it, say so and stop; do not invent your own sections.

The reader is a new session that has not seen this conversation and may be on another machine. It must be able to start from this file alone.

- Write absolute paths, repository and branch names, exact commands, and exact error text. Do not write "the file above", "as discussed" or "the earlier approach".
- Explain any name or abbreviation that was coined in this conversation.
- Check the current state before you write it: run `git status` and `git log` for the branch and uncommitted changes, and confirm the files you mention exist. Do not write state from memory.
- Mark where each statement comes from, with the labels the template defines: what the human said directly, and what you inferred. When unsure, mark it as inferred.
- Put anything you did not run or did not check under the template's unverified section. Do not present it as done.
- Keep it to one page. Leave out the history of how you got here unless a decision depends on it.
- Leave out secrets: tokens, passwords, keys. Say where they are kept, not what they are.

## 4. Show the draft and wait

Show the full draft and the path it will be saved to. Ask what to change, and stop. Do not write the file in this turn.

- The human corrects something: apply it, show the draft again, and wait again.
- The human confirms: go to step 5.

## 5. Save

Write the file. Do not commit, push or copy it anywhere unless the directions say so.

Then print:

- the absolute path of the file
- if the folder is a git repository, one line saying the file is untracked
- one line to paste into the new session, for example: `Read <absolute path> and continue from "다음 세션이 처음 할 일".`
