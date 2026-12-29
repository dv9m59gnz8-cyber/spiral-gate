# Spiral Gate

**Your coding agent's goal changes only when you agree.**

In long sessions an agent can turn its own assumption into a requirement: it edits the plan, reads the plan back later, and treats the edit as something you asked for. Spiral Gate is a small plugin for Grok Build, Codex, and Claude Code that stops this at one place, the goal file.

![Grok Build asks before GOAL.md changes and says that the change is the agent's own proposal](images/ask.png)

*Grok Build 1.0.122 with this plugin. The screen is real; the model's replies were scripted for the test.*

## What it does

You keep what you want in `GOAL.md`, one line for each goal or limit. When the agent tries to change that file:

| Where the change comes from | What happens |
|---|---|
| Your own messages | You are asked at once, and the question quotes your sentence with its time |
| The agent alone | It is held, and the agent is told to go on with the present goal and to tell you what it would change |
| The agent alone, proposed again in a later turn | You are asked once, and the question says that it is the agent's own proposal |
| A change that you already declined | It is refused without asking, unless you bring it up yourself |

Every change that you approve is written to `GOAL.history.md` with its time and source, so "when did I agree to this?" has an answer. You can edit `GOAL.md` by hand at any time.

## Install

| Tool | Command |
|---|---|
| Grok Build | `grok plugin install dv9m59gnz8-cyber/spiral-gate --trust` |
| Codex | `codex plugin marketplace add dv9m59gnz8-cyber/spiral-gate`, then `codex plugin add spiral-gate@spiral-gate`, then review and trust the hooks in `/hooks` |
| Claude Code | `/plugin install spiral-gate --marketplace dv9m59gnz8-cyber/spiral-gate` |

It needs Python 3.8 or later as `python3`. Then say what you want in a session, for example:

> Write my goal down: make the CSV export faster, and do not change the file format.

A file that you wrote yourself works as well. In projects without `GOAL.md` the plugin only waits: the first time the agent creates the file, you are asked.

## How you answer

In Grok Build and Claude Code the question appears in the normal permission prompt.

Codex does not let a hook ask the user, and with approvals switched off no tool can ask. There the edit is refused, and the agent is told to show you the question with a number. You answer in the chat:

```
yes goal 1
```

This must be the whole message. It lets exactly that change through, once, and only while the goal file is as it was when you were asked. `no goal 1` declines, or takes back a yes. Without your reply the goal stays as it is, whatever the agent says.

## What it reads, stores, and sends

- **Hooks:** `UserPromptSubmit`, and `PreToolUse` / `PostToolUse` / `PostToolUseFailure` for the edit, write, and shell tools only. Shell commands are looked at only to see whether they would write to `GOAL.md` or `GOAL.history.md`.
- **Stores on your computer:** in projects that have `GOAL.md`, your last 50 messages (up to 4,000 characters each, for 30 days) and the open proposals, as plain text in the plugin's data directory, readable by your user only. They are needed to say whether a change came from you. A message with a password in it would be stored too. Uninstalling the plugin removes the directory unless you keep the data; you can also delete the `.json` files there at any time.
- **Sends:** nothing. There is no network access, no telemetry, no dependency, and no credential.
- One file does the work: [`hooks/gate.py`](hooks/gate.py), Python standard library only.

## Limits

- It protects the goal file, not the code. An agent can still do work that does not fit the goal.
- "Words match your message" is a comparison of words, not of meaning. A line matches when at least 80% of its words and all of its numbers are in one of your messages, the closest sentence agrees with it on "not", and that sentence is not a question. "Replace A with B" and "replace B with A" still look the same to it. The question quotes your sentence so that you can judge.
- Shell commands that write to the file in the usual ways are refused. A program can still change it in other ways. The change is then recorded as not confirmed and the agent is told to report it. An ordinary `git checkout` of another branch can cause such a record as well.
- `GOAL.history.md` is a record, not proof: it is protected in the same way, and a program can change it without being noticed.
- A declined proposal in clearly different words counts as a new one. A similar one is shown as similar.
- In plan mode the goal stays as it is. A client that answers every question with yes by itself defeats the gate.
- Turns that the program starts itself, such as a finished background task, may be counted as your messages.
- Hooks fail open: if `python3` is missing or the hook does not finish in time, edits go through as they would without the plugin. Errors inside the program refuse the edit instead.
- It is a seat belt against drift, not protection against an agent that tries to get around it.

## What has been checked

The 43 tests cover the rules above (`python3 -m unittest discover tests`). The plugin was also installed and run in the real programs on Linux, with a scripted stand-in for the model:

| Program | What was run |
|---|---|
| Grok Build 1.0.122 | Approve, hold, ask once, decline, refuse, a change in the user's words; and agreement by reply with approvals switched off |
| Codex 0.180.0 | Hold, question by number, refusal without the reply, agreement by reply, shell rule |
| Claude Code 2.1.358 | Hold, shell rule, and agreement by reply with approvals switched off; the permission prompt was not run |

It has **not** been tested on macOS or Windows, in long real projects, or for whether it improves results. Reports of what breaks are welcome in the [issues](https://github.com/dv9m59gnz8-cyber/spiral-gate/issues).

## Background

The rules come from the paper [*Which changes may become an AI agent's new goal? The Spiral Gate*](https://dv9m59gnz8-cyber.github.io/wave-core-theory/papers/spiral-gate-v1.en.html) (not peer reviewed), which gives related work, nine ways in which the rules can fail, and four predictions that could turn out wrong. The paper's own program and its tests are in the [project repository](https://github.com/dv9m59gnz8-cyber/wave-core-theory/tree/main/spiral-gate).

Author: Masatsune Mekaru, independent researcher. The code and the text were written with a conversational AI. MIT License. This is a third-party plugin and is not affiliated with xAI, OpenAI, or Anthropic.
