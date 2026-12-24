---
name: improve
description: Turn a rough request into a complete prompt (goal, scope, constraints, done-when, do-not-touch), show it for confirmation, then do the work. Use /the-chat-utils:improve <rough request>.
argument-hint: "<rough request>"
disable-model-invocation: true
allowed-tools: Read(/${CLAUDE_SKILL_DIR}/**)
---

Rough request: `$ARGUMENTS`

Rewrite the rough request above into a prompt you could act on without guessing, get the human's confirmation, then do the work. Answer in the language the human is writing in.

If the request is empty or is `help`, print the usage line `/the-chat-utils:improve <rough request>` with one example, and stop.

## 1. Fill the template yourself

Read `${CLAUDE_SKILL_DIR}/template.md`. It defines the sections of the improved prompt and what belongs in each. Follow the file as it is now; the human edits it. If you cannot read it, say so and stop; do not invent your own sections.

Fill every section from what you can already know:

- this conversation: what the human said, decided or rejected earlier
- the codebase: read the files the request touches, the project's CLAUDE.md, its test and build commands

Look before you ask. Do not ask what the conversation or the code already answers.

Mark each item you filled in that the human did not say with `(추정)`, or the equivalent word in the human's language, so they can see what is your reading.

## 2. Ask only about real gaps

A gap is a section you cannot fill where a wrong guess would change what gets built. A detail with an obvious default is not a gap: choose the default and mark it as an assumption.

- No gaps: ask nothing. Go to step 3.
- Gaps: ask at most 3 questions, the ones that change the work most. Fill the rest with marked assumptions.

For each question, first explain in one or two sentences what the thing is and why it has to be decided, meaning what changes in the work depending on the answer. Then give the choices and say which you would pick. Never show choices without that explanation.

## 3. Show the improved prompt and wait

Show the improved prompt in a code block, in the template's section order. Below it, list the assumptions you made in one line each.

Then ask whether to start, and stop. Do not edit files, run commands that change anything, or start the work in this turn.

- The human confirms: do the work the improved prompt describes.
- The human corrects something: update the prompt, show it again, and wait again.
- The human only wanted the prompt: leave it there.
