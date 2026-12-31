# Changes

## 0.4.2

Fixed. Each of the three was reproduced inside Claude Code 2.1.358 with version 0.4.1 and scripted replies, and did not occur there with 0.4.2:

- With one project open in two sessions, a prompt in one session counted as the next turn of the other, so a held change was asked about within the same turn. Turns are now counted for each session.
- A message removed with `/rewind` was still quoted as "You wrote". Claude Code tells hooks nothing about it, so the plugin now follows the session record. If that is not possible, the question says so.
- A line that the user had agreed to remove was matched to the older request when the agent added it again. The removal now wins, and the question gives its date and the message that asked for it.

Found while looking for the same kind of mistake, and fixed. These were checked with the automatic tests only:

- A message sent into the running turn counted as the next turn in Claude Code.
- A request that a later message takes back, before anything was written down, was still matched.
- A hook that waited for the lock had no limit of its own. The program would have ended it after ten seconds and let the edit through. After five seconds the change is now refused.
- An error while saving the state was ignored. The change is now refused.
- A link to `GOAL.md` under another name was not recognized after an internal error.
- An approved edit was recorded as made outside the gate if a prompt came in from another session before it was reported.
- `GOAL.md` created by a command was not reported if a command of another session ended first.
- A line that an approved edit overwrote without the gate having seen it was recorded, but the agent was not told.
- The mark for messages sent during the work was shared by all sessions of Grok Build, so a message could be missed.
- `yes goal N` still counted after it was removed with `/rewind`. If the session record does not show in time whether it was removed, it is not used, and the user is asked again with the reason. After an update, a yes given to version 0.4.1 in Claude Code and not yet used has to be given again.
- An answer such as `no goal N` that could not be stored was lost without a word, and an earlier yes stayed in force. It is now sent back to the user.
- In Grok Build, a message sent during the work that could not be read was ignored. An open yes is then not used.
- An edit of the goal in an unknown form, a call without an event name, and a command that mentions `GOAL.md` beyond the part that is looked at were let through. They are now refused.
- With `claude --agent NAME`, the user's messages were taken for those of a subagent and ignored.
- With a very long goal file and long messages, a call could take more than ten seconds, and the program would have let the edit through. In a test with 490 lines, 500 removed lines, and 50 long messages it now takes about one second. Reading the records of other sessions stops after about two seconds.
- "Do not forget to ..." was read as a refusal.
- A state file with values of a wrong type was not started anew, and every edit of the goal was refused.
- A copy of the state left behind by an interrupted save stayed in the data directory. It is now removed at the next event.
- On Windows events were not locked against each other. This part has not been run on Windows.

Stored text: a proposal to remove a line, and a removed line, now keep the sentence of the user that asked for it, up to 200 characters. It is deleted 30 days after it was written, like the messages.

The state file keeps its form. New fields are added, and version 0.4.1 can read it. After an update, an open held change is held once more, because the older file does not say which session it belongs to.

## 0.4.1

- An agreed line that comes back to the same place is asked about at once, with the date of its removal.
- A change of `GOAL.md` through a tool of another server (MCP) is reported to the agent at once.
- The ledger names answers from a question dialog and lines that came back.

Both changes of the gate were confirmed inside Claude Code 2.1.358 with scripted replies.
