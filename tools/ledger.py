#!/usr/bin/env python3
"""Goal ledger: one page for several projects that shows when each goal changed, whose idea it was, and whether the user agreed.

  python3 ledger.py OUT PROJECT [PROJECT ...]    writes OUT/ledger.html, ledger.csv, and ledger.jsonl
  python3 ledger.py verify FILE [LAST_HASH]      checks an exported ledger.jsonl

Reads GOAL.md and GOAL.history.md in each project folder. Python 3.8+, standard library only. Opens no network connection.
"""
import csv
import hashlib
import html
import json
import os
import re
import sys

IDEA = {"words": "Words match a user message", "agent": "The agent's own proposal", "unmentioned": "Removal that the user did not mention",
        "moved": "Moved line", "stands": "Confirmed as it stood in the file", "back": "A line that you had agreed to before", "first": "First goal", "unknown": "Not recorded"}


def plain(text):
    return re.sub(r"^[-*+]\s+", "", text)


def kind(note):
    for start, name in (("words match your", "words"), ("not in your messages; the file had", "back"), ("you agreed to remove this line on", "back"), ("the agent's own proposal", "agent"), ("you did not mention", "unmentioned"), ("moved", "moved"), ("first goal", "first"), ("confirmed as the file stands", "stands")):
        if note.startswith(start):
            return name
    return "unknown"


def read(folder, name):
    """The text of a file in this folder, or None. A link that leads out of the folder is not followed."""
    root, path = os.path.realpath(folder), os.path.realpath(os.path.join(folder, name))
    if not path.startswith(os.path.join(root, "")) or not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def parse(text, name):
    """The entries, and the number of entries that this program cannot read."""
    rows, bad = [], 0
    for line in (text or "").splitlines():
        if not (line.startswith("<!-- spiral-gate {") and line.endswith("} -->")):
            continue
        try:
            e = json.loads(line[17:-4])
            new = [dict(project=name, time=str(e["time"]), change=c, text=x.strip(), idea=kind(n), under=n.partition("; under ")[2], agreed="yes" if e["agreed"] is True else "no", how=str(e["how"]))
                   for c, x, n in e["changes"] if c in ("added", "removed") and x.strip().lower() != "# goal"]
            for x in {x["text"] for x in new if x["change"] == "removed"} & {x["text"] for x in new if x["change"] == "added"}:
                for y in new:
                    y["idea"] = "moved" if y["text"] == x else y["idea"]
            rows += new
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            bad += 1
    old = sum(line.startswith("## ") for line in (text or "").splitlines()) - sum(line.startswith("<!-- spiral-gate {") for line in (text or "").splitlines())
    return rows, bad + max(old, 0)


def digest(before, row):
    return hashlib.sha256((before + json.dumps(row, sort_keys=True)).encode()).hexdigest()


def verify(path, last=None):
    """(is it all right, what to say)"""
    h = "0" * 64
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for n, line in enumerate(f, 1):
            try:
                row = json.loads(line)
                want = row.pop("hash")
                h = digest(h, row)
            except (ValueError, KeyError, AttributeError, TypeError, RecursionError):
                return False, f"line {n} cannot be read"
            if h != want:
                return False, f"line {n} was changed, or a line before it was removed"
    if last:
        return last == h, "unchanged" if last == h else "the last entry is not the expected one"
    return True, "consistent, but without the last hash a removed end or a rewritten file cannot be seen"


def page(projects):
    e = html.escape
    rows = [r for p in projects for r in p["rows"]]
    marked = sum(len(p["open"]) for p in projects)
    cards = [(len(projects), "projects"), (sum(r["agreed"] == "yes" for r in rows), "changed lines that the user agreed to"),
             (sum(r["agreed"] == "yes" and r["idea"] == "agent" for r in rows), "of these were the agent's own proposal"),
             (sum(r["agreed"] == "no" for r in rows), "changed lines without a recorded agreement"), (marked, "goal lines now without a recorded agreement")]
    out = ["<h1>Goal ledger</h1><p>When each goal changed, whose idea it was, and whether the user agreed.</p><div class=cs>"
           + "".join(f"<div class=c><b>{n}</b>{e(t)}</div>" for n, t in cards) + "</div>"]
    first = [f"<p class=w><b>{e(r['project'])}</b>, {e(r['time'])}: {r['change']} \u201c{e(plain(r['text'])[:300])}\u201d<br><small>{e(r['how'])}</small></p>" for r in rows if r["agreed"] == "no"]
    if first:
        out.append("<h2>Changes without a recorded agreement</h2>" + "".join(first[-50:]) + (f"<p>{len(first) - 50} earlier ones are only in the tables.</p>" if len(first) > 50 else ""))
    for p in projects:
        out.append(f"<h2>{e(p['name'])}</h2>" + "".join(f"<p class=w>{e(x)}</p>" for x in p["notes"]))
        if p["goal"] is not None:
            shown = [e(x) + ("   <i>[no recorded agreement]</i>" if x.strip() in p["open"] else "") for x in p["goal"].splitlines()[:1000]]
            out.append("<p><b>GOAL.md now</b></p><pre>" + "\n".join(shown) + "</pre>")
        if p["rows"]:
            out.append("<table><tr><th>When<th>Change<th>Whose idea<th>Agreed</tr>" + "".join(
                f"<tr{' class=n' if r['agreed'] == 'no' else ''}><td>{e(r['time'])}<td>{'+' if r['change'] == 'added' else '&minus;'} {e(plain(r['text']))}"
                + (f"<br><small>under {e(r['under'])}</small>" if r["under"] else "") + f"<td>{e(IDEA[r['idea']])}<td>{'Yes' if r['agreed'] == 'yes' else '<b>No</b>'}</tr>" for r in p["rows"]) + "</table>")
    css = ("body{font:16px/1.5 system-ui,sans-serif;max-width:920px;margin:32px auto;padding:0 16px;color:#1f2328}h1{margin:0}h2{margin-top:36px}td,pre,p{overflow-wrap:anywhere;white-space:pre-wrap}"
           ".cs{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:20px 0}.c{border:1px solid #d0d7de;border-radius:8px;padding:14px}.c b{font-size:30px;display:block}"
           ".w{border-left:4px solid #cf222e;background:#fff5f5;padding:10px 14px}pre{background:#f6f8fa;padding:14px;border-radius:8px;font:14px/1.6 ui-monospace,monospace}pre i{color:#b35900}"
           "table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:8px;border-bottom:1px solid #d0d7de;vertical-align:top}.n{background:#fff5f5}")
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><meta http-equiv=Content-Security-Policy content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<title>Goal ledger</title><style>{css}</style>{''.join(out)}<p><small>Made from GOAL.history.md. That file can be edited, so this page is a record and not proof. Times are local. "
            "Names are not recorded: \u201cthe user\u201d is whoever sat at the computer. A change made by hand has no recorded agreement, because the gate does not know who made it.</small></p></html>")


def load(folder, name):
    goal, history = read(folder, "GOAL.md"), read(folder, "GOAL.history.md")
    rows, bad = parse(history, name)
    ok = set()
    for r in rows:
        if r["agreed"] == "yes":
            (ok.add if r["change"] == "added" else ok.discard)(r["text"])
        elif r["idea"] == "moved":
            ok.discard(r["text"])
    now = [x.strip() for x in (goal or "").splitlines() if x.strip("#*-+ \t")]
    notes = [] if goal is not None else ["No GOAL.md in this folder."]
    if history is None:
        notes.append("No history found, so nothing can be said about earlier changes.")
    if bad:
        notes.append(f"{bad} entries could not be read or were written before version 0.3.0. They are not listed.")
    return dict(name=name, goal=goal, rows=rows, open={x for x in now if x not in ok and x.lower() != "# goal"}, notes=notes)


def main(argv):
    if len(argv) >= 2 and argv[0] == "verify":
        try:
            good, say = verify(*argv[1:3])
        except OSError as x:
            good, say = False, f"cannot read the file: {x.strerror}"
        print(say)
        return 0 if good else 1
    if len(argv) < 2:
        print(__doc__)
        return 2
    out, folders = argv[0], list(dict.fromkeys(os.path.realpath(f) for f in argv[1:]))
    missing = [f for f in folders if not os.path.isdir(f)]
    if missing:
        print("No such folder:", ", ".join(missing))
        return 2
    short = [os.path.basename(f) or f for f in folders]
    projects = [load(f, f if short.count(n) > 1 else n) for f, n in zip(folders, short)]
    rows, h = [r for p in projects for r in p["rows"]], "0" * 64
    for r in rows:
        h = digest(h, r)
        r["hash"] = h
    os.makedirs(out, exist_ok=True)
    at = lambda n: os.path.join(out, "ledger." + n)
    with open(at("html"), "w", encoding="utf-8", errors="replace") as f:
        f.write(page(projects))
    with open(at("jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    safe = lambda v: "'" + v if v.strip()[:1] in tuple("=+-@\uff1d\uff0b\uff0d\uff20") or v[:1] in ("\t", "\r") else v       # a spreadsheet must not run a cell as a formula
    with open(at("csv"), "w", newline="", encoding="utf-8-sig", errors="replace") as f:
        w = csv.DictWriter(f, ["project", "time", "change", "text", "under", "idea", "agreed", "how", "hash"])
        w.writeheader()
        w.writerows({k: safe(v) for k, v in r.items()} for r in rows)
    print(f"{len(rows)} changed lines in {len(projects)} project(s). Open {at('html')}")
    print("Last hash, to keep somewhere else:", h if rows else "none")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
