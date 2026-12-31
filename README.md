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
| The agent alone, proposed again in a later turn of the same session | You are asked once, and the question says that it is the agent's own proposal |
| A change that you already declined | It is refused without asking, unless you bring it up yourself |
| A line that you agreed to remove, added again | Your older request for it no longer counts. If you are asked, the question gives the date of the removal and, if there was one, your message about it |

Every change that you approve is written to `GOAL.history.md` with its time and source, so "when did I agree to this?" has an answer. You can edit `GOAL.md` by hand at any time.

### After the conversation is summarized

When a session gets long, the program replaces the conversation by a summary, and a limit that you set can be missing from it. Spiral Gate then gives the agent the text of `GOAL.md` again, outside the summary. It also names

- each line that has no recorded agreement from you,
- lines that you agreed to and that are no longer in the file, and
- changes that you were asked about and did not approve.

If no line has a recorded agreement, the text is not inserted: the agent is told to read the file and that you have not confirmed it. If you wrote the file by hand, or come from an older version, read the file, and then send `yes goal` as the whole message to confirm it as it stands. The plugin does not list the lines first.

### When Grok Build checks a finished `/goal`

Grok Build has separate verifiers that decide whether a `/goal` is met. In version 1.0.122 they receive the original objective and the agent's report, but not what you said while the agent worked ([test and scripts](notes/goal-change-source)). If you dropped a requirement on the way, they cannot tell this from a requirement that the agent skipped.

Spiral Gate gives each verifier your messages once, before its verdict counts. They are copied from the session record of Grok Build and not from the agent's report, and the note says that only a message of yours can withdraw a requirement. What the agent left out on its own is still missing. This works without a `GOAL.md` and costs one more reply for each verifier, only if you sent a message after the goal was set. In Codex and Claude Code this part does nothing.

### The goal ledger

Say "show me the goal ledger". The agent then runs [`tools/ledger.py`](tools/ledger.py), which makes one page for one or several projects: when each goal changed, whose idea it was, and whether you agreed. Changes without an agreement come first. You can also run it yourself:

```
python3 tools/ledger.py OUTPUT_FOLDER PROJECT [PROJECT ...]
```

![A goal ledger for three made-up projects. Two changed lines have no recorded agreement.](images/ledger.png)

*The projects in this picture are made up.*

It also writes a CSV file and a JSONL file. The program prints a last hash: if you keep it somewhere else, `python3 tools/ledger.py verify ledger.jsonl LAST_HASH` later says whether the exported file was changed. The ledger stays on your computer.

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

- **Hooks:** `UserPromptSubmit`; `SubagentStart` and `SubagentStop`, which act only for the verifiers of Grok Build; `PostCompact` and `SessionStart` (only after a summary); and `PreToolUse` / `PostToolUse` / `PostToolUseFailure` for the edit, write, and shell tools, the question dialog of Claude Code, and the tools of other servers (MCP). Shell commands are looked at only to see whether they would write to `GOAL.md` or `GOAL.history.md`. For MCP tools the program only compares `GOAL.md` before and after the call. The client hands it the input and the result of the call as well, and it neither uses nor stores them.
- **Stores on your computer:** in projects that have `GOAL.md`, your last 50 messages (up to 4,000 characters each, for 30 days), the last 50 proposals, the lines that you confirmed, up to 500 lines that were removed, and the identifiers and record paths of up to 200 sessions. A proposal to remove a line, and a removed line, also keep the sentence of yours that asked for it (up to 200 characters), for 30 days from the day you wrote it, even if the message is no longer among the last 50. All of this is plain text in the plugin's data directory, readable by your user only. They are needed to say whether a change came from you. A message with a password in it would be stored too. What is older than 30 days is deleted at the next event of the plugin in the same project, so in a project that you no longer open it stays until you delete it. Uninstalling the plugin removes the directory unless you keep the data; you can also delete the `.json` files there at any time.
- **Reads in Claude Code:** the session record that Claude Code keeps on your computer (`transcript_path`), when the agent tries to change `GOAL.md`, to see which of your messages you removed with `/rewind`. For a message from another session, that session's record is read. Nothing is copied from it.
- **Reads in Grok Build:** the session record that Grok Build keeps on your computer, for messages that you sent while the agent worked. The path of this record is stored for each running verifier and removed when it has answered, or after a day.
- **Shows:** the questions, and the note to the agent about a held change, quote your sentence. The client keeps them in its own record of the session, and the note goes to the model like the rest of the session. `GOAL.history.md` gets the goal lines and the times of your messages, and not their text.
- **Sends:** nothing by itself. The note for a verifier goes to the same model service as the rest of the session. There is no network access, no telemetry, no dependency, and no credential.
- [`hooks/gate.py`](hooks/gate.py) is the gate, [`hooks/verifier.py`](hooks/verifier.py) speaks to the verifiers, and [`tools/ledger.py`](tools/ledger.py) makes the ledger. All use the Python standard library only.

Twelve scenes in which a tool has to tell your idea from the agent's, with the ones that this plugin fails, are in [notes/ten-scenes](notes/ten-scenes/README.md).

## Limits

- It protects the goal file, not the code. An agent can still do work that does not fit the goal.
- "Words match your message" is a comparison of words, not of meaning. A line matches when at least 80% of its words and all of its numbers are in one of your messages, the closest sentence agrees with it on "not", and that sentence is not a question. "Replace A with B" and "replace B with A" still look the same to it. The question quotes your sentence so that you can judge.
- In Claude Code, an option that you choose in a question dialog of the agent, or an answer that you type there, counts as your words. The option was written by the agent, so the question says "You chose". The text of the agent's own question does not count, so a plain "Yes" matches nothing.
- The part for verifiers was run with scripted replies: your message arrives, and a verifier can correct its verdict. How a real verifier decides was not tested. It depends on the name that Grok Build gives to its verifiers and on the form of its session record. If a later version changes either, it does nothing. An agent that can write to the session record could put words there.
- Prompts whose sender the record does not show clearly, for example after a summary has replaced the conversation, are not passed on to verifiers.
- Nothing is kept from before `GOAL.md` exists. If the agent leaves something out of the first goal, a later line for it is treated as the agent's idea until you mention it again. If you agreed to a line and later agreed to remove it through the gate, and the agent puts it back in the same place, you are asked at once, with the date of the removal. In another place, or in other words, it is held first.
- A withdrawal is recognized when you agree to the removal of the line, or when a later message has at least 80% of the line's words and a word such as "not", "drop", or "cancel". "Forget what I said about the format" names too few words: the older request still counts, and the question quotes it. A withdrawal in the form of a question is not seen either, for example "Scrap that: use a compact binary file format? No." The same comparison can also take a harmless later sentence for a withdrawal; the change is then held. A removed line is remembered for 30 days, and across different words only if at least 75% of them agree.
- Claude Code tells hooks nothing about `/rewind`. The plugin works it out from the session record, whose format is internal to Claude Code and can change with any version. If the record cannot be read, is longer than 100 MB, or was not saved, or if reading the records of other sessions takes more than about two seconds, the question says "not checked whether you removed it with /rewind". The form of the record was checked with version 2.1.358 only. A removed message is not deleted from the plugin's data; it is only not used. A change of the goal that you approved before the rewind stays recorded. A `yes goal 1` is handled more strictly, because it lets the edit through without a further question: if the record does not show within about four seconds that the yes is still part of the conversation, the yes is not used, and you are asked again under a new number, with the reason. A yes counts without the record only in the turn that it starts. If you rewind in one session and send nothing there afterwards, the record does not show it yet, and another session cannot see it. In Grok Build and Codex a removed message is not detected, and nothing is said about it.
- Turns are counted for each session. Your messages count in the whole project, and the question says when one came from another session. If the program names no session, no turn counts as a later one, and an idea of the agent stays held. A session that is open in two windows at the same time is one session.
- A subagent does not get a next turn of its own. What it proposed can be asked about when the main agent proposes it again.
- When nobody can answer, for example in `claude -p`, the client refuses the change. The record then says that you did not approve it, "a no, or nobody there to answer", because the gate cannot tell the two apart.
- Shell commands that write to the file in the usual ways are refused. A program can still change it in other ways. If this happens while a command runs, or while a tool of another server (MCP) runs, the change is recorded as not confirmed and the agent is told to report it, even if you made it by hand in that moment. If it happens later, for example by a program that keeps running in the background, it is only recorded, and the lines are marked as not agreed when the goal is given back after a summary. An ordinary `git checkout` of another branch can cause such a record as well.
- In Grok Build the goal returns with the first edit or shell command after the summary, not at once, because Grok Build reads nothing from a hook at that moment. An agent that only reads files or answers does not get it.
- A command that only changes indentation, or that moves other lines around a nested line, can change the meaning without being noticed. When two lines are exchanged, one of them can keep its agreement under another heading.
- Invisible characters in a line are shown to you unchanged.
- Giving the goal back does not make the agent follow it.
- The ledger knows "you" only as whoever sat at the computer. It does not record names, and it does not list changes that were recorded before version 0.3.0.
- `GOAL.history.md` is a record, not proof, and the ledger is only as good as this file: it is protected in the same way, and a program can change it without being noticed.
- A declined proposal in clearly different words counts as a new one. A similar one is shown as similar.
- In plan mode the goal stays as it is. A client that answers every question with yes by itself defeats the gate.
- Turns that the program or another session starts are not counted as yours in Claude Code if the session record names their origin. This was checked with constructed records only, and it does not cover the message `yes goal`, which confirms the file as it stands. Where the record does not name it, and in the other programs, they may be counted as your messages.
- Hooks fail open: if `python3` is missing or the hook does not finish in ten seconds, edits go through as they would without the plugin. Errors inside the program refuse the edit instead. This includes a state file that cannot be saved and a lock that another process holds for more than five seconds. A damaged state file, also one with values of a wrong type, is started anew: what you said and agreed to before is then unknown, and changes are held.
- If a prompt of yours cannot be stored, for example because the lock cannot be taken, a change that rests on it is held. An answer such as `no goal 1` is sent back to you with the request to send it again; this was not run in the real programs.
- An edit of the goal in a form that the plugin does not know is refused, and so is a very long command that mentions `GOAL.md` near its end.
- It is a seat belt against drift, not protection against an agent that tries to get around it.

## What has been checked

The 150 tests cover the rules above (`python3 -m unittest discover tests`). One of them needs the `gate.py` of version 0.4.1 in `SPIRAL_GATE_OLD` and is skipped otherwise; it was run for this version. One test measures the time with 490 goal lines that all change, 500 removed lines, and 50 messages of 4,000 characters: no call may take longer than three seconds, and on the Linux computer used here the slowest took between 0.5 and 1.3 seconds. The plugin was also installed and run in the real programs on Linux, with a scripted stand-in for the model:

The parts for `/goal` and for messages sent into a running turn were run with version 0.4.0, the change through an MCP tool with version 0.4.1, two sessions at once, `/rewind`, and the return of a removed line with version 0.4.2, and the rest with earlier versions.

The two fixes of the gate in 0.4.1 (an agreed line that comes back is asked about at once, and a change through an MCP tool is reported) were confirmed inside Claude Code 2.1.358 with scripted replies. Of the new behaviour of 0.4.2, only the three cases named above were run in Claude Code. Everything else that is new in 0.4.2 was checked with the automatic tests, which give hook input to `gate.py`, and nothing of it was run in Grok Build or Codex.

| Program | What was run |
|---|---|
| Grok Build 1.0.122 | Approve, hold, ask once, decline, refuse, a change in the user's words; agreement by reply with approvals switched off; the return of the goal after `/compact`; a message sent into the running turn; and `/goal` with a message during the work, with a message after a pause, and without one |
| Codex 0.180.0 | Hold, question by number, refusal without the reply, agreement by reply, shell rule, and the return of the goal after an automatic summary |
| Claude Code 2.1.358 | Hold, shell rule, agreement by reply with approvals switched off, and the return of the goal after `/compact`; an option chosen in the question dialog, followed by the permission prompt and its approval; a change of the file through an MCP tool, which was reported to the agent; a prompt in a second session during the turn of the first; a message removed with `/rewind`; a line added again after you agreed to remove it |

It has **not** been tested on macOS or Windows, in long real projects, or for whether it improves results. Reports of what breaks are welcome in the [issues](https://github.com/dv9m59gnz8-cyber/spiral-gate/issues).

## Background

That limits get lost in summaries has been measured by others: in one study, rule violations rose from 0% to 30% after a summary, and repeating the rules outside the summary brought them back to 0% ([Chen 2026](https://arxiv.org/abs/2606.22528)). That study did not test this plugin.

The rules of the gate come from the paper [*Which changes may become an AI agent's new goal? The Spiral Gate*](https://dv9m59gnz8-cyber.github.io/wave-core-theory/papers/spiral-gate-v1.en.html) (not peer reviewed), which gives related work, the ways in which the rules can fail, and six predictions that could turn out wrong. The paper's own program and its tests are in the [project repository](https://github.com/dv9m59gnz8-cyber/wave-core-theory/tree/main/spiral-gate).

Author: Masatsune Mekaru, independent researcher. The code and the text were written with a conversational AI. MIT License. This is a third-party plugin and is not affiliated with xAI, OpenAI, or Anthropic.
