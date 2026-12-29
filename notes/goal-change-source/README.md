# When the user changes a running `/goal`, the verifier of Grok Build is not told

Tested with Grok Build 1.0.122 on Linux, 29 December 2026. Source read: [xai-org/grok-build](https://github.com/xai-org/grok-build), commit `2bdd1d6`. By Masatsune Mekaru, independent researcher; written with a conversational AI. Not affiliated with xAI.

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

## What could be done

1. Pass the messages that the user sent after the goal was set to the verifiers, as a separate field with the user named as the source. The host can already tell them from messages that it generated itself, and it already collects them for the evaluator.
2. Let a requirement count as withdrawn only if one of these messages withdraws it. The protection against an agent that lowers its own bar stays as it is.
3. Alternatively, offer a command that changes the objective of a running goal and keeps the earlier wording with the date.

If this is right, a goal that the user narrowed should need fewer verification rounds after change 1, and the number of wrongly accepted goals should not rise. If a real verifier already accepts such work as often without the field, the change is not needed.

**Until then:** if a requirement changes, use `/goal clear` and set the goal again with the new wording.

## Run it

```
pip install pexpect
python3 run.py            # or: python3 run.py /path/to/grok
```

The script uses a temporary home folder and project, starts the stand-in model on your own computer, and prints the table above. It needs no account. `model.py` holds the fixed replies.

## Background

The general question, which changes may become the goal of an agent and how the source of a change is kept, is the subject of [Which changes may become an AI agent's new goal? The Spiral Gate](https://dv9m59gnz8-cyber.github.io/wave-core-theory/papers/spiral-gate-v1.en.html) (not peer reviewed). Corrections are welcome in the [issues](https://github.com/dv9m59gnz8-cyber/spiral-gate/issues). MIT License.
