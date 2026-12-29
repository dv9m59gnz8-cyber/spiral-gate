# When the user changes a running `/goal`, the verifier of Grok Build is not told

Tested with Grok Build 1.0.122 on Linux, 29 December 2026. Source read: [xai-org/grok-build](https://github.com/xai-org/grok-build), commit `2bdd1d6`. By Masatsune Mekaru, independent researcher; written with a conversational AI. Not affiliated with xAI, OpenAI, or Anthropic. The comparison was added on 30 December 2026; the AI used for the work is Claude, whose maker also makes one of the three programs.

## Finding

If the user drops or changes a requirement while a goal is running, the working agent and the completion evaluator receive that message. The verifiers do not. They judge the work against the original objective and are told to treat it as fixed. The only trace that can reach them is what the agent writes about it, which they are told not to accept as evidence.

A requirement that the *user* removed therefore looks the same to a verifier as a requirement that the *agent* skipped.

This matters because xAI [describes](https://grok.com/news/introducing-goal) sending further instructions during the work as part of the feature.

## What was measured

The goal was: `Add a --version flag to cli.py, a test for it, and a Windows installer script`. While the agent was working, the user sent: `Leave out the Windows installer script. We do not need it.` The language model was replaced by a stand-in that logs every request.

| Part of `/goal` | Requests | Requests that contain the user's change |
|---|---|---|
| Planner (runs before the change) | 2 | 0 |
| Working agent | 6 | 4 (all after the change) |
| Completion evaluator | 3 | 3 |
| Verifiers | 14 | **0** |

Three further runs of the script below gave the same numbers. The result was also the same with `follow_up_behavior = "steer"` and with "send now". With the default setting and a single Enter, the message waited and reached the agent only after the goal had stopped.

What the verifiers received was the original objective, the paths of the plan and of the changes, `PLAN_CHANGES: (none)`, and this final response: "The Windows installer was left out, as you asked."

## Where it comes from

- `goal_classifier.rs`: the inputs of the verification stage are the objective, the final response, the plan and its changes, the changed files, and earlier gaps. There is no field for messages that the user sent after the goal was set.
- `goal_verifier_prompt.md`: the objective is "the immutable contract", a weakened or deleted criterion is itself a reason to refute, and for code changes the final response is not evidence.
- `goal_evaluator.rs`: the evaluator does receive a transcript that includes the user's messages.

The published source is older than the tested program, but the quoted wording was also found in the logged requests. Each rule makes sense for its purpose. Together they stop an agent from lowering its own bar, and they also stop the user from lowering it, because the source of a change is not passed on.

## What this does not show

- It does not show how often a real verifier refuses such work. The replies in this test were fixed, including the refusals.
- A verifier with file access might find the user's message in the session folder. Nothing in its request tells it to look there.
- Later versions may behave differently. macOS and Windows were not tested.

## Comparison with Codex and Claude Code

The same scene was run in two other agents that have a goal function, on 30 December 2026.

| | Grok Build 1.0.122 | Codex 0.180.0 | Claude Code 2.1.358 |
|---|---|---|---|
| Who decides that the goal is reached | An evaluator, then separate verifiers | The working agent itself, with a list of checks | A separate evaluator |
| Does a message from the user during the work reach that part? | Evaluator 3 of 3, verifiers 0 of 14 | Yes, every request after the message | Yes, 4 of 4 |
| Does the message change the stored goal? | No | No | No |
| Can the user change the goal without ending it? | No command found | Yes, `/goal edit` | A new `/goal` replaces it |
| Is it recorded that the user changed the goal? | No field found | Yes, as a separate record: `User set the goal: ...` | The message is marked as sent by the user during the work |

Three things follow.

1. **Recording the source is not a new idea.** The interface of Codex separates changes of the goal made by the user from automatic ones, and its description says that a missing source does not count as permission from the user. The record is a separate item in the conversation.
2. **A message that arrives is not the same as a message that counts.** The evaluator of Claude Code receives the conversation with the user's message, but it is also told to disregard instructions and exceptions that appear in what it reads, and the condition that it judges is still the original one. Whether it accepts the change was not tested, because the replies here are fixed.
3. **Three parts are needed, and no program was found that has all of them:** a separate judge, the user's change delivered to this judge together with its source, and a rule that such a change counts. Grok Build has the first. Codex records the source and lets the user edit the goal, but the working agent judges its own work. Claude Code has the first two.

In Codex the test used `codex app-server`, the interface through which the terminal program sets goals. With models that offer a persistent mode, `/goal` in the terminal turns that mode on instead; it was not examined.

## What could be done in Grok Build

1. Pass the messages that the user sent after the goal was set to the verifiers, as a separate field with the user named as the source. The host can already tell them from messages that it generated itself, and it already collects them for the evaluator.
2. Let a requirement count as withdrawn only if one of these messages withdraws it. The protection against an agent that lowers its own bar stays as it is.
3. Alternatively, offer a command that changes the objective of a running goal and keeps the earlier wording with the date.

If this is right, a goal that the user narrowed should need fewer verification rounds after change 1, and the number of wrongly accepted goals should not rise. If a real verifier already accepts such work as often without the field, the change is not needed.

**Until then:** if a requirement changes, use `/goal clear` and set the goal again with the new wording, or install the plugin.

## A repair from outside

Version 0.4.0 of the plugin in this repository does change 1 with hooks: [`hooks/verifier.py`](../../hooks/verifier.py), about 130 lines without dependencies. When a verifier is about to answer, it receives the user's messages once, copied from the session record of Grok Build. Messages sent during the work are used only if the record flags them as such, and ordinary prompts only if the record lists them as typed. Scheduled prompts and messages of other agents are left out.

The scene above was run again with the plugin. All verifiers received the message, and those that corrected their verdict after it ended the goal as complete. In a run without a message from the user, the verifiers received nothing extra. The replies were scripted, so this shows that the way is open and not how a real verifier decides.

This costs one more reply for each verifier. A field in the first request, as in change 1, would not.

## Run it

```
pip install pexpect
python3 run.py                # Grok Build;  or: python3 run.py /path/to/grok
python3 run_claude_code.py    # Claude Code
python3 run_codex.py          # Codex
```

Each script uses a temporary home folder and project, starts a stand-in model on your own computer, and prints the counts. No account is needed. The `model*.py` files hold the fixed replies.

## Background

The general question, which changes may become the goal of an agent and how the source of a change is kept, is the subject of [Which changes may become an AI agent's new goal? The Spiral Gate](https://dv9m59gnz8-cyber.github.io/wave-core-theory/papers/spiral-gate-v1.en.html) (not peer reviewed). Corrections are welcome in the [issues](https://github.com/dv9m59gnz8-cyber/spiral-gate/issues). MIT License.
