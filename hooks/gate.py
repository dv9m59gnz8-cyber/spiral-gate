#!/usr/bin/env python3
"""Spiral Gate for coding agents: the goal file changes only when the user agrees.

Reads one hook event as JSON on stdin and answers on stdout. Python 3.8+, standard library only.
It opens no network connection. Environment variables read: the plugin data directory and the project root.

Files
  GOAL.md               the goal, in the project root (agent edits go through the gate)
  GOAL.history.md       written by this program: every confirmed change, with time and source
  <plugin data>/*.json  the user's recent messages and open proposals, on this computer only
"""
import contextlib
import datetime
import difflib
import hashlib
import json
import os
import re
import shlex
import sys

GOAL, HISTORY = "GOAL.md", "GOAL.history.md"
EDIT = {"search_replace", "write", "edit", "multiedit"}
SHELL = {"run_terminal_command", "bash"}
KEEP, CLIP, DAYS = 50, 4000, 30       # messages kept, characters kept of each, days kept
MAX_LINES, MAX_CHARS = 500, 60000     # a longer goal file is not judged, and agent edits to it are refused
SAME, SUPPORT = 0.75, 0.8             # share of words that makes two texts "similar" / matches a line to a message
STOP = set("a an the to of in on for and or is are be it its this that with as at by from we you i should must will".split())
CJK = r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+"
NOT = re.compile(r"\b(?:not|no|never|without|cannot|nor|avoid|drop|stop|remove|instead)\b|n['\u2019]t\b|ない|ません|ずに|やめ|禁止|不要|不|别|沒|没|않|말", re.I)
OWN = "the agent's own proposal, not found in your messages"


# -- text ------------------------------------------------------------------------------
def words(s):
    s = s.lower()
    cjk = "".join(re.findall(CJK, s))
    out = [w for w in (x.strip(".-/_") for x in re.findall(r"[\w.\-/]+", re.sub(CJK, " ", s))) if w and w not in STOP]
    return out + [cjk[i:i + 2] for i in range(max(len(cjk) - 1, 0))]


def norm(xs):
    return " ".join(words(" ".join(xs)))


def lines(s):
    return [x.strip() for x in (s or "").splitlines() if x.strip("#*-+ \t")]


def quote(s):
    return '"' + re.sub(r"^(?:[-*+]|#+)\s+", "", s)[:300] + '"'


def changed(old, new):
    a, b = lines(old), lines(new)
    rem, add = [], []
    for op, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            rem += a[i:j]
            add += b[k:m]
    return [x for x in rem if x not in add], [x for x in add if x not in rem]


def source(line, messages, after=0, need=SUPPORT, negation=True):
    """The latest user message whose words match this line, with its closest sentence, or None.

    All numbers must match. The closest sentence must agree with the line on being negated or not,
    and it must not be a question.
    """
    w = set(words(line))
    for m in reversed(messages):
        if m["t"] <= after or not w:
            break
        have = set(words(m["text"]))
        if len(w & have) / len(w) >= need and all(x in have for x in w if re.search(r"\d", x)):
            best = max(re.split(r"(?<=[.!?])\s+|(?<=[\u3002\uff01\uff1f])|\n", m["text"]), key=lambda x: len(w & set(words(x)))).strip()
            if not best.endswith(("?", "\uff1f")) and (not negation or bool(NOT.search(best)) == bool(NOT.search(line))):
                return dict(t=m["t"], text=best)
    return None


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (FileNotFoundError, NotADirectoryError):
        return None


def valid(s):
    ok = isinstance(s, dict) and isinstance(s.get("turn"), int) and (s.get("goal") is None or isinstance(s["goal"], str))
    ok = ok and all(isinstance(s.get(k), list) and all(isinstance(x, dict) for x in s[k]) for k in ("messages", "proposals"))
    ok = ok and all({"t", "text"} <= set(m) for m in s["messages"])
    return ok and all({"rem", "add", "t", "turn", "status", "notes", "id"} <= set(p) for p in s["proposals"])


# -- the gate --------------------------------------------------------------------------
class Gate:
    def __init__(self, e, data):
        def get(*names):
            v = next((e[n] for n in names if e.get(n) is not None), "")
            if not isinstance(v, str):
                raise TypeError(names[0])
            return v
        cwd = get("cwd") or os.getcwd()
        self.root = os.path.realpath(get("workspaceRoot") or os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
        self.cwd = cwd
        self.mode = get("permission_mode", "permissionMode") or "default"
        self.tool = get("toolName", "tool_name").lower()
        self.input = e.get("toolInput", e.get("tool_input", {}))
        self.id = get("toolUseId", "tool_use_id")
        self.child = get("subagentType", "agent_type")
        self.prompt = get("prompt")
        self.now = datetime.datetime.now().timestamp()
        self.goal, self.history = (os.path.join(self.root, n) for n in (GOAL, HISTORY))
        self.file = os.path.join(data, hashlib.sha256(self.root.encode("utf-8", "replace")).hexdigest()[:16] + ".json")
        try:
            s = json.loads(read(self.file) or "null")
        except ValueError:
            s = None
        self.s = s if valid(s) else dict(messages=[], proposals=[], turn=0, goal=None)
        self.s["messages"] = [m for m in self.s["messages"] if self.now - m["t"] < DAYS * 86400]

    def save(self):
        tmp = f"{self.file}.{os.getpid()}"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.file)

    # helpers
    def when(self, t):
        return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")

    def same(self, path, ours):
        """Is this path one of our two files? Follows links and, where the disk ignores case, ignores case."""
        p, q = (os.path.realpath(x) for x in (os.path.join(self.cwd, os.path.expanduser(path)), ours))
        return p == q or (p.casefold() == q.casefold() and os.path.exists(p) and os.path.exists(q) and os.path.samefile(p, q))

    def ours(self, path):
        return bool(path) and (self.same(path, self.goal) or self.same(path, self.history))

    def record(self, how, rem, add, notes=None):
        if not (rem or add) or os.path.islink(self.history):    # never write through a link
            return
        note = lambda x: f" ({notes[x]})" if notes and x in notes else ""
        out = "" if read(self.history) else "# History of GOAL.md\n\nWritten by Spiral Gate. Times are local.\n"
        out += f"\n## {self.when(self.now)}: {how}\n\n"
        out += "".join(f"- removed: {quote(x)}{note(x)}\n" for x in rem) + "".join(f"- added: {quote(x)}{note(x)}\n" for x in add)
        fd = os.open(self.history, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with open(fd, "a", encoding="utf-8", errors="replace") as f:
            f.write(out)

    def reconcile(self, how="changed outside the gate (by hand or by another program)", wait=True):
        """Note a change of GOAL.md that did not pass through the gate. Returns the change, if any."""
        cur, old = read(self.goal), self.s["goal"]
        self.s["goal"] = cur
        if old is None or cur == old:
            return None
        rem, add = changed(old, cur)
        open_adds = [x for p in self.s["proposals"] if wait and p["status"] == "asked" and p["id"] and p["turn"] == self.s["turn"] for x in p["add"] + p["rem"]]
        rem, add = [x for x in rem if x not in open_adds], [x for x in add if x not in open_adds]
        self.record(how, rem, add)
        return (rem, add) if rem or add else None

    def after_edit(self, cur):
        """The text after this edit, or None if the old text is not in the file."""
        i = self.input
        if "content" in i:
            if not isinstance(i["content"], str):
                raise TypeError("content")
            return i["content"]
        for x in i.get("edits") or [i]:
            a, b = x.get("old_string") or "", x.get("new_string") or ""
            if a == "" and not cur:
                cur = b
            elif a == "" or a not in (cur or ""):
                return None
            else:
                cur = cur.replace(a, b) if x.get("replace_all") else cur.replace(a, b, 1)
        return cur

    def propose(self, rem, add, status, notes=None):
        self.s["proposals"].append(dict(rem=rem, add=add, t=self.now, turn=self.s["turn"], status=status, notes=notes or {}, id=self.id if status == "asked" else ""))
        self.s["proposals"] = self.s["proposals"][-KEEP:]

    # events
    def user_prompt(self):
        if self.child or read(self.goal) is None or re.match(r"\s*<(?:system-reminder|task-notification)", self.prompt):
            return None        # keep nothing before a goal exists; skip text that is not the user's
        self.reconcile()
        self.s["turn"] += 1
        self.s["messages"] = (self.s["messages"] + [dict(t=self.now, text=self.prompt[:CLIP])])[-KEEP:]

    def pre(self):
        if not isinstance(self.input, dict):
            raise TypeError("tool input")
        if self.tool in SHELL:
            return self.pre_shell()
        if self.tool not in EDIT:
            return None
        path = self.input.get("file_path") or self.input.get("path") or ""
        if not self.ours(path):
            return None
        if self.same(path, self.history):
            return "deny", f"{HISTORY} is written by Spiral Gate only. Leave it unchanged."
        last = self.s["goal"]
        self.reconcile()
        cur = read(self.goal)
        new = self.after_edit(cur)
        if new is None:
            return "deny", f"The old text is not in {GOAL}. Read the file again before you edit it."
        if max(len(cur or ""), len(new)) > MAX_CHARS or max(len(lines(cur)), len(lines(new))) > MAX_LINES:
            return "deny", f"{GOAL} is longer than Spiral Gate can check ({MAX_LINES} lines). Ask the user to shorten it or to edit it by hand."
        rem, add = changed(cur, new)
        if not rem and not add:
            return None
        if self.mode in ("bypassPermissions", "dontAsk", "plan"):
            return "deny", (f"{GOAL} was not changed: in this mode the user cannot be asked to confirm a new goal. "
                            "Continue with the present goal, and tell the user at the end what you would change and why.")
        return self.judge(rem, add) if cur is not None else self.first(add, last)

    def first(self, add, last):
        if any(p["status"] == "asked" and p["add"] == add and not p["rem"] for p in self.s["proposals"]):
            return "deny", f"The user was asked about this text for {GOAL} and did not approve it. Ask what should be different."
        self.propose([], add, "asked")
        gone = f" {GOAL} existed before and was deleted; it said: {'; '.join(map(quote, lines(last)))}." if last else ""
        return "ask", f"First {GOAL}. Approve only if every line is what you want: " + "; ".join(quote(x) for x in add if x.lower() != "# goal") + "." + gone

    def judge(self, rem, add):
        key = (norm(rem), norm(add))
        ratio = lambda x, y: difflib.SequenceMatcher(None, x.split(), y.split(), autojunk=False).ratio()
        exact = near = None
        for p in self.s["proposals"]:
            k = (norm(p["rem"]), norm(p["add"]))
            if (p["rem"], p["add"]) == (rem, add) or (k == key and any(k)):
                exact = p
            elif ratio(" | ".join(k), " | ".join(key)) >= SAME:
                near = p
        old = exact or near
        refused = old is not None and old["status"] == "asked"      # asked earlier and never carried out
        after = old["t"] if refused else 0
        loose = [x for x in rem if not any(ratio(norm([x]), norm([y])) >= 0.4 for y in add)] if add else rem   # removed, not reworded
        src = {x: source(x, self.s["messages"], after) for x in add}
        gone = {x: source(x, self.s["messages"], after, 0.5, False) for x in loose}
        found = any(src.values()) if add else any(gone.values())
        if refused and exact and not found:
            return "deny", (f"The user was asked about this change on {self.when(old['t'])} and did not approve it. {GOAL} stays as it is. "
                            "Do not propose it again unless the user brings it up.")
        if not found and (old is None or (old["status"] == "held" and old["turn"] == self.s["turn"])):
            if old is None:
                self.propose(rem, add, "held")
            return "deny", (f"Held: this change is not in the user's messages, so {GOAL} stays as it is. Go on with the present goal, "
                            "and tell the user in your reply what you would change and what it is based on. "
                            "If the user did ask for it, write the line in the user's own words. "
                            "If you propose it again in a later turn, the user is asked once.")
        notes = {x: f"words match your message of {self.when(m['t'])}" if m else OWN for x, m in {**gone, **src}.items()}
        note = lambda x: f" ({notes[x]})" if x in notes else ""
        # clients may show only the first 300 characters, so whose idea it is comes first
        say = ["New goal text: " + "; ".join(quote(x) + note(x) for x in add) + "."] if add else []
        if refused:
            say.append(f"You did not approve {'this' if exact else 'a similar'} change on {self.when(old['t'])}.")
        if rem:
            say.append("Removes: " + "; ".join(quote(x) + note(x) for x in rem) + ".")
        say += [f"You wrote: {quote(x)}" for x in dict.fromkeys(m["text"][:200] for m in {**gone, **src}.values() if m)]
        say.append("After a no, it is not asked again unless you bring it up.")
        if exact:
            self.s["proposals"].remove(exact)
        self.propose(rem, add, "asked", notes)
        return "ask", " ".join(say)

    def writes_ours(self, cmd):
        """Does a shell command write to one of our files in one of the usual ways?"""
        for seg in re.split(r"[;&\n]|(?<!>)\|", cmd[:20000])[:400]:
            if "goal" not in seg.lower():
                continue
            unq = lambda x: x.strip("'\"")
            if any(self.ours(unq(x)) for x in re.findall(r">[>|]?\s*(\"[^\"]*\"|'[^']*'|[^\s<>]+)", seg)):
                return True
            try:
                t = shlex.split(re.sub(r"\d?>[>|&]?\s*\S+|<\s*\S+", " ", seg))
            except ValueError:
                t = seg.split()
            while t and (t[0] in ("sudo", "command", "env", "(", "{") or re.match(r"\w+=", t[0])):
                t = t[1:]
            if not t:
                continue
            name, args = os.path.basename(t[0]), t[1:]
            files = [x for x in args if not x.startswith("-") and self.ours(x)]
            inplace = any(re.match(r"-[a-zA-Z]*i|--in-place", x) for x in args)
            if files and (name in ("rm", "unlink", "truncate", "tee", "mv") or (name in ("sed", "gsed", "perl") and inplace)
                          or (name in ("cp", "install", "ln") and self.ours(args[-1])) or (name == "git" and args[0] in ("checkout", "restore", "rm", "mv"))):
                return True
            if name == "dd" and any(x.startswith("of=") and self.ours(x[3:]) for x in args):
                return True
        return False

    def pre_shell(self):
        if read(self.goal) is not None:
            self.reconcile()
        if self.writes_ours(str(self.input.get("command") or "")):
            return "deny", (f"Change {GOAL} with the edit tool, not with a shell command, so that the user can see the change. "
                            f"{HISTORY} is written by Spiral Gate only.")

    def post(self):
        if self.tool in SHELL:
            ch = self.reconcile("changed by a command (for example git or a script), not confirmed through the gate") if self.s["goal"] is not None else None
            if ch:
                return "block", (f"The command changed {GOAL}, and the user has not confirmed the change. Removed: {ch[0]}. Added: {ch[1]}. "
                                 "Tell the user, and offer to restore the earlier text.")
            return None
        path = self.input.get("file_path") or self.input.get("path") if isinstance(self.input, dict) else ""
        if self.tool not in EDIT or not path or not self.same(path, self.goal):
            return None
        p = next((p for p in self.s["proposals"] if self.id and p["id"] == self.id), None)
        now = lines(read(self.goal))
        if p and all(x in now for x in p["add"]) and not any(x in now for x in p["rem"]):
            self.record("confirmed by you", p["rem"], p["add"], p["notes"])     # the user approved this very call, and it took effect
            p["status"] = "done"
            mine = p["rem"] + p["add"]
            rem, add = changed(self.s["goal"], read(self.goal))
            waiting = mine + [x for q in self.s["proposals"] if q["status"] == "asked" and q["turn"] == self.s["turn"] for x in q["rem"] + q["add"]]
            self.record("changed by an edit that the gate did not see beforehand", [x for x in rem if x not in waiting], [x for x in add if x not in waiting])
            self.s["goal"] = read(self.goal)
        else:
            self.reconcile("changed by an edit that was not confirmed through the gate", wait=False)
        if p:
            self.s["proposals"].remove(p)      # carried out, or the tool failed: either way it is not a refusal

    failed = post


@contextlib.contextmanager
def locked(data):
    """One event at a time, where the system offers file locks."""
    f = None
    try:
        import fcntl
        f = open(os.path.join(data, "lock"), "w")
        fcntl.flock(f, fcntl.LOCK_EX)
    except (ImportError, OSError):
        pass
    try:
        yield
    finally:
        if f:
            f.close()


def main():
    raw = sys.stdin.buffer.read()
    event = None
    try:
        e = json.loads(raw.decode("utf-8", "replace"))
        event = re.sub("[^a-z]", "", str(e.get("hook_event_name") or e.get("hookEventName")).lower())
        act = {"userpromptsubmit": Gate.user_prompt, "pretooluse": Gate.pre, "posttooluse": Gate.post, "posttoolusefailure": Gate.failed}.get(event)
        if act is None:
            return
        data = os.environ.get("GROK_PLUGIN_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.expanduser("~/.spiral-gate")
        with contextlib.suppress(OSError):
            os.makedirs(data, mode=0o700, exist_ok=True)
        with locked(data):
            g = Gate(e, data)
            before = json.dumps(g.s)
            r = act(g)
            if json.dumps(g.s) != before:
                with contextlib.suppress(OSError):
                    g.save()
    except Exception as x:       # hooks fail open, so an error here must not let an edit of the goal through
        if event in (None, "pretooluse") and re.search(rb"goal(?:\.history)?\.md", raw, re.I):
            r, event = ("deny", f"Spiral Gate had an internal error ({type(x).__name__}), so this call that mentions {GOAL} was not allowed. Tell the user."), "pretooluse"
        else:
            return
    if r and event == "pretooluse":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": r[0], "permissionDecisionReason": r[1]}}))
    elif r:
        print(json.dumps({"decision": r[0], "reason": r[1]}))


if __name__ == "__main__":
    main()
