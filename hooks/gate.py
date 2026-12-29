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
EDIT = {"search_replace", "write", "edit", "multiedit", "apply_patch"}
SHELL = {"run_terminal_command", "bash"}
KEEP, CLIP, DAYS = 50, 4000, 30       # messages kept, characters kept of each, days kept
MAX_LINES, MAX_CHARS = 500, 60000     # a longer goal file is not judged, and agent edits to it are refused
SAME, SUPPORT = 0.75, 0.8             # share of words that makes two texts "similar" / matches a line to a message
STOP = set("a an the to of in on for and or is are be it its this that with as at by from we you i should must will".split())
CJK = r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+"
NOT = re.compile(r"\b(?:not|no|never|without|cannot|nor|avoid|drop|stop|remove|instead)\b|n['\u2019]t\b|ない|ません|ずに|やめ|禁止|不要|不|别|沒|没|않|말", re.I)
REPLY = re.compile(r"\s*(yes|no)\s+goal\s+(\d+)\s*[.!\u3002]?\s*", re.I)      # the whole message, nothing else
OWN, GONE = "the agent's own proposal, not found in your messages", "you did not mention removing it"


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
    return rem, add        # a moved line is in both


def heading(line, text):
    """The heading above a line, unless it is the first heading of the file."""
    heads, above = [], ""
    for x in lines(text):
        if x == line:
            return above if above in heads[1:] else ""
        if x[0] == "#":
            heads.append(x)
            above = x
    return ""


def too_long(text):
    return len(text or "") > MAX_CHARS or len(lines(text)) > MAX_LINES


def took_effect(p, text):
    now = lines(text)
    return all(x in now for x in p["add"]) and not any(x in now for x in p["rem"] if x not in p["add"])


def key_of(cur, new):
    return hashlib.sha256(json.dumps([lines(cur), lines(new)]).encode()).hexdigest()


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


def patch(text, ours, read_goal):
    """What an apply_patch call does to our files: (touches the history, moves or deletes the goal, new goal text or None)."""
    goal, old, bad, hist, gone = (read_goal() or "").splitlines(), False, False, False, False
    text = text.replace("\r", "")
    for part in re.split(r"(?m)^(?=[ \t]*\*\*\* (?:Add|Update|Delete) File: )", text)[1:]:
        head, _, body = part.partition("\n")
        kind, path = re.match(r"\s*\*\*\* (\w+) File: (.*)", head).groups()
        moved = re.search(r"(?m)^[ \t]*\*\*\* Move to: (.*)$", body)
        which = [ours(x.strip()) for x in [path] + ([moved[1]] if moved else [])]
        hist = hist or "history" in which
        if "goal" not in which:
            continue
        old = True
        gone = gone or kind == "Delete" or moved is not None
        body = re.split(r"(?m)^[ \t]*\*\*\* End", body)[0].rstrip("\n")
        if kind == "Add":
            goal = [x[1:] for x in body.split("\n") if x[:1] == "+"]
        elif kind == "Update":
            for hunk in re.split(r"(?m)^@@.*\n?", body):
                rows = [x or " " for x in hunk.split("\n")] if hunk.strip() else []
                a, b = ([x[1:].rstrip() for x in rows if x[0] != c] for c in "+-")
                at = next((k for k in range(len(goal) - len(a) + 1) if [x.rstrip() for x in goal[k:k + len(a)]] == a), None) if a else len(goal)
                if rows and at is None:
                    bad = True
                elif rows:
                    goal[at:at + len(a)] = b
    return hist, gone, old, None if bad else "\n".join(goal) + "\n"


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (FileNotFoundError, NotADirectoryError):
        return None


def valid(s):
    ok = isinstance(s, dict) and isinstance(s.get("turn"), int) and isinstance(s.get("n"), int) and (s.get("goal") is None or isinstance(s["goal"], str))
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
        self.root = os.path.realpath(get("workspaceRoot") or os.environ.get("CLAUDE_PROJECT_DIR") or self.find_root(cwd))
        self.cwd = cwd
        self.mode = get("permission_mode", "permissionMode") or "default"
        self.tool = get("toolName", "tool_name").lower()
        self.input = e.get("toolInput", e.get("tool_input", {}))
        self.id = get("toolUseId", "tool_use_id")
        self.child = get("subagentType", "agent_type")
        codex = "turn_id" in e      # Codex cannot ask from a hook: it would ignore the question and let the edit through
        self.by_reply = codex or self.mode in ("bypassPermissions", "dontAsk")
        self.prompt = get("prompt")
        self.now = datetime.datetime.now().timestamp()
        self.goal, self.history = (os.path.join(self.root, n) for n in (GOAL, HISTORY))
        self.file = os.path.join(data, hashlib.sha256(self.root.encode("utf-8", "replace")).hexdigest()[:16] + ".json")
        try:
            s = json.loads(read(self.file) or "null")
        except ValueError:
            s = None
        self.s = s if valid(s) else dict(messages=[], proposals=[], turn=0, n=0, goal=None)
        self.s["messages"] = [m for m in self.s["messages"] if self.now - m["t"] < DAYS * 86400]

    @staticmethod
    def find_root(cwd):
        """Where the client does not say: the nearest folder upwards with a GOAL.md, not beyond the repository."""
        d = os.path.realpath(cwd)
        while not os.path.exists(os.path.join(d, GOAL)):
            up = os.path.dirname(d)
            if up == d or os.path.exists(os.path.join(d, ".git")):
                return cwd
            d = up
        return d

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

    def kind(self, path):
        return "goal" if self.same(path, self.goal) else "history" if self.same(path, self.history) else ""

    def question(self, text):
        """Put a question to the user: in the client's prompt, or, where that is not possible, in the chat."""
        if not self.by_reply:
            return "ask", text
        n = self.s["n"] = self.s["n"] + 1
        self.s["proposals"][-1]["n"] = n
        return "deny", (f"{GOAL} is unchanged until the user agrees. Show the user the following question word for word and end your turn. "
                        f"Do not answer it yourself. If the user agrees, make exactly the same edit again.\n\n{text}\n"
                        f"To agree, reply: yes goal {n}\nTo decline, reply: no goal {n}")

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
        if too_long(old) or too_long(cur):
            self.record(how + "; too long to compare", ["(not listed)"], [])
            return ["(too long to compare)"], []
        rem, add = changed(old, cur)
        open_adds = [x for p in self.s["proposals"] if wait and p["status"] == "asked" and p["id"] and not p.get("n") and p["turn"] == self.s["turn"] for x in p["add"] + p["rem"]]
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
        self.s["proposals"].append(dict(key=self.key, rem=rem, add=add, t=self.now, turn=self.s["turn"], status=status, notes=notes or {}, id=self.id if status == "asked" else ""))
        self.s["proposals"] = self.s["proposals"][-KEEP:]

    # events
    def user_prompt(self):
        if self.child or (read(self.goal) is None and not self.s["proposals"]) or re.match(r"\s*<(?:system-reminder|task-notification)", self.prompt):
            return None        # keep nothing before a goal exists; skip text that is not the user's
        self.reconcile(wait=False)
        self.s["turn"] += 1
        m = REPLY.fullmatch(self.prompt)
        for p in self.s["proposals"] if m else []:
            if p.get("n") == int(m[2]) and p["status"] in ("asked", "agreed"):
                p["status"] = "agreed" if m[1].lower() == "yes" else "asked"
        self.s["messages"] = (self.s["messages"] + [dict(t=self.now, text=self.prompt[:CLIP])])[-KEEP:]

    def pre(self):
        if not isinstance(self.input, dict):
            raise TypeError("tool input")
        if self.tool in SHELL:
            return self.pre_shell()
        if self.tool not in EDIT:
            return None
        cur = read(self.goal)
        if self.tool == "apply_patch":
            hist, gone, goal, new = patch(self.input.get("command") or self.input.get("input") or "", self.kind, lambda: cur)
            which = "history" if hist else "goal" if goal else ""
            if gone and not hist:
                return "deny", f"{GOAL} cannot be moved or deleted by the agent. Ask the user to do it by hand."
        else:
            which = self.kind(self.input.get("file_path") or self.input.get("path") or "")
            new = self.after_edit(cur) if which == "goal" else None
        if not which:
            return None
        if which == "history":
            return "deny", f"{HISTORY} is written by Spiral Gate only. Leave it unchanged."
        last = self.s["goal"]
        self.reconcile()
        if new is None:
            return "deny", f"The old text is not in {GOAL}. Read the file again before you edit it."
        if any(len(x) > 300 for x in lines(new) if x not in lines(cur)):
            return "deny", f"A line for {GOAL} is longer than 300 characters. Split it, so that the user can see all of it in the question."
        if too_long(cur) or too_long(new):
            return "deny", f"{GOAL} is longer than Spiral Gate can check ({MAX_LINES} lines). Ask the user to shorten it or to edit it by hand."
        rem, add = changed(cur, new)
        if not rem and not add:
            return None
        self.new, self.key = new, key_of(cur, new)
        for p in self.s["proposals"]:
            if p["status"] == "agreed" and p["key"] == self.key:
                p.update(status="asked", id=self.id, turn=self.s["turn"])       # agreed in the chat; confirmed when it takes effect
                return None
        if self.mode == "plan":
            return "deny", (f"{GOAL} was not changed: in plan mode a new goal is not confirmed. "
                            "Continue with the present goal, and tell the user at the end what you would change and why.")
        return self.judge(rem, add) if cur is not None else self.first(add, last)

    def first(self, add, last):
        if any(p["status"] == "asked" and p["add"] == add and not p["rem"] for p in self.s["proposals"]):
            return "deny", f"The user was asked about this text for {GOAL} and did not approve it. Ask what should be different."
        self.propose([], add, "asked")
        gone = f" {GOAL} existed before and was deleted; it said: {'; '.join(map(quote, lines(last)))}." if last else ""
        return self.question(f"First {GOAL}. Approve only if every line is what you want: " + "; ".join(quote(x) for x in add if x.lower() != "# goal") + "." + gone)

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
        moved = [x for x in rem if x in add]
        src = {x: source(x, self.s["messages"], after) for x in add if x not in moved}
        gone = {x: source(x, self.s["messages"], after, 0.5, False) for x in rem if x not in moved}
        found = any(src.values()) if src else any(gone.values())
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
        said = lambda m, no: f"words match your message of {self.when(m['t'])}" if m else no
        notes = {**{x: said(m, GONE) for x, m in gone.items()}, **{x: said(m, OWN) for x, m in src.items()}, **{x: "moved" for x in moved}}
        for x in add:
            if heading(x, self.new):
                notes[x] += f"; under {quote(heading(x, self.new))}"
        note = lambda x: f" ({notes[x]})" if x in notes else ""
        # clients may show only the first 300 characters, so whose idea it is comes first
        say = ["New goal text: " + "; ".join(quote(x) + note(x) for x in add) + "."] if add else []
        if refused:
            say.append(f"You did not approve {'this' if exact else 'a similar'} change on {self.when(old['t'])}.")
        if gone:
            say.append("Removes: " + "; ".join(quote(x) + note(x) for x in gone) + ".")
        say += [f"You wrote: {quote(x)}" for x in dict.fromkeys(m["text"][:200] for m in {**gone, **src}.values() if m)]
        say.append("After a no, it is not asked again unless you bring it up.")
        if exact:
            self.s["proposals"].remove(exact)
        self.propose(rem, add, "asked", notes)
        return self.question(" ".join(say))

    def writes_ours(self, cmd):
        """Does a shell command write to one of our files in one of the usual ways?"""
        cmd = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?([^\n]*)\n.*?\n\s*\1(?=\s|$)", r"\2", cmd[:200000], flags=re.S)       # leave out text in heredocs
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
        cmd = str(self.input.get("command") or "")
        self.s["absent"] = read(self.goal) is None
        if not self.s["absent"]:
            self.reconcile()
        if "*** Begin Patch" in cmd and not (self.by_reply and re.match(r"\s*(?:apply_patch|applypatch)\s", cmd)):   # Codex reports a plain one again as apply_patch
            hist, _, goal, _ = patch(cmd, self.kind, lambda: "")
            if hist or goal:
                return "deny", f"Change {GOAL} with apply_patch by itself, without other commands around it. {HISTORY} is written by Spiral Gate only."
        if self.writes_ours(cmd):
            return "deny", (f"Change {GOAL} with the edit tool, not with a shell command, so that the user can see the change. "
                            f"{HISTORY} is written by Spiral Gate only.")

    def post(self):
        if self.tool in SHELL:
            how = "by a command (for example git or a script), not confirmed through the gate"
            cur = read(self.goal)
            if self.s["goal"] is not None:
                ch = self.reconcile("changed " + how, wait=False)
            elif self.s.pop("absent", False) and cur is not None:
                ch = ([], lines(cur)[:MAX_LINES])
                self.record("created " + how, *ch)
                self.s["goal"] = cur
            else:
                ch = None
            if ch:
                return "block", (f"The command changed {GOAL}, and the user has not confirmed the change. Removed: {ch[0]}. Added: {ch[1]}. "
                                 "Tell the user, and offer to restore the earlier text.")
            return None
        i = self.input if isinstance(self.input, dict) else {}
        if self.tool == "apply_patch":
            hit = patch(i.get("command") or i.get("input") or "", self.kind, lambda: "")[2]
        else:
            hit = self.tool in EDIT and self.kind(i.get("file_path") or i.get("path") or "") == "goal"
        if not hit:
            return None
        p = next((p for p in self.s["proposals"] if self.id and p["id"] == self.id), None)
        if p and took_effect(p, read(self.goal)):
            self.record("confirmed by you", p["rem"], p["add"], p["notes"])     # the user approved this very call, and it took effect
            p["status"] = "done"
            mine = p["rem"] + p["add"]
            rem, add = changed(self.s["goal"], read(self.goal))
            waiting = mine + [x for q in self.s["proposals"] if q["status"] in ("asked", "agreed") and q["turn"] == self.s["turn"] for x in q["rem"] + q["add"]]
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
