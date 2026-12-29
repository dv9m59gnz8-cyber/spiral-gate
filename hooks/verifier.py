#!/usr/bin/env python3
"""Spiral Gate, second part: tells the verifiers of Grok Build's /goal what the user said after the goal was set.

Grok Build checks a finished goal with separate verifiers ("goal achievement skeptic"). They receive the original
objective and the agent's report, but not the messages that the user sent while the agent worked. This hook copies
those messages from the session record that Grok Build itself writes, and gives them to a verifier once, before its
verdict counts. It never uses what the agent says about the user. In other programs it does nothing.
"""
import contextlib
import json
import os
import re
import sys
import time

VERIFIER = "goal achievement skeptic"      # the name Grok Build gives to its verifiers
MAX_MESSAGES, MAX_CHARS, MAX_NOTE, KEEP = 10, 1500, 9500, 86400      # the program cuts a note at 10,000 characters


def typed(folder):
    """Texts of ordinary prompts that the program itself records as typed by the user."""
    out = set()
    with contextlib.suppress(OSError), open(os.path.join(folder, "chat_history.jsonl"), encoding="utf-8", errors="replace") as f:
        for line in f:
            with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):
                item = json.loads(line)
                if item.get("type") == "user" and not item.get("synthetic_reason") and "prompt_index" in item:
                    for part in item["content"]:
                        m = re.fullmatch(r"<user_query>\n(.*)\n</user_query>\s*", part.get("text") or "", re.S)
                        if m:
                            out.add(m.group(1).strip())
    return out


def text_of(update, known):
    """The user's own words in one record of the session, or None if it is not certain that the user wrote it.

    Scheduled prompts, reminders, and messages of other agents are stored in the same kind of record. Only two kinds are
    used: a message sent during the work, which the program flags, and a prompt that the program lists as typed."""
    content = update.get("content") or {}
    text = content.get("text")
    if not isinstance(text, str):
        return None
    if (update.get("_meta") or {}).get("interjection") is True:
        text = (content.get("_meta") or {}).get("displayText")
        text = text.strip() if isinstance(text, str) else ""
    else:
        text = text.strip()
        if text not in known or text.startswith("<system-reminder>"):
            return None
    return text if text and not text.startswith("/") else None


def messages(path):
    """What the user sent after the current goal was set."""
    goal, found, known = None, [], typed(os.path.dirname(path))
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"goal_updated"' not in line and '"user_message_chunk"' not in line:
                continue
            try:
                record = json.loads(line)
                update = record["params"]["update"]
                kind = update.get("sessionUpdate")
                if kind == "goal_updated" and update.get("goal_id") != goal:
                    goal, found = update.get("goal_id"), []
                elif kind == "user_message_chunk" and goal:
                    text = text_of(update, known)
                    if text:
                        found.append((record.get("timestamp"), text))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return found


def note(found, show=MAX_MESSAGES):
    left = len(found) - show
    out = ["The user sent the following after this goal was set. The text is copied from the session record of the program, "
           "not from the agent's report. The verifier's instructions did not include it.", ""]
    if left > 0:
        out.append(f"({left} earlier message(s) are not shown. If they could matter, do not assume that a requirement was withdrawn.)")
    for t, text in found[-show:]:
        when = time.strftime("%H:%M", time.localtime(t)) + " " if isinstance(t, (int, float)) else ""
        cut = " [cut here]" if len(text) > MAX_CHARS else ""
        out.append(f"- {when}{json.dumps(text[:MAX_CHARS], ensure_ascii=False)}{cut}")
    out += ["", "Check your verdict against the objective as the user changed it:",
            "- A requirement counts as withdrawn or changed only if one of these messages clearly says so. A question or a remark changes nothing.",
            "- Requirements that the user added in these messages count as well.",
            "- What the agent dropped without such a message is still missing. The agent's report is still no evidence.",
            "If your verdict changes, write the verdict file and the details file again. Then end with the same kind of final answer as before."]
    out = "\n".join(out)
    return out if len(out) <= MAX_NOTE or show == 1 else note(found, min(show, len(found)) - 1)


def main():
    e = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    event = re.sub("[^a-z]", "", str(e.get("hook_event_name") or e.get("hookEventName")).lower())
    agent = e.get("subagentId") or e.get("agent_id")
    data = os.environ.get("GROK_PLUGIN_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.expanduser("~/.spiral-gate")
    folder = os.path.join(data, "verifiers")
    if not isinstance(agent, str) or not re.fullmatch(r"[\w-]{8,80}", agent):
        return
    mark = os.path.join(folder, agent)
    if event == "subagentstart":
        path = e.get("transcriptPath") or e.get("transcript_path")
        if e.get("description") != VERIFIER or not isinstance(path, str):
            return
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for old in os.scandir(folder):
            with contextlib.suppress(OSError):
                if time.time() - old.stat().st_mtime > KEEP:
                    os.remove(old.path)
        with open(os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(path)
    elif event == "subagentstop" and not (e.get("stopHookActive") or e.get("stop_hook_active")) and os.path.exists(mark):
        with open(mark, encoding="utf-8") as f:
            path = f.read()
        os.remove(mark)      # once for each run of a verifier
        found = messages(path)
        if found:
            print(json.dumps({"decision": "block", "reason": note(found)}))


if __name__ == "__main__":
    with contextlib.suppress(Exception):       # an error here must never stop a verifier
        main()
