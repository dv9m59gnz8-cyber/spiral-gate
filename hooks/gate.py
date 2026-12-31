#!/usr/bin/env python3
"""Spiral Gate for coding agents: the goal file changes only when the user agrees.

Reads one hook event as JSON on stdin and answers on stdout. Python 3.8+, standard library only.
It opens no network connection. Environment variables read: the plugin data
directory, the project root, and whether GROK_HOOK_EVENT is set, which tells that the client is Grok Build.

Files
  GOAL.md               the goal, in the project root (agent edits go through the gate)
  GOAL.history.md       written by this program: every change that it sees, with time, source, and whether you agreed
  <plugin data>/*.json  the user's recent messages and open proposals, on this computer only
  the session record    read only: in Grok Build for messages sent during the work, in Claude Code to see what /rewind removed
"""
import contextlib
import datetime
import difflib
import functools
import hashlib
import json
import os
import re
import shlex
import sys
import time

GOAL, HISTORY = "GOAL.md", "GOAL.history.md"
NAME = r"goal(?:\.history)?\.md"
EDIT = {"search_replace", "write", "edit", "multiedit", "apply_patch"}
SHELL = {"run_terminal_command", "bash"}      # tools of other servers (mcp__...) are watched in the same way
CHOICE = "askuserquestion"            # Claude Code: the agent offers options, and the user chooses or types
KEEP, CLIP, DAYS = 50, 4000, 30       # messages kept, characters kept of each, days kept
MAX_LINES, MAX_CHARS = 500, 60000     # a longer goal file is not judged, and agent edits to it are refused
REMIND = 6000                         # a longer goal is not repeated after a summary; the agent is told to read the file
SAME, SUPPORT = 0.75, 0.8             # share of words that makes two texts "similar" / matches a line to a message
STOP = set("a an the to of in on for and or is are be it its this that with as at by from we you i should must will".split())
CJK = r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+"
NOT = re.compile(r"\b(?:not|no|never|without|cannot|nor|avoid|drop|stop|remove|instead|omit|exclude|skip|except|leave\s+(?:\w+\s+){0,4}?out|leaving\s+out)\b|n['\u2019]t\b|[うくぐすつぬぶむる]な(?=[\s。！!」』]|$)|ない|ません|ずに|やめ|禁止|不要|不|别|沒|没|않|말", re.I)
REPLY = re.compile(r"\s*(yes|no)\s+goal\s+(\d+)\s*[.!\u3002]?\s*", re.I)      # the whole message, nothing else
AS_IS = re.compile(r"\s*yes\s+goal\s*[.!\u3002]?\s*", re.I)       # the user confirms the file as it stands
# Taking a requirement back. NOT covers most ways of saying no; these two cover a line that is dropped by name, and a "not" that is itself dropped.
UNDO = re.compile(r"\b(?:delete|forget|scrap|cancel|withdraw|undo)\b|削除|取り消|撤回|なくして|外して", re.I)
LIFT = re.compile(r"\b(?:drop|remove|delete|forget|scrap|cancel|withdraw|lift|ignore)\b.{0,80}(?:\b(?:not|never|no|without)\b|n['\u2019]t\b)|(?:ない|禁止).{0,20}(?:やめ|外し|なくし|取り消|撤回|削除|不要)", re.I | re.S)
REMIND_ME = re.compile(r"\b(?:do\s+not|don['\u2019]?t|never)\s+forget\b|忘れ(?:ずに|ないで|ないように)", re.I)
WAIT, LAG = 5, 1                      # seconds to wait for another process, and for a session record that is written late
MAX_RECORD = 100 * 10 ** 6            # a longer session record is not searched for removed messages
BUDGET = 2                            # seconds after which no further session record is opened to check a quoted message
YES_TIME = 4                          # seconds to check a yes, which lets an edit through without a further question
START, LIMIT = time.time(), 7.5       # no record is read later than this after the start: after ten seconds the program ends the hook and lets the edit through
SESSIONS = 200                        # sessions whose turns are remembered
OWN, GONE = "the agent's own proposal, not found in your messages", "you did not mention removing it"


# -- text ------------------------------------------------------------------------------
@functools.lru_cache(None)
def words(s):
    s = s.lower()
    cjk = "".join(re.findall(CJK, s))
    out = [w for w in (x.strip(".-/_") for x in re.findall(r"[\w.\-/]+", re.sub(CJK, " ", s))) if w and w not in STOP]
    return tuple(out + [cjk[i:i + 2] for i in range(max(len(cjk) - 1, 0))])


@functools.lru_cache(None)
def bag(s):
    """The different words of a text, and those of them with a digit."""
    w = frozenset(words(s))
    return w, frozenset(x for x in w if re.search(r"\d", x))


@functools.lru_cache(None)
def sentences(s):
    return tuple(x.strip() for x in re.split(r"(?<=[.!?])\s+|(?<=[\u3002\uff01\uff1f])|\n", s))


def digest(s):
    """Finds a text again without keeping it."""
    return hashlib.sha256(s.strip()[:CLIP].strip().encode("utf-8", "replace")).hexdigest()


@functools.lru_cache(None)
def negated(s):
    """Does it say "not"? "Do not forget to" is a request like any other."""
    return bool(NOT.search(REMIND_ME.sub(" ", s)))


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


def place(line, text):
    """Where a line stands: the heading above it, the line that it is nested under, and its indentation. None if it is not there."""
    head, over = "", []
    for x in (text or "").splitlines():
        if not x.strip():
            continue
        deep = len(x) - len(x.lstrip())
        over = [y for y in over if y[0] < deep]
        if x.strip() == line:
            return [head, over[-1][1] if over else "", deep]
        over.append((deep, x.strip()))
        if x.strip()[0] == "#":
            head, over = x.strip(), []
    return None


def too_long(text):
    return len(text or "") > MAX_CHARS or len(lines(text)) > MAX_LINES


def took_effect(p, text):
    now = lines(text)
    return all(x in now for x in p["add"]) and not any(x in now for x in p["rem"] if x not in p["add"])


def indents(text):
    return {x.strip(): x[:len(x) - len(x.lstrip())] for x in (text or "").splitlines() if x.strip()}


def key_of(cur, new):
    return hashlib.sha256(json.dumps([lines(cur), lines(new)]).encode()).hexdigest()


def opposes(said, line):
    """Does this sentence take back what the line says? A comparison of a few words, not of meaning."""
    twice = LIFT if negated(line) else UNDO
    said, plain = REMIND_ME.sub(" ", said), REMIND_ME.sub(" ", line)
    return negated(said) != negated(line) or bool(twice.search(said) and not twice.search(plain))


def alike(a, b):
    """Two lines with mostly the same words, the same numbers, and the same "not"."""
    (x, i), (y, j) = bag(a), bag(b)
    return a == b or bool(x and y and i == j and len(x & y) / max(len(x), len(y)) >= SAME and negated(a) == negated(b))


class Record:
    """The session record of Claude Code: which prompts still belong to the conversation.

    /rewind tells hooks nothing. The record keeps the removed messages, and the next prompt is attached above them, so they
    are not on the way from the newest entry back to the start. The form of the record is internal to Claude Code: whatever
    is not recognized here gives "unknown" and never an answer.
    """
    def __init__(self, path, prompt=None, stop=float("inf")):
        items, last, tip = {}, None, None
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_RECORD:        # a pipe would never end
            raise ValueError("no record, or too long")
        self.prompts, self.queued, self.kinds = {}, {}, {}
        with open(path, encoding="utf-8", errors="replace") as f:
            for row in f:
                if time.time() > stop:
                    raise TimeoutError("no time left")
                try:
                    e = json.loads(row)
                except (ValueError, RecursionError):
                    continue        # perhaps a line that is being written
                if not isinstance(e, dict) or not isinstance(e.get("uuid"), str) or e.get("isSidechain"):
                    continue
                u, up = e["uuid"], [e.get("parentUuid")]
                if e.get("subtype") == "compact_boundary":       # a summary starts a new tree and names the place where it was made
                    meta = e.get("compactMetadata") if isinstance(e.get("compactMetadata"), dict) else {}
                    up = [e.get("logicalParentUuid")] + ([last] if "messagesSummarized" in meta else [])       # "Summarize from here" names the place above the summarized part
                items[u] = [x for x in up if isinstance(x, str)]
                last = u
                att = e["attachment"] if isinstance(e.get("attachment"), dict) else {}
                if e.get("type") == "user" and isinstance(e.get("promptId"), str) and not e.get("isCompactSummary"):
                    self.note(self.prompts, e["promptId"], u, e.get("origin"))
                    tip = u if e["promptId"] == prompt else tip
                elif att.get("type") == "queued_command" and isinstance(att.get("prompt"), str):
                    self.note(self.queued, digest(att["prompt"]), u, att.get("origin"))
        self.seen = prompt is None or tip is not None
        todo, self.on, self.whole = [last if prompt is None else tip], set(), True
        while todo:
            u = todo.pop()
            if u in self.on:
                continue
            if u not in items:
                self.whole = False
                continue
            self.on.add(u)
            todo += items[u]

    def note(self, table, key, u, origin):
        table.setdefault(key, []).append(u)
        kind = origin.get("kind") if isinstance(origin, dict) else None
        if isinstance(kind, str) and kind != "human":
            self.kinds[key] = kind

    def has(self, table, key):
        """True: in the conversation. False: removed from it. None: cannot be told."""
        if key not in table:
            return None
        return True if any(u in self.on for u in table[key]) else False if self.whole else None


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
                rows = [x or " " for x in (hunk[:-1] if hunk[-1:] == "\n" else hunk).split("\n")] if hunk.strip() else []
                a, b = ([x[1:].rstrip() for x in rows if x[0] != c] for c in "+-")
                at = next((k for k in range(len(goal) - len(a) + 1) if [x.rstrip() for x in goal[k:k + len(a)]] == a), None) if a else len(goal)
                if rows and at is None:
                    bad = True
                elif rows:
                    goal[at:at + len(a)] = b
    return hist, gone, old, None if bad else "\n".join(goal) + "\n"


def read(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:       # an invisible mark at the start is not part of the text
            return f.read()
    except (FileNotFoundError, NotADirectoryError):
        return None


def valid(s):
    """Has the stored state the expected form? If not, it is started anew, and changes are held."""
    when = lambda x: type(x) in (int, float) and 0 <= x < 10 ** 11
    texts = lambda x: isinstance(x, list) and all(isinstance(y, str) for y in x)
    dicts = lambda x: isinstance(x, list) and all(isinstance(y, dict) for y in x)
    table = lambda x, ok: isinstance(x, dict) and all(ok(y) for y in x.values())
    whole = lambda x: type(x) is int
    said = lambda x: isinstance(x, dict) and when(x.get("t")) and isinstance(x.get("quote"), str) and isinstance(x.get("key"), str)
    ok = isinstance(s, dict) and whole(s.get("turn")) and whole(s.get("n")) and whole(s.get("seen", 0)) and (s.get("goal") is None or isinstance(s["goal"], str))
    ok = ok and all(dicts(s.get(k, d)) for k, d in (("messages", None), ("proposals", None), ("past", []), ("withdrawn", [])))
    ok = ok and all(when(x.get("t")) and isinstance(x.get("text"), str) for k in ("messages", "past", "withdrawn") for x in s.get(k, []))
    ok = ok and all("place" in x for x in s.get("past", [])) and all(x.get("said") is None or said(x["said"]) for x in s.get("withdrawn", []))
    ok = ok and all(texts(s.get(k, [])) for k in ("ok", "remind", "told", "skip", "running"))
    ok = ok and all(table(s.get(k, {}), f) for k, f in (("turns", whole), ("heard", whole), ("since", when), ("paths", lambda x: isinstance(x, str))))
    return ok and all(texts(p.get("rem")) and texts(p.get("add")) and when(p.get("t")) and whole(p.get("turn")) and isinstance(p.get("status"), str) and isinstance(p.get("id"), str)
                      and table(p.get("notes"), lambda x: isinstance(x, str)) and table(p.get("said", {}), said) and isinstance(p.get("yes", {}), dict) for p in s["proposals"])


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
        self.shell = self.tool in SHELL or self.tool.startswith("mcp__")
        self.answer = e.get("tool_response", e.get("toolResponse"))
        self.id = get("toolUseId", "tool_use_id")
        self.pid = get("prompt_id")          # Claude Code: the prompt that this event belongs to
        self.agent = get("subagentId", "agent_id")
        self.child = get("subagentType") or self.agent or ("" if self.pid else get("agent_type"))       # "claude --agent NAME" gives a name to the main session as well
        codex = "turn_id" in e      # Codex cannot ask from a hook: it would ignore the question and let the edit through
        self.by_reply = codex or self.mode in ("bypassPermissions", "dontAsk")
        self.prompt = get("prompt")
        self.source = get("source")
        self.transcript = get("transcriptPath", "transcript_path")
        self.session = get("sessionId", "session_id") or self.transcript       # empty: the session is not known, and nothing counts as a later turn
        self.now = datetime.datetime.now().timestamp()
        self.goal, self.history = (os.path.join(self.root, n) for n in (GOAL, HISTORY))
        self.file = os.path.join(data, hashlib.sha256(self.root.encode("utf-8", "replace")).hexdigest()[:16] + ".json")
        try:
            s = json.loads(read(self.file) or "null")
        except ValueError:
            s = None
        self.s = s if valid(s) else dict(messages=[], proposals=[], turn=0, n=0, goal=None)
        if self.s["goal"]:        # saved by a version that kept an invisible mark at the start
            self.s["goal"] = self.s["goal"].lstrip("\ufeff")
            self.s["ok"] = [x.lstrip("\ufeff") for x in self.s.get("ok", [])]
        self.s["messages"].sort(key=lambda m: m["t"])
        if "withdrawn" not in self.s:        # saved by a version before 0.4.2
            self.s["withdrawn"] = [dict(t=m["t"], text=m["text"], agreed=True) for m in self.s.get("past", [])]
        self.expired = self.expire()
        self.records, self.against, self.reading, self.doubt = {}, {}, 0, ""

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
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump(self.s, f)
            os.replace(tmp, self.file)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(tmp)
            raise

    # whose turn it is, and which messages still count
    def later(self, p):
        """Has the user sent a prompt in this session after this proposal? Prompts in other sessions do not count, nor does one sent into the running turn."""
        if not self.session or (p.get("pid") and p["pid"] == self.pid) or (self.agent and p.get("agent") == self.agent):
            return False
        r = self.record_of(self.transcript) if self.pid else None
        if r and self.pid in r.kinds:        # this turn was started by the program or by another session
            return False
        return self.s.get("turns", {}).get(self.session, 0) > p["turn"]

    def open(self, p, wait=True):
        """Can the answer to this question still arrive? Until the session that asked goes on to its next prompt, or for a day."""
        if self.now - p["t"] > 86400 or (not wait and p.get("session", "") == self.session):
            return False
        return self.s.get("turns", {}).get(p["session"], 0) <= p["turn"] if p.get("session") else p["turn"] == self.s["turn"]

    def record_of(self, path, stop=0):
        """The session record at this path, or None. For the running session it must contain the present prompt. `stop` gives a time of its own instead of BUDGET."""
        if path not in self.records:
            r, late, end = None, False, time.time() + LAG
            mine = path == self.transcript and not self.child
            while path.endswith(".jsonl") and (stop or self.reading < BUDGET):
                try:
                    r = Record(path, self.pid if mine else None, stop or START + LIMIT)
                except TimeoutError:
                    r, late = None, True
                except (OSError, ValueError):
                    r = None
                if r is None or r.seen or time.time() > end:
                    break
                time.sleep(0.05)
            if stop and late:
                return None
            self.records[path] = r if r and r.seen else None
            self.reading += time.time() - end + LAG
        return self.records[path]

    def removed(self, m, stop=0):
        """Was this message removed with /rewind, or sent by a program? True, False, or None if that cannot be told."""
        pid, text = m.get("pid"), m.get("key") or digest(m.get("text") or "")
        if not pid:
            return None if self.pid else False
        sure = True
        for path in dict.fromkeys([self.transcript, self.s.get("paths", {}).get(m.get("session"), "")]):
            r = self.record_of(path, stop) if path else None
            sure = sure and r is not None        # without its own record this session may be a branch in which the message was removed
            table, key = (r.queued, text) if r and text in r.queued else (r.prompts if r else {}, pid)
            if r and key in table:
                has = r.has(table, key)
                return True if key in r.kinds else False if pid == self.pid else True if has is False else False if has and sure else None
        return False if pid == self.pid else None

    def find(self, line, after=0, need=SUPPORT, negation=True):
        """The latest user message whose words match this line, with its closest sentence, or None.

        All numbers must match. The closest sentence must agree with the line on being negated or not, and it must not be
        a question. A later sentence that takes the line back ends the search: older requests no longer count.
        """
        w, num = bag(line)
        for m in reversed(self.s["messages"]):
            if m["t"] <= after or not w:
                break
            have = bag(m["text"])[0]
            if len(w & have) / len(w) >= need and num <= have:
                best = max(sentences(m["text"]), key=lambda x: len(w & bag(x)[0]))
                if best.endswith(("?", "\uff1f")):
                    continue
                gone = self.removed(m)
                if gone:
                    continue
                found = dict(t=m["t"], text=best, chosen=bool(m.get("chosen")), unchecked=gone is None, elsewhere=bool(m.get("session")) and m["session"] != self.session,
                             origin=self.trace(m))
                if not negation or not opposes(best, line):
                    return found
                if len(w & bag(best)[0]) / len(w) >= need:
                    self.against[line] = found
                    break
        return None

    @staticmethod
    def trace(m):
        """Finds a message again, for example to see whether it was removed, without a copy of its text."""
        return dict(t=m["t"], key=digest(m["text"]), session=m.get("session", ""), pid=m.get("pid", ""))

    def expire(self):
        """Nothing that the user wrote is kept for more than DAYS days, wherever a part of it is quoted."""
        new = lambda x: self.now - x["t"] < DAYS * 86400
        before = json.dumps(self.s)
        self.s["messages"] = [m for m in self.s["messages"] if new(m)]
        self.s["withdrawn"] = [w for w in self.s["withdrawn"] if new(w)]
        for w in self.s["withdrawn"]:
            if w.get("said") and not new(w["said"]):
                w["said"] = None
        for p in self.s["proposals"]:
            if p.get("said"):
                p["said"] = {x: m for x, m in p["said"].items() if new(m) and new(p)}
        return json.dumps(self.s) != before

    def withdrawal(self, line):
        """The latest removal of this line, or of one with nearly the same words, from the goal."""
        return next((w for w in reversed(self.s["withdrawn"]) if alike(w["text"], line)), None)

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

    def record(self, how, rem, add, notes=None, said=None):
        if not (rem or add):
            return
        yes = how.startswith("confirmed")
        gone = [dict(t=self.now, text=x, agreed=yes, said=(said or {}).get(x)) for x in rem if x not in add and words(x)]
        back = [w for w in self.s["withdrawn"] if not any(alike(w["text"], x) for x in add)] if yes else self.s["withdrawn"]
        self.s["withdrawn"] = (back + gone)[-MAX_LINES:]
        if yes:
            ok = self.s.get("ok", [])
            self.s["past"] = ([m for m in self.s.get("past", []) if m["text"] not in rem and m["text"] not in add] + [dict(t=self.now, text=x, place=place(x, self.s["goal"])) for x in rem if x in ok and x not in add and place(x, self.s["goal"])])[-MAX_LINES:]
            self.s["ok"] = ([x for x in ok if x not in rem and x not in add] + add)[-2 * MAX_LINES:]
            since = {**self.s.get("since", {}), **{x: self.now for x in add if x not in rem}}
            self.s["since"] = {x: since[x] for x in self.s["ok"] if x in since}
        else:      # a line that was moved without the user may stand under another heading now
            self.s["ok"] = [x for x in self.s.get("ok", []) if not (x in rem and x in add)]
        note = lambda x: f" ({notes[x]})" if notes and x in notes else ""
        out = "" if read(self.history) else "# History of GOAL.md\n\nWritten by Spiral Gate. Times are local.\n"
        out += f"\n## {self.when(self.now)}: {how}\n\n"
        out += "".join(f"- removed: {quote(x)}{note(x)}\n" for x in rem) + "".join(f"- added: {quote(x)}{note(x)}\n" for x in add)
        if os.path.islink(self.history):    # never write through a link
            return
        entry = [[c, x[:2000], (notes or {}).get(x) or ("first goal" if yes else "")] for c, xs in (("removed", rem), ("added", add)) for x in xs]
        out += "<!-- spiral-gate " + json.dumps(dict(time=self.when(self.now), agreed=yes, how=how, changes=entry)).replace("<", "\\u003c").replace(">", "\\u003e") + " -->\n"      # for tools/ledger.py
        fd = os.open(self.history, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with open(fd, "a", encoding="utf-8", errors="replace") as f:
            f.write(out)

    def pending(self, wait, xs):
        """Is one of these lines in a question whose answer is not reported yet? Without `wait`, only questions of other sessions count."""
        return any(x in xs for p in self.s["proposals"] if p["id"] and (p["status"] == "using" or (p["status"] == "asked" and not p.get("n"))) and self.open(p, wait) for x in p["add"] + p["rem"])

    def reconcile(self, how="changed outside the gate (by hand or by another program)", wait=True):
        """Note a change of GOAL.md that did not pass through the gate. Returns the change, if any."""
        cur, old = read(self.goal), self.s["goal"]
        if old is None or cur == old:
            if old is None and cur is not None and self.s.get("absent") and not self.pending(wait, lines(cur)):
                self.s["absent"] = False
                self.record("created outside the gate, not confirmed", [], lines(cur)[:MAX_LINES])
            elif old is None and cur is not None and self.s.get("absent"):
                return None
            self.s["goal"] = cur
            return None
        if too_long(old) or too_long(cur):
            self.s["goal"] = cur
            self.record(how + "; too long to compare", ["(not listed)"], [])
            return ["(too long to compare)"], []
        rem, add = changed(old, cur)
        if self.pending(wait, rem + add):
            return None        # perhaps an approved edit that is not reported yet: look again at the next event
        self.s["goal"] = cur
        self.record(how, rem, add)
        return (rem, add) if rem or add else None

    def given(self, *names):
        """The first of these inputs. If the call has none of them, it cannot be judged, and that is an error."""
        v = next((self.input[n] for n in names if self.input.get(n)), None)
        if not isinstance(v, str):
            raise TypeError(names[0])
        return v

    def after_edit(self, cur):
        """The text after this edit, or None if the old text is not in the file."""
        i = self.input
        if "content" in i:
            if not isinstance(i["content"], str):
                raise TypeError("content")
            return i["content"]
        for x in i.get("edits") or [i]:
            if "old_string" not in x and "new_string" not in x:
                raise TypeError("edit")
            a, b = x.get("old_string") or "", x.get("new_string") or ""
            if a == "" and not cur:
                cur = b
            elif a == "" or a not in (cur or ""):
                return None
            else:
                cur = cur.replace(a, b) if x.get("replace_all") else cur.replace(a, b, 1)
        return cur

    def propose(self, rem, add, status, notes=None, said=None):
        self.s["proposals"].append(dict(key=self.key, rem=rem, add=add, t=self.now, turn=self.s["turn"], status=status, notes=notes or {}, id=self.id if status == "asked" else "",
                                        session=self.session, pid=self.pid, agent=self.agent, said=said or {}))
        self.s["proposals"] = self.s["proposals"][-KEEP:]

    # events
    def user_prompt(self):
        if self.child or (read(self.goal) is None and not self.s["proposals"]) or re.match(r"\s*<(?:system-reminder|task-notification)", self.prompt):
            return None        # keep nothing before a goal exists; skip text that is not the user's
        self.reconcile(wait=False)
        self.heard(self.prompt, self.now)

    def heard(self, prompt, t):
        self.s["turn"] += 1        # one count for the project; `turns` holds its value at the last prompt of each session
        if self.session:
            for name, x in (("turns", self.s["turn"]), ("paths", self.transcript)):
                d = self.s.setdefault(name, {})
                d.pop(self.session, None)
                d[self.session] = x
                self.s[name] = dict(list(d.items())[-SESSIONS:])
        for p in self.s["proposals"]:
            if p["status"] == "using" and not self.open(p):        # agreed, but the edit was never reported as done
                p["status"] = "agreed"
        goal = read(self.goal)
        if AS_IS.fullmatch(prompt) and goal and not too_long(goal) and not any(p["status"] == "asked" and p.get("n") for p in self.s["proposals"]):
            now, ok = list(dict.fromkeys(lines(goal))), self.s.get("ok", [])
            gone, new = [x for x in dict.fromkeys(ok) if x not in now], [x for x in now if x not in ok]
            self.record("confirmed by you", gone, new, dict.fromkeys(gone + new, "confirmed as the file stands"))
        m = REPLY.fullmatch(prompt)
        for p in self.s["proposals"] if m else []:
            if p.get("n") == int(m[2]) and p["status"] in ("asked", "agreed"):
                p["status"] = "agreed" if m[1].lower() == "yes" else "asked"
                p["yes"] = self.trace(self.message(prompt, t))
        self.s["messages"] = sorted(self.s["messages"] + [self.message(prompt, t)], key=lambda m: m["t"])[-KEEP:]

    def message(self, text, t, **more):
        return dict(t=t, text=text[:CLIP], session=self.session, pid=self.pid, **more)

    def listen(self):
        """Grok Build tells hooks nothing about a message that the user sends while the agent works. Take it from the session record. False if it may be incomplete."""
        if os.path.basename(self.transcript) != "updates.jsonl":
            return True
        if self.child or not os.path.isfile(self.transcript):
            return False
        whole, marks, found = True, self.s.setdefault("heard", {"": self.s.get("seen", 0)}), []       # how far each session was read
        seen = marks.get(self.session, marks.get("", 0))
        with open(self.transcript, encoding="utf-8", errors="replace") as f:        # an error here holds the change
            for line in f:
                if time.time() > START + LIMIT:
                    raise TimeoutError("no time left")
                if '"interjection"' in line and '"user_message_chunk"' in line:
                    try:
                        e = json.loads(line)
                        u = e["params"]["update"]
                        if u["sessionUpdate"] == "user_message_chunk" and u["_meta"]["interjection"] is True and e["timestamp"] * 10**6 >= seen - 10**6:
                            us = int(e.get("timestamp_us") or e["timestamp"] * 10**6)
                            text = u["content"]["_meta"]["displayText"].strip()
                            if us > seen and text:
                                found.append((us, text))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        whole = False
        for us, text in sorted(found):
            marks.pop(self.session, None)
            marks[self.session] = us
            while len(marks) > SESSIONS:        # a forgotten session is not read again from the start
                old = next(k for k in marks if k)
                marks[""] = max(marks.get("", 0), marks.pop(old))
            self.s["seen"] = max(self.s.get("seen", 0), us)        # read by versions before 0.4.2
            if read(self.goal) is not None or self.s["proposals"]:        # keep nothing before a goal exists
                self.heard(text, us / 10**6)
        return whole

    def agreed(self, p, heard):
        """May this yes, given in the chat, let the edit through? True, False, or None if it cannot be told whether the user took it back."""
        gone = self.removed(p.get("yes") or {}, min(time.time() + YES_TIME, START + LIMIT))
        return False if gone else True if gone is False and heard else None

    def pre(self):
        if not isinstance(self.input, dict):
            raise TypeError("tool input")
        if self.shell:
            return self.pre_shell()
        if self.tool == CHOICE and self.input.get("answers"):      # answers that the agent wrote itself are not the user's
            self.s["skip"] = (self.s.get("skip", []) + [self.id])[-20:]
        if self.tool not in EDIT:
            return None
        cur = read(self.goal)
        if self.tool == "apply_patch":
            hist, gone, goal, new = patch(self.given("command", "input"), self.kind, lambda: cur)
            which = "history" if hist else "goal" if goal else ""
            if gone and not hist:
                return "deny", f"{GOAL} cannot be moved or deleted by the agent. Ask the user to do it by hand."
        else:
            which = self.kind(self.given("file_path", "path"))
            new = self.after_edit(cur) if which == "goal" else None
        if not which:
            return None
        if which == "history":
            return "deny", f"{HISTORY} is written by Spiral Gate only. Leave it unchanged."
        new = new and new.lstrip("\ufeff")
        last = self.s["goal"]
        self.reconcile()
        heard = self.listen()
        if new is None:
            return "deny", f"The old text is not in {GOAL}. Read the file again before you edit it."
        had = set(lines(cur))
        if any(len(x) > 300 for x in lines(new) if x not in had):
            return "deny", f"A line for {GOAL} is longer than 300 characters. Split it, so that the user can see all of it in the question."
        if too_long(cur) or too_long(new):
            return "deny", f"{GOAL} is longer than Spiral Gate can check ({MAX_LINES} lines). Ask the user to shorten it or to edit it by hand."
        rem, add = changed(cur, new)
        a, b = indents(cur), indents(new)
        if any(a[x] != b[x] for x in a if x in b):
            return "deny", f"This edit changes the indentation of a line that stays in {GOAL}, and so perhaps its meaning. Keep the indentation, or ask the user to change it by hand."
        if not rem and not add:
            return None
        self.new, self.key = new, key_of(cur, new)
        for p in [p for p in self.s["proposals"] if p["status"] == "agreed" and p.get("key") == self.key]:
            yes = self.agreed(p, heard)
            if yes is False:
                p["status"] = "asked"        # the user took the yes back with /rewind
            elif yes is None:
                self.s["proposals"].remove(p)
                self.doubt = f"Your earlier yes{' goal ' + str(p['n']) if p.get('n') else ''} is not used, because the session record did not show in time whether you had taken it back. "
            else:
                p.update(status="using", id=self.id, turn=self.s["turn"], t=self.now, session=self.session)       # agreed in the chat; confirmed when it takes effect
                return None
        if self.mode == "plan":
            return "deny", (f"{GOAL} was not changed: in plan mode a new goal is not confirmed. "
                            "Continue with the present goal, and tell the user at the end what you would change and why.")
        return self.judge(rem, add) if cur is not None else self.first(add, last)

    def first(self, add, last):
        if any(p["status"] == "asked" and p["add"] == add and not p["rem"] for p in self.s["proposals"]):
            return "deny", f"This text for {GOAL} was put to the user, and the user did not approve it (a no, or nobody there to answer). Ask what should be different."
        self.propose([], add, "asked")
        gone = f" {GOAL} existed before and was deleted; it said: {'; '.join(map(quote, lines(last)))}." if last else ""
        return self.question(self.doubt + f"First {GOAL}. Approve only if every line is what you want: " + "; ".join(quote(x) for x in add if x.lower() != "# goal") + "." + gone)

    def judge(self, rem, add):
        key = (norm(rem), norm(add))
        ratio = lambda x, y: difflib.SequenceMatcher(None, x.split(), y.split(), autojunk=False).ratio()
        exact = near = None
        for p in self.s["proposals"]:
            if p["status"] == "held" and (not p.get("session") or p["session"] != self.session or self.removed(dict(p, text=""))):
                continue        # the agent told nobody in this conversation about it
            k = (norm(p["rem"]), norm(p["add"]))
            if (p["rem"], p["add"]) == (rem, add) or (k == key and any(k)):
                exact = p
            elif ratio(" | ".join(k), " | ".join(key)) >= SAME:
                near = p
        old = exact or near
        refused = old is not None and old["status"] == "asked"      # asked earlier and never carried out
        after = old["t"] if refused else 0
        moved = [x for x in rem if x in add]
        cut = {x: self.withdrawal(x) for x in add if x not in moved}        # the user agreed to take this out: what was said before that no longer speaks for it
        src = {x: self.find(x, max(after, w["t"] if w and w.get("agreed") else 0)) for x, w in cut.items()}
        gone = {x: self.find(x, max(after, self.s.get("since", {}).get(x, 0)), 0.5, False) for x in rem if x not in moved}
        found = any(src.values()) if src else any(gone.values())
        if refused and exact and not found:
            return "deny", (f"This change was put to the user on {self.when(old['t'])}, and the user did not approve it (a no, or nobody there to answer). {GOAL} stays as it is. "
                            "Do not propose it again unless the user brings it up.")
        # Going back: the user agreed to this very line in this very place before, and later to its removal.
        tried = [x for p in self.s["proposals"] if p["status"] in ("asked", "held") for x in p["add"]]
        back = {m["text"]: m["t"] for m in self.s.get("past", []) if m["text"] in src and not src[m["text"]] and m["text"] not in tried and m["place"] == place(m["text"], self.new)}
        if not self.doubt and not found and not (back and all(x in back or src[x] for x in src)) and (old is None or (not self.later(old) and (old["status"] == "held" or (refused and not exact)))):
            if old is None:
                self.propose(rem, add, "held")
            no = next(iter(self.against.values()), None)
            why = f"the user's latest message about it says otherwise ({quote(no['text'])})" if no else "this change is not in the user's messages"
            return "deny", (f"Held: {why}, so {GOAL} stays as it is. Go on with the present goal, "
                            "and tell the user in your reply what you would change and what it is based on. "
                            "If the user did ask for it, write the line in the user's own words. "
                            "If you propose it again in a later turn, the user is asked once.")
        said = lambda m, no: f"words match your {'answer to a question' if m['chosen'] else 'message'} of {self.when(m['t'])}{' in another session' if m['elsewhere'] else ''}{' (not checked whether you removed it with /rewind)' if m['unchecked'] else ''}" if m else no
        notes = {**{x: said(m, GONE) for x, m in gone.items()}, **{x: said(m, OWN) for x, m in src.items()}, **{x: f"you agreed to remove this line on {self.when(t)}; the file had it with your agreement until then" for x, t in back.items()}, **{x: "moved" for x in moved}}
        for x, w in cut.items():
            if w and x not in back and not src[x]:
                notes[x] += f"; you agreed to remove {'this line' if w['text'] == x else quote(w['text'])} on {self.when(w['t'])}" if w.get("agreed") else ""
            if w and not w.get("agreed"):
                notes[x] += f"; {'this line' if w['text'] == x else quote(w['text'])} was removed on {self.when(w['t'])} without a recorded agreement"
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
        say += [f"You {'chose' if c else 'wrote'}: {quote(x)}" for x, c in dict.fromkeys((m["text"][:200], m["chosen"]) for m in {**gone, **src}.values() if m)]
        say += list(dict.fromkeys(f"When it was removed, you wrote: {quote(w['said']['quote'])}" for x, w in cut.items() if w and w.get("said") and not src[x] and not self.removed(w["said"])))
        say += list(dict.fromkeys(f"On {self.when(m['t'])} you wrote: {quote(m['text'])}" for m in self.against.values()))
        say.append("After a no, it is not asked again unless you bring it up.")
        if exact:
            self.s["proposals"].remove(exact)
        self.propose(rem, add, "asked", notes, {x: dict(m["origin"], quote=m["text"][:200]) for x, m in gone.items() if m})
        return self.question(self.doubt + " ".join(say))

    def writes_ours(self, cmd):
        """Does a shell command write to one of our files in one of the usual ways?"""
        if len(cmd) > 200000 and re.search(NAME, cmd[200000:], re.I):
            return True        # too long to look at
        cmd = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?([^\n]*)\n.*?\n\s*\1(?=\s|$)", r"\2", cmd[:200000], flags=re.S)       # leave out text in heredocs
        segs = re.split(r"[;&\n]|(?<!>)\|", cmd[:20000])
        if re.search(NAME, cmd[20000:] + "\n".join(segs[400:]), re.I):
            return True        # too long to look at
        for seg in segs[:400]:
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
        cmd = self.given("command") if self.tool in SHELL else ""
        if read(self.goal) is None:
            self.s["absent"], self.s["running"] = True, (self.s.get("running", []) + [self.id])[-20:]
        else:
            self.reconcile()
        if self.tool not in SHELL:
            return None        # a tool of another server may work on another computer: watch, do not judge its text
        if "*** Begin Patch" in cmd and not (self.by_reply and re.match(r"\s*(?:apply_patch|applypatch)\s", cmd)):   # Codex reports a plain one again as apply_patch
            hist, _, goal, _ = patch(cmd, self.kind, lambda: "")
            if hist or goal:
                return "deny", f"Change {GOAL} with apply_patch by itself, without other commands around it. {HISTORY} is written by Spiral Gate only."
        if self.writes_ours(cmd):
            return "deny", (f"Change {GOAL} with the edit tool, not with a shell command, so that the user can see the change. "
                            f"{HISTORY} is written by Spiral Gate only.")

    def chosen(self):
        """What the user chose or typed in the client's question dialog counts as the user's words. The agent's question does not."""
        r = self.answer if isinstance(self.answer, dict) else {}
        if self.child or not self.id or self.id in self.s.get("skip", []) or read(self.goal) is None:
            return
        for x in (r.get("answers") or {}).values() if isinstance(r.get("answers"), dict) else []:
            if isinstance(x, str) and x.strip():
                self.s["messages"] = (self.s["messages"] + [self.message(x, self.now, chosen=True)])[-KEEP:]

    def post(self):
        if self.tool == CHOICE:
            return self.chosen()
        if self.shell:
            how = "while a command or a tool of another server ran (for example git or a script), not confirmed through the gate"
            cur = read(self.goal)
            if self.id in self.s.get("running", []):
                self.s["running"].remove(self.id)
            if self.s["goal"] is not None:
                ch = self.reconcile("changed " + how)
            elif self.s.get("absent") and cur is not None and self.pending(True, lines(cur)):
                self.s["absent"], ch = "wait", None        # perhaps the first goal, approved and not reported yet
            elif cur is None and self.s.get("running"):
                ch = None        # another command, perhaps of another session, still runs and may create the file
            elif self.s.pop("absent", False) and cur is not None:
                ch = ([], lines(cur)[:MAX_LINES])
                self.record("created " + how, *ch)
                self.s["goal"] = cur
            else:
                ch = None
            if ch:
                return "block", (f"{GOAL} changed while this command or tool ran, and the user has not confirmed the change. Removed: {ch[0]}. Added: {ch[1]}. "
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
            self.record("confirmed by you", p["rem"], p["add"], p["notes"], p.get("said"))     # the user approved this very call, and it took effect
            p["status"] = "done"
            mine = p["rem"] + p["add"]
            rem, add = changed(self.s["goal"], read(self.goal))
            others = [x for q in self.s["proposals"] if q is not p and q["status"] in ("asked", "agreed", "using") and self.open(q) for x in q["rem"] + q["add"]]
            waiting = [x for x in rem if x in others and x not in mine], [x for x in add if x in others and x not in mine]
            ch = [x for x in rem if x not in others + mine], [x for x in add if x not in others + mine]
            self.record("changed by an edit that the gate did not see beforehand", *ch)
            self.s["goal"] = "\n".join([x for x in lines(read(self.goal)) if x not in waiting[1]] + waiting[0]) if any(waiting) else read(self.goal)      # still to be explained
        else:
            ch = self.reconcile("changed by an edit that was not confirmed through the gate", wait=False)
        if p:
            self.s["proposals"].remove(p)      # carried out, or the tool failed: either way it is not a refusal
        if ch and any(ch):
            return "block", (f"{GOAL} also changed in a way that the user has not confirmed. Removed: {ch[0]}. Added: {ch[1]}. "
                             "Tell the user, and offer to restore the earlier text.")

    def failed(self):
        return self.post()

    # after the client has replaced the conversation by a summary
    def compacted(self):
        """Grok Build reads nothing from this event, so the goal goes along with the session's next edit or command."""
        if "GROK_HOOK_EVENT" in os.environ and not self.child:
            self.s["remind"] = (self.s.get("remind", []) + [self.session])[-20:]

    def session_start(self):
        text = self.reminder() if self.source == "compact" and not self.child else None
        return ("context", text) if text else None

    def due(self):
        """Grok Build: the text for a session that was summarized, once."""
        if self.child or self.session not in self.s.get("remind", []):
            return None
        self.s["remind"] = [x for x in self.s["remind"] if x != self.session]
        return self.reminder()

    def reminder(self):
        """The goal, which of its lines have a recorded agreement, and what the user did not approve."""
        self.reconcile(wait=False)
        goal, ok = read(self.goal), self.s.get("ok", [])
        if goal is None or not os.path.realpath(self.goal).startswith(os.path.join(self.root, "")):       # a link out of the project is not followed
            return None
        now = [x for x in lines(goal) if x.lower() != "# goal"]
        out = ["The conversation was summarized. The summary is not the goal: the goal is the file GOAL.md."]
        new = [x for x in now if x not in ok]
        help_ = 'If the file is right as it stands, the user can say so with the message "yes goal".'
        if now and len(new) == len(now):
            out.append(f"Read it before you go on. Spiral Gate has no recorded agreement of the user to any line in it. {help_}")
        elif len(goal) > REMIND:
            out.append("It is long. Read it before you go on.")
            if new:
                out.append(f"Lines with no recorded agreement of the user: {len(new)}. " + "; ".join(map(quote, new[:5])) + f". Ask the user before you rely on them. {help_}")
        else:
            mark = lambda x: x + "   [no recorded agreement]" if x.strip() in new else x
            out.append("It says:\n" + "\n".join(mark(x.rstrip()) for x in goal.splitlines() if x.strip()))
            if new:
                out.append("A line with no recorded agreement may come from the user's own hand, from another program, or from an older version of the plugin, or it was moved without the user. "
                           f"Ask the user before you rely on it. {help_}")
        gone = [x for x in ok if x not in lines(goal)]
        tell, self.s["told"] = [quote(x) for x in gone if x not in self.s.get("told", [])][:5], gone
        if tell:
            out.append("The user agreed to these lines earlier, and they are no longer in the file: " + "; ".join(tell) + ". Tell the user.")
        say = lambda p: "- " + "; ".join([f"add {quote(x)}" for x in p["add"]] + [f"remove {quote(x)}" for x in p["rem"]])[:600]
        for status, head in ((("agreed", "using"), "The user agreed to this change, and it is not made yet:"), (("asked",), "Asked, and not approved by the user (a no, or nobody there to answer):")):
            found = [say(p) for p in self.s["proposals"] if p["status"] in status and not took_effect(p, goal)][-5:]
            if found:
                out.append(head + "\n" + "\n".join(found))
        return "\n\n".join(out)


@contextlib.contextmanager
def locked(data):
    """One event at a time, in all sessions. The system frees the lock when its process ends, so none is left behind.

    If it cannot be taken in time, this raises an error: the program would end the hook after ten seconds and let the edit through."""
    f, end = open(os.path.join(data, "lock"), "a"), time.time() + WAIT
    with f:
        try:
            import fcntl
            take = lambda: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:        # Windows
            import msvcrt
            take = lambda: (f.seek(0), msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1))
        while True:
            try:
                take()
                break
            except OSError:
                if time.time() > end:
                    raise TimeoutError("another process holds the lock")
                time.sleep(0.02)
        yield


def tidy(data):
    """Removes copies of a state that a stopped process left behind. Only the holder of the lock writes one."""
    for x in os.scandir(data):
        if re.search(r"\.json\.\d+$", x.name):
            with contextlib.suppress(OSError):
                os.remove(x.path)


def concerns(raw, e):
    """Could this call touch our files? Asked only after an error, so a mention is enough."""
    name = NAME
    if not isinstance(e, dict) or re.search(name, raw.decode("utf-8", "replace") + json.dumps(e, ensure_ascii=False), re.I):
        return bool(isinstance(e, dict) or re.search(name.encode(), raw, re.I))
    i = e.get("toolInput", e.get("tool_input"))
    with contextlib.suppress(OSError, ValueError, TypeError):
        for x in (i.get("file_path"), i.get("path")) if isinstance(i, dict) else ():
            if isinstance(x, str) and re.fullmatch(name, os.path.basename(os.path.realpath(os.path.join(e.get("cwd") or "", os.path.expanduser(x)))), re.I):        # a link to them
                return True
    return False


def main():
    raw = sys.stdin.buffer.read()
    e = event = more = None
    try:
        e = json.loads(raw.decode("utf-8", "replace"))
        event = re.sub("[^a-z]", "", str(e.get("hook_event_name") or e.get("hookEventName")).lower())
        act = {"userpromptsubmit": Gate.user_prompt, "pretooluse": Gate.pre, "posttooluse": Gate.post, "posttoolusefailure": Gate.failed,
               "postcompact": Gate.compacted, "sessionstart": Gate.session_start}.get(event)
        if act is None and not (e.get("hook_event_name") or e.get("hookEventName")):
            event = None
            raise ValueError("no event name")
        if act is None:
            return
        data = os.environ.get("GROK_PLUGIN_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.expanduser("~/.spiral-gate")
        with contextlib.suppress(OSError):
            os.makedirs(data, mode=0o700, exist_ok=True)
        with locked(data):
            tidy(data)
            g = Gate(e, data)
            before = json.dumps(g.s)
            r = act(g)
            more = g.due() if event.startswith("posttooluse") else None
            if g.expired or json.dumps(g.s) != before:
                try:
                    g.save()
                except OSError:        # an answer that cannot be remembered must not let anything through
                    if event == "userpromptsubmit" or (event == "pretooluse" and not (r and r[0] == "deny")):
                        raise
    except Exception as x:       # hooks fail open, so an error here must not let an edit of the goal through
        try:
            ours = event in (None, "pretooluse") and concerns(raw, e)
        except Exception:
            ours = True
        said = (e.get("prompt") if isinstance(e, dict) else None) or ""
        if event == "userpromptsubmit" and isinstance(said, str) and (REPLY.fullmatch(said) or AS_IS.fullmatch(said)):        # a lost "no" would leave an earlier yes in force
            r = "block", "Spiral Gate could not store this reply. Send it again."
        elif ours:
            r, event = ("deny", f"Spiral Gate had an internal error ({type(x).__name__}), so this call that mentions {GOAL} was not allowed. Tell the user."), "pretooluse"
        else:
            return
    if r and event == "pretooluse":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": r[0], "permissionDecisionReason": r[1]}}))
    elif r and r[0] == "context":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": r[1]}}))
    elif r or more:
        out = {"decision": r[0], "reason": r[1]} if r else {}
        if more:
            out["hookSpecificOutput"] = {"hookEventName": "PostToolUse" if event == "posttooluse" else "PostToolUseFailure", "additionalContext": more}
        print(json.dumps(out))


if __name__ == "__main__":
    main()
