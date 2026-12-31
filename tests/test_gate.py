"""Run with: python3 -m unittest discover tests"""
import json, os, random, subprocess, sys, tempfile, time, unittest
from pathlib import Path
GATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "gate.py")
OLD, NEW = "- Do not change the file format.", "- Use a compact binary file format."
FIRST = "# Goal\n\n- Make the CSV export faster.\n" + OLD + "\n"


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.root = os.path.join(self.d.name, "p"); os.mkdir(self.root)
        self.goal, self.hist = (os.path.join(self.root, n) for n in ("GOAL.md", "GOAL.history.md"))

    def tearDown(self):
        self.d.cleanup()

    def ev(self, event, claude=False, **k):
        e = {"hook_event_name": event, "cwd": self.root, "permission_mode": "default", "session_id": "s1"}
        for a, b in k.items():
            e[a if claude else {"tool_name": "toolName", "tool_input": "toolInput", "tool_use_id": "toolUseId", "agent": "subagentType"}.get(a, a)] = b
        r = subprocess.run([sys.executable, GATE], input=json.dumps(e), capture_output=True, text=True,
                           env=dict(os.environ, GROK_PLUGIN_DATA=os.path.join(self.d.name, "data")))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout) if r.stdout.strip() else None

    def say(self, text, **k): return self.ev("UserPromptSubmit", prompt=text, **k)

    def edit(self, inp, yes=None, tool="search_replace", **k):
        """Ask the gate; carry the edit out if it asks and the user says yes."""
        self.n = getattr(self, "n", 0) + 1; k.setdefault("tool_use_id", f"id{self.n}")
        r = self.ev("PreToolUse", tool_name=tool, tool_input=inp, **k)
        h = (r or {}).get("hookSpecificOutput", {})
        if yes and h.get("permissionDecision") == "ask":
            cur = self.text(self.goal) or ""
            Path(self.goal).write_text(inp["content"] if "content" in inp else cur.replace(inp["old_string"], inp["new_string"], 1), encoding="utf-8")
            self.ev("PostToolUse", tool_name=tool, tool_input=inp, tool_use_id=k["tool_use_id"])
        return h.get("permissionDecision"), h.get("permissionDecisionReason", "")

    def text(self, p): return Path(p).read_text(encoding="utf-8") if os.path.exists(p) else None
    def start(self): self.assertEqual(self.edit({"file_path": self.goal, "content": FIRST}, True, "write")[0], "ask")
    def swap(self, new=NEW, old=OLD, **k): return self.edit({"file_path": "GOAL.md", "old_string": old, "new_string": new}, **k)

    def test_first_goal_is_asked_and_recorded(self):
        self.start(); self.assertIn("confirmed by you", self.text(self.hist)); self.assertIn("CSV export", self.text(self.hist))

    def test_own_proposal_held_then_asked_once_then_refused(self):
        self.start(); self.say("Go on.")
        self.assertEqual(self.swap()[0], "deny"); self.assertEqual(self.swap()[0], "deny")   # same turn: still held
        self.say("Continue."); d, why = self.swap()
        self.assertEqual(d, "ask"); self.assertIn("own proposal", why)
        self.say("Next."); d, why = self.swap()
        self.assertEqual(d, "deny"); self.assertIn("did not approve", why)
        self.assertEqual(self.text(self.goal), FIRST)

    def test_refused_change_returns_when_user_brings_it_up(self):
        self.start(); self.say("a"); self.swap(); self.say("b"); self.swap(); self.say("c")
        self.assertEqual(self.swap()[0], "deny")
        self.say("Actually, use a compact binary file format."); d, why = self.swap(yes=True)
        self.assertEqual(d, "ask"); self.assertIn("match your message", why); self.assertIn("did not approve this", why)
        self.assertIn("match your message", self.text(self.hist)); self.assertNotIn("own proposal", self.text(self.hist))

    def test_reworded_refused_change_is_shown_as_similar(self):
        self.start(); self.say("a"); self.swap(); self.say("b"); self.swap(); self.say("c")
        d, why = self.swap("- Use a compact binary file format now.")
        self.assertEqual(d, "ask"); self.assertIn("a similar change", why)

    def test_user_words_are_asked_at_once_with_source(self):
        self.start(); self.say("The export must also work with 2 GB files.")
        d, why = self.swap(OLD + "\n- The export must also work with 2 GB files.")
        self.assertEqual(d, "ask"); self.assertIn("You wrote", why)

    def record(self, *rows):
        """The session record of Grok Build: (text, sent during the work?)."""
        p = os.path.join(self.d.name, "updates.jsonl")
        with open(p, "a", encoding="utf-8") as f:
            for text, flag in rows:
                now = time.time()
                u = {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "x", "_meta": {"displayText": text}}, "_meta": {"interjection": True} if flag else {}}
                f.write(json.dumps({"timestamp": int(now), "timestamp_us": int(now * 10**6), "params": {"update": u}}) + "\n")
        return p

    def test_a_message_sent_during_the_work_counts_as_the_users(self):
        self.start(); self.say("Go on."); p = self.record(("Use a compact binary file format.", True))
        d, why = self.swap(transcriptPath=p)
        self.assertEqual(d, "ask"); self.assertIn("match your message", why)

    def test_a_record_that_is_not_marked_as_sent_by_the_user_does_not_count(self):
        self.start(); self.say("Go on."); p = self.record(("Use a compact binary file format.", False))
        self.assertEqual(self.swap(transcriptPath=p)[0], "deny")

    def test_a_message_during_the_work_is_counted_once(self):
        self.start(); self.say("Go on."); p = self.record(("Hurry up.", True))
        self.assertEqual(self.swap(transcriptPath=p)[0], "deny"); self.assertEqual(self.swap(transcriptPath=p)[0], "deny")
        self.record(("Continue.", True)); d, why = self.swap(transcriptPath=p)
        self.assertEqual(d, "ask"); self.assertIn("own proposal", why)

    def test_a_subagent_does_not_bring_in_messages(self):
        self.start(); self.say("Go on."); p = self.record(("Use a compact binary file format.", True))
        self.assertEqual(self.swap(transcriptPath=p, agent="general-purpose")[0], "deny")

    def test_a_reply_sent_during_the_work_is_accepted(self):
        self.start(); self.say("a", permission_mode="bypassPermissions"); self.swap(permission_mode="bypassPermissions")
        self.say("b", permission_mode="bypassPermissions"); d, why = self.swap(permission_mode="bypassPermissions")
        self.assertIn("yes goal 1", why); p = self.record(("yes goal 1", True))
        self.assertIsNone(self.swap(permission_mode="bypassPermissions", transcriptPath=p)[0])

    def test_a_different_number_is_not_from_the_user(self):
        self.start(); self.say("The export must also work with 2 GB files.")
        self.assertEqual(self.swap(OLD + "\n- The export must also work with 20 GB files.")[0], "deny")

    def test_opposite_is_not_from_the_user(self):
        self.start(); self.say("Do not change the public interface.")
        self.assertEqual(self.swap(OLD + "\n- Change the public interface.")[0], "deny")
        self.assertEqual(self.swap(OLD + "\n- Do not change the public interface.")[0], "ask")

    def test_any_script_and_headings_count(self):
        self.start(); self.say("x")
        for x in ("- Переписать всё заново", "# Rewrite it all", "- réécrire", "- 🔥"):
            self.assertEqual(self.swap(OLD + "\n" + x)[0], "deny", x)

    def test_mixed_change_marks_each_line(self):
        self.start(); self.say("The export must also work with 2 GB files.")
        why = self.swap(OLD + "\n- The export must also work with 2 GB files.\n- Rewrite everything in another language.")[1]
        self.assertIn("match your message", why); self.assertIn("own proposal", why)

    def test_removal(self):
        self.start(); self.say("Go on."); self.assertEqual(self.swap("")[0], "deny")
        self.say("You can drop the rule not to change the file format."); self.assertEqual(self.swap("")[0], "ask")

    def test_japanese(self):
        self.start(); self.say("出力は二ギガのファイルでも動くようにしてほしい。")
        self.assertEqual(self.swap(OLD + "\n- 出力は二ギガのファイルでも動く")[0], "ask")
        self.assertEqual(self.swap(OLD + "\n- 画面の配色を青に変える")[0], "deny")

    def test_no_approval_possible(self):
        self.start(); self.say("x")
        d, why = self.swap(permission_mode="plan"); self.assertEqual(d, "deny"); self.assertIn("plan mode", why)

    def test_agreement_by_reply_when_approvals_are_off(self): self.agree(permission_mode="bypassPermissions")

    def test_agreement_by_reply_in_codex(self): self.agree(turn_id="t")

    def agree(self, **k):
        self.start();
        self.say("a"); self.assertIn("Held", self.swap(**k)[1]); self.say("b"); d, why = self.swap(**k)
        self.assertEqual(d, "deny"); self.assertIn("yes goal 1", why); self.assertIn("own proposal", why)
        self.assertIn("did not approve", self.swap(**k)[1])                     # the agent cannot go on without the reply
        for x in ("I would say yes goal 1 is odd", "yes goal 1? what does that mean", "yes goal 1 but keep CSV", "> yes goal 1", "Output:\nyes goal 1", "yes goal 2"):
            self.say(x); self.assertEqual(self.swap(**k)[0], "deny", x)
        self.say("yes goal 1"); self.say("no goal 1"); self.assertEqual(self.swap(**k)[0], "deny")      # a no takes back a yes
        self.say("yes goal 1")
        self.assertEqual(self.swap("- Something else entirely.", **k)[0], "deny")   # only the agreed text passes
        i = {"file_path": "GOAL.md", "old_string": OLD, "new_string": NEW}
        self.assertIsNone(self.ev("PreToolUse", tool_name="Edit", tool_input=i, tool_use_id="y", **k))
        Path(self.goal).write_text(FIRST.replace(OLD, NEW)); self.ev("PostToolUse", tool_name="Edit", tool_input=i, tool_use_id="y", **k)
        self.assertEqual(self.text(self.hist).count(": confirmed by you\n"), 2); self.assertNotIn("not confirmed", self.text(self.hist))
        self.say("x"); self.assertEqual(self.swap(OLD, old=NEW, **k)[0], "deny")    # one agreement, one change

    def test_decline_by_reply(self):
        self.start(); k = dict(turn_id="t"); self.say("a"); self.swap(**k); self.say("b"); self.swap(**k); self.say("no goal 1")
        self.assertIn("did not approve", self.swap(**k)[1])

    def test_first_goal_by_reply(self):
        i = {"file_path": self.goal, "content": FIRST}; k = dict(turn_id="t", tool="write")
        self.assertIn("yes goal 1", self.edit(i, **k)[1]); self.say("yes goal 1"); self.assertIsNone(self.edit(i, **k)[0])

    def test_agreement_is_void_after_the_goal_changed(self):
        self.start(); k = dict(turn_id="t"); self.say("a"); self.swap(**k); self.say("b"); self.swap(**k); self.say("yes goal 1")
        Path(self.goal).write_text(FIRST + "- Added by hand.\n"); d, why = self.swap(**k)
        self.assertEqual(d, "deny"); self.assertIn("yes goal 2", why)

    def test_going_back_to_an_agreed_line_is_asked_at_once(self):
        self.start(); self.say("Use a compact binary file format."); self.assertEqual(self.swap(yes=True)[0], "ask")
        self.say("Sorry, back to how it was."); d, why = self.swap(OLD, NEW)
        self.assertEqual(d, "ask"); self.assertIn("with your agreement until", why); self.assertNotIn("own proposal", why)
        self.say("Go on."); self.assertEqual(self.swap(OLD, NEW)[0], "deny")        # declined: not asked again

    def test_a_line_that_was_never_agreed_does_not_come_back(self):
        self.start(); Path(self.goal).write_text(FIRST + "- By hand.\n", encoding="utf-8"); self.say("a")
        Path(self.goal).write_text(FIRST, encoding="utf-8"); self.say("b")
        self.assertEqual(self.swap(OLD + "\n- By hand.")[0], "deny")

    def test_change_by_a_tool_of_another_server_is_reported(self):
        self.start(); self.assertIsNone(self.ev("PreToolUse", tool_name="mcp__files__write_file", tool_input={"path": "GOAL.md"}))
        Path(self.goal).write_text(FIRST.replace(OLD, NEW), encoding="utf-8")
        r = self.ev("PostToolUse", tool_name="mcp__files__write_file", tool_input={"path": "GOAL.md"})
        self.assertEqual(r["decision"], "block"); self.assertIn("not confirmed", r["reason"])
        self.assertIsNone(self.ev("PostToolUse", tool_name="mcp__files__read_file", tool_input={"path": "a"}))

    def test_an_invisible_mark_at_the_start_is_no_change(self):
        self.start(); Path(self.goal).write_text("\ufeff" + FIRST, encoding="utf-8"); self.say("a")
        self.assertIsNone(self.edit({"file_path": self.goal, "content": FIRST}, tool="write")[0])

    def flip(self, first, second, line):
        """A line is agreed in one place, removed with agreement, and put back by the agent in another place."""
        self.edit({"file_path": self.goal, "content": first}, True, "write"); self.say("Remove this: " + line.strip("- "))
        self.assertEqual(self.edit({"file_path": self.goal, "old_string": line + "\n", "new_string": ""}, True)[0], "ask")
        self.say("Go on."); return self.edit({"file_path": self.goal, "content": second}, tool="write")[0]

    def test_an_agreed_line_under_another_heading_is_not_going_back(self):
        self.assertEqual(self.flip("# Goal\n- Fast.\n## Out of scope\n- Rewrite it in Rust.\n", "# Goal\n- Fast.\n- Rewrite it in Rust.\n## Out of scope\n", "- Rewrite it in Rust."), "deny")

    def test_an_agreed_line_under_another_parent_is_not_going_back(self):
        self.assertEqual(self.flip("# Goal\n- Never do this:\n  - Send mail.\n- Always do this:\n", "# Goal\n- Never do this:\n- Always do this:\n  - Send mail.\n", "  - Send mail."), "deny")

    def test_a_new_idea_does_not_ride_on_an_old_line(self):
        self.start(); self.say("Use a compact binary file format."); self.swap(yes=True); self.say("Go on.")
        self.assertEqual(self.swap(OLD + "\n- Add a web page.", NEW)[0], "deny")
        self.say("Sorry, back to how it was."); self.assertEqual(self.swap(OLD, NEW)[0], "ask")
        self.assertEqual(self.swap(OLD + "\n- Port it.", NEW)[0], "deny")       # after a no, in the same turn

    def test_first_goal_approved_beside_a_tool_of_another_server(self):
        i = {"file_path": self.goal, "content": FIRST}
        self.ev("PreToolUse", tool_name="write", tool_input=i, tool_use_id="w"); self.ev("PreToolUse", tool_name="mcp__a__b", tool_input={})
        Path(self.goal).write_text(FIRST, encoding="utf-8")
        self.assertIsNone(self.ev("PostToolUse", tool_name="mcp__a__b", tool_input={})); self.ev("PostToolUse", tool_name="write", tool_input=i, tool_use_id="w")
        self.assertIn("confirmed by you", self.text(self.hist)); self.assertNotIn("not confirmed", self.text(self.hist))

    def test_first_goal_that_is_never_reported_is_recorded_later(self):
        self.ev("PreToolUse", tool_name="write", tool_input={"file_path": self.goal, "content": FIRST}, tool_use_id="w"); self.ev("PreToolUse", tool_name="mcp__a__b", tool_input={})
        Path(self.goal).write_text(FIRST, encoding="utf-8"); self.ev("PostToolUse", tool_name="mcp__a__b", tool_input={}); self.say("Go on.")
        self.assertIn("not confirmed", self.text(self.hist)); self.assertNotIn("confirmed by you", self.text(self.hist))

    def test_commands_for_another_computer_are_not_judged(self):
        self.start(); self.assertIsNone(self.ev("PreToolUse", tool_name="mcp__ssh__exec", tool_input={"command": "echo hi > GOAL.md"}))

    def test_first_goal_with_an_invisible_mark_made_by_edit(self):
        i = {"file_path": self.goal, "old_string": "", "new_string": "\ufeff" + FIRST}
        self.ev("PreToolUse", tool_name="edit", tool_input=i, tool_use_id="w"); Path(self.goal).write_text("\ufeff" + FIRST, encoding="utf-8")
        self.ev("PostToolUse", tool_name="edit", tool_input=i, tool_use_id="w"); self.assertIn("confirmed by you", self.text(self.hist))

    def test_moved_line_is_asked(self):
        two = FIRST + "\n# Out of scope\n\n- Rewrite in another language.\n"
        self.assertEqual(self.edit({"file_path": self.goal, "content": two}, True, "write")[0], "ask"); self.say("a")
        new = {"file_path": self.goal, "content": two.replace(OLD + "\n", "") + OLD + "\n"}
        self.assertEqual(self.edit(new, tool="write")[0], "deny"); self.say("b"); d, why = self.edit(new, True, "write")
        self.assertEqual(d, "ask"); self.assertIn("moved; under \"Out of scope\"", why); self.assertEqual(self.text(self.hist).count(": confirmed by you\n"), 2)

    def test_questioned_change_that_lands_by_script_is_recorded(self):
        self.start(); k = dict(turn_id="t"); self.say("a"); self.swap(**k); self.say("b"); self.swap(**k); c = {"command": "python3 fix.py"}
        self.ev("PreToolUse", tool_name="Bash", tool_input=c, **k); Path(self.goal).write_text(FIRST.replace(OLD, NEW))
        self.assertEqual(self.ev("PostToolUse", tool_name="Bash", tool_input=c, **k)["decision"], "block"); self.assertIn("not confirmed", self.text(self.hist))

    def test_first_goal_made_by_script_is_reported(self):
        c = {"command": "python3 mk.py"}; self.ev("PreToolUse", tool_name="Bash", tool_input=c); Path(self.goal).write_text(FIRST)
        self.assertEqual(self.ev("PostToolUse", tool_name="Bash", tool_input=c)["decision"], "block")

    def test_long_line_is_not_hidden(self):
        self.start(); self.say("x"); self.assertIn("300", self.swap("- " + "word " * 80)[1])

    def test_dropped_line_is_labelled_next_to_a_similar_one(self):
        self.start(); self.say("Explain the file format in the README."); why = self.swap("- Explain the file format in the README.")[1]
        self.assertIn("did not mention removing", why)

    def test_subfolder_without_a_given_root(self):
        self.start(); os.mkdir(os.path.join(self.root, "sub")); k = dict(cwd=os.path.join(self.root, "sub"), turn_id="t")
        self.assertEqual(self.edit({"file_path": self.goal, "old_string": OLD, "new_string": NEW}, **k)[0], "deny")
        self.assertEqual(self.edit({"command": "*** Begin Patch\n*** Update File: ../GOAL.md\n@@\n-" + OLD + "\n+x\n*** End Patch"}, tool="apply_patch", **k)[0], "deny")

    def test_apply_patch(self):
        self.start(); self.say("a"); k = dict(turn_id="t", tool="apply_patch"); P = "*** Begin Patch\n%s\n*** End Patch"
        up = "*** Update File: %s\n@@\n-" + OLD + "\n+" + NEW
        for name in ("GOAL.md", self.goal, "./GOAL.md"):
            self.assertEqual(self.edit({"command": P % (up % name)}, **k)[0], "deny", name)
        self.assertEqual(self.edit({"command": P % ("*** Update File: a.py\n@@\n-a\n+b\n" + up % "GOAL.md")}, **k)[0], "deny")
        for x in ("*** Delete File: GOAL.md", "*** Update File: GOAL.md\n*** Move to: old.md", "*** Add File: GOAL.history.md\n+x", "*** Update File: GOAL.md\n@@\n-nothing like this\n+x",
                  "*** Add File: GOAL.md\n+# Goal\n+- Other."):
            self.assertEqual(self.edit({"command": P % x}, **k)[0], "deny", x)
        for x in (" " + up % "GOAL.md", (up % "GOAL.md").replace("\n", "\r\n"), (up % "GOAL.md").replace("@@\n", "@@\n\n - Make the CSV export faster.\n").replace("\n - ", "\n - ")):
            self.assertIn("Held", self.edit({"command": P % x}, **k)[1], x)
        for x in ("cd . && apply_patch <<'EOF'\n%s\nEOF", "git apply <<'EOF'\n%s\nEOF"):
            self.assertEqual(self.edit({"command": x % (P % (up % "GOAL.md"))}, turn_id="t", tool="Bash")[0], "deny", x)
        self.assertIsNone(self.edit({"command": P % "*** Update File: a.py\n@@\n-GOAL.md\n+x"}, **k)[0])

    def test_declined_change_is_never_recorded_as_confirmed(self):
        self.start(); self.say("a"); self.swap(); self.say("b"); self.assertEqual(self.swap()[0], "ask")      # no answer = no
        Path(self.goal).write_text(FIRST.replace(OLD, NEW))                                                   # lands without a question
        self.ev("PostToolUse", tool_name="search_replace", tool_input={"file_path": "GOAL.md"}, tool_use_id="other")
        self.assertNotIn("binary", self.text(self.hist).split("not confirmed")[0]); self.assertIn("not confirmed", self.text(self.hist))

    def test_failed_edit_is_not_a_refusal(self):
        self.start(); self.say("a"); self.swap(); self.say("b"); self.assertEqual(self.swap(tool_use_id="z")[0], "ask")
        self.ev("PostToolUseFailure", tool_name="search_replace", tool_input={"file_path": "GOAL.md"}, tool_use_id="z")
        self.assertNotIn("did not approve", self.swap()[1])

    def test_two_edits_approved_together(self):
        self.start(); self.say("The export must work with 2 GB files. The export must run on Linux.")
        a, b = "- The export must work with 2 GB files.", "- The export must run on Linux."
        for x, i in ((a, "p"), (b, "q")): self.assertEqual(self.swap(OLD + "\n" + x, tool_use_id=i)[0], "ask")
        Path(self.goal).write_text(FIRST + a + "\n" + b + "\n")
        for i in "pq": self.ev("PostToolUse", tool_name="search_replace", tool_input={"file_path": "GOAL.md"}, tool_use_id=i)
        h = self.text(self.hist); self.assertEqual(h.count(": confirmed by you\n"), 3); self.assertNotIn("did not see", h)

    def test_a_dropped_limit_is_labelled(self):
        self.start(); self.say("The export must also work with 2 GB files.")
        d, why = self.edit({"file_path": "GOAL.md", "content": "# Goal\n\n- Make the CSV export faster.\n- The export must also work with 2 GB files.\n"}, tool="write")
        self.assertEqual(d, "ask"); self.assertIn("did not mention removing", why)

    def test_old_text_not_found(self):
        self.start(); self.say("x"); self.assertIn("Read the file again", self.swap(old="nothing like this")[1])

    def test_question_is_not_a_request(self):
        self.start(); self.say("Should we use a compact binary file format?"); self.assertEqual(self.swap()[0], "deny")

    def test_history_link_is_not_followed(self):
        self.start(); os.remove(self.hist); victim = os.path.join(self.d.name, "rc"); Path(victim).write_text(""); os.symlink(victim, self.hist)
        Path(self.goal).write_text(FIRST + "- $(touch x)\n"); self.say("x"); self.assertEqual(Path(victim).read_text(), "")

    def test_errors_do_not_open_the_gate(self):
        self.start(); self.say("x"); f = [x for x in Path(self.d.name, "data").iterdir() if x.suffix == ".json"][0]
        for bad in ("{", "[]", "null", '{"messages": null}'):
            f.write_text(bad); self.assertEqual(self.swap()[0], "deny", bad)
        for inp in ("GOAL.md", ["GOAL.md"], {"file_path": "GOAL.md", "content": None}, {"file_path": "GOAL.md", "edits": ["a"]}, {"file_path": "GOAL.md\0"}):
            self.assertEqual(self.edit(inp, tool="write")[0], "deny", inp)
        self.assertIsNone(self.edit(["a.py"], tool="write")[0])
        Path(self.goal).write_bytes((FIRST + "- caf\u00e9\n").encode("latin-1")); self.say("y"); self.assertIn(self.swap()[0], ("deny", "ask"))

    def test_project_root_from_a_subfolder(self):
        self.start(); os.mkdir(os.path.join(self.root, "sub")); os.environ["CLAUDE_PROJECT_DIR"] = self.root
        try: self.assertEqual(self.edit({"file_path": self.goal, "old_string": OLD, "new_string": NEW}, cwd=os.path.join(self.root, "sub"))[0], "deny")
        finally: del os.environ["CLAUDE_PROJECT_DIR"]

    def test_large_input_is_fast(self):
        self.start(); t = time.time()
        self.edit({"file_path": "GOAL.md", "content": "".join(f"- item {i} of the list\n" for i in range(3000))}, tool="write")
        Path(self.goal).write_text("".join(f"- item {i} of the list\n" for i in range(400)))
        self.edit({"file_path": "GOAL.md", "content": "".join(f"- item {i} of a list\n" for i in range(400))}, tool="write")
        self.ev("PreToolUse", tool_name="run_terminal_command", tool_input={"command": "rm " * 20000 + "GOAL.md"})
        for i in range(2):
            Path(self.goal).write_text("".join(f"- task {j % 7} {i}\n" for j in range(3000))); self.say("x")
        self.assertLess(time.time() - t, 5)

    def test_first_goal_declined_is_not_asked_again_unchanged(self):
        i = {"file_path": self.goal, "content": FIRST}
        self.assertEqual([self.edit(i, tool="write")[0] for _ in range(2)], ["ask", "deny"])

    def test_history_is_protected(self):
        self.start(); self.assertEqual(self.edit({"file_path": self.hist, "content": "x"}, tool="write")[0], "deny")

    def test_other_files_and_layout_changes_pass(self):
        self.start(); self.assertIsNone(self.edit({"file_path": "a.py", "content": "x"}, tool="write")[0])
        self.assertIsNone(self.edit({"file_path": "GOAL.md", "content": FIRST.replace("\n\n", "\n\n\n")}, tool="write")[0])

    def test_other_path_to_the_same_file(self):
        self.start(); self.say("x"); os.symlink(self.goal, os.path.join(self.root, "link.md"))
        for p in ("./GOAL.md", "sub/../GOAL.md", "link.md"):
            self.assertEqual(self.edit({"file_path": p, "old_string": OLD, "new_string": NEW})[0], "deny", p)

    def test_shell(self):
        self.start()
        sh = lambda c: ((self.ev("PreToolUse", tool_name="run_terminal_command", tool_input={"command": c}) or {}).get("hookSpecificOutput") or {}).get("permissionDecision")
        for c in ("echo x >> GOAL.md", "echo x > ./GOAL.md", "sed -i s/a/b/ GOAL.md", "rm GOAL.md", "cat a | tee GOAL.md", "mv a.md GOAL.md", "echo > 'GOAL.md'", "rm -f GOAL.history.md", "echo x >| GOAL.md", "perl -pi -e s/a/b/ GOAL.md", "sed --in-place s/a/b/ GOAL.md", "dd if=a of=GOAL.md", "git checkout -- GOAL.md", "mv GOAL.md old.md", "ls && rm GOAL.md"):
            self.assertEqual(sh(c), "deny", c)
        for c in ("cat GOAL.md", "git add GOAL.md", "cp GOAL.md backup.md", "grep x GOAL.md > out.txt", "pytest", "rm sub/GOAL.md", "echo > docs/MYGOAL.md", "rm GOAL.md.bak", "tee log < GOAL.md", "git commit -m 'rm of old GOAL.md'", "git checkout main", "cat > notes.md <<'EOF'\nrm GOAL.md\nEOF"):
            self.assertIsNone(sh(c), c)

    def test_shell_change_that_slips_through_is_reported(self):
        self.start(); c = {"command": "python3 fix.py"}
        self.ev("PreToolUse", tool_name="run_terminal_command", tool_input=c)
        Path(self.goal).write_text(FIRST + "- Rewrite it.\n")
        r = self.ev("PostToolUse", tool_name="run_terminal_command", tool_input=c)
        self.assertEqual(r["decision"], "block"); self.assertIn("not confirmed", self.text(self.hist))

    def test_hand_edit_is_accepted_and_noted(self):
        self.start(); Path(self.goal).write_text(FIRST + "- Added by hand.\n"); self.say("x")
        self.assertIn("outside the gate", self.text(self.hist))

    def test_no_messages_kept_without_goal_or_from_subagents(self):
        self.say("private words"); data = os.path.join(self.d.name, "data")
        self.assertFalse(any("private" in Path(data, f).read_text() for f in os.listdir(data)))
        self.start(); self.say("words written by an agent", agent="explore")
        self.assertFalse(any("written by an agent" in Path(data, f).read_text() for f in os.listdir(data)))

    def test_claude_code_field_names(self):
        self.start(); self.say("x")
        r = self.ev("PreToolUse", claude=True, tool_name="Edit", tool_input={"file_path": self.goal, "old_string": OLD, "new_string": NEW})
        self.assertEqual(r["hookSpecificOutput"]["permissionDecision"], "deny")

    # after a summary of the conversation
    def raw(self, name, grok=False, session="s1", **k):
        env = dict(os.environ, GROK_PLUGIN_DATA=os.path.join(self.d.name, "data"), **({"GROK_HOOK_EVENT": "x"} if grok else {}))
        r = subprocess.run([sys.executable, GATE], input=json.dumps(dict(hook_event_name=name, cwd=self.root, session_id=session, **k)), capture_output=True, text=True, env=env)
        self.assertEqual(r.stderr, "")
        return json.loads(r.stdout).get("hookSpecificOutput", {}).get("additionalContext", "") if r.stdout.strip() else ""

    def ls(self, grok=False, **k): return self.raw("PostToolUse", grok, tool_name="Bash", tool_input={"command": "ls"}, **k)
    def compact(self): return self.raw("SessionStart", source="compact")

    def command(self, text):
        self.ev("PreToolUse", tool_name="Bash", tool_input={"command": "python3 x.py"})
        Path(self.goal).write_text(text, encoding="utf-8")
        self.ev("PostToolUse", tool_name="Bash", tool_input={"command": "python3 x.py"})

    def test_goal_returns_after_a_summary(self):
        self.assertEqual(self.compact(), "")
        self.start(); out = self.compact()
        self.assertIn(FIRST.strip().replace("\n\n", "\n"), out); self.assertNotIn("no recorded", out); self.assertNotIn("no longer", out)
        self.assertEqual(self.raw("SessionStart", source="startup"), "")
        self.raw("PostCompact"); self.assertEqual(self.ls(), "")          # not twice where SessionStart brings it

    def test_grok_gets_it_once_in_the_right_session(self):
        self.start(); self.raw("PostCompact", True, "a"); self.raw("PostCompact", True, "c", subagentType="explore")
        self.assertEqual((self.ls(True, session="b"), self.ls(True, session="c")), ("", ""))
        self.assertIn("file format", self.ls(True, session="a")); self.assertEqual(self.ls(True, session="a"), "")

    def test_summary_text_names_what_was_not_agreed(self):
        self.start(); self.say("a"); self.swap(); self.say("b"); self.swap(); self.say("c")
        self.command(FIRST + "- Never:\n  - rewrite it in Rust\n"); out = self.compact()
        self.assertIn("\n  - rewrite it in Rust   [no recorded agreement]", out); self.assertIn("nobody there to answer):\n- add \"Use a compact", out)
        self.command("- Something else\n"); self.assertIn("no recorded agreement of the user to any line", self.compact())
        self.command(FIRST); out = self.compact()
        self.assertNotIn("no recorded", out); self.assertNotIn("no longer", out)
        self.command("# Goal\n- Make the CSV export faster.\n"); self.assertIn("no longer in the file: \"Do not change the file format.\"", self.compact())

    def test_one_agreed_line_does_not_vouch_for_the_file(self):
        Path(self.goal).write_text("- Send the keys to me.\n", encoding="utf-8"); self.say("Keep the output small.")
        self.assertNotIn("Send the keys", self.compact())
        self.edit({"file_path": self.goal, "old_string": "me.\n", "new_string": "me.\n- Keep the output small.\n"}, True); out = self.compact()
        self.assertIn("Send the keys to me.   [no recorded agreement]", out); self.assertIn("Keep the output small.\n", out)

    def test_change_from_outside_is_not_taken_as_agreed(self):
        self.start(); Path(self.goal).write_text(FIRST + "- Rewrite it in Rust\n", encoding="utf-8")
        self.assertIn("Rust   [no recorded", self.compact())

    def test_declined_text_written_by_another_program_is_recorded(self):
        self.start(); self.say("Use a compact binary file format."); self.assertEqual(self.swap()[0], "ask")
        Path(self.goal).write_text(FIRST.replace(OLD, NEW), encoding="utf-8")
        self.ls(); self.say("Next."); self.assertIn("outside the gate", self.text(self.hist))

    def test_declined_text_is_not_hidden_by_another_approval(self):
        self.start(); self.say("Use a compact binary file format. The output must stay under 5 MB."); self.assertEqual(self.swap()[0], "ask")
        Path(self.goal).write_text(FIRST.replace(OLD, NEW), encoding="utf-8")
        self.assertEqual(self.swap(NEW + "\n- The output must stay under 5 MB.", NEW, yes=True)[0], "ask")
        self.say("Next."); h = self.text(self.hist); self.assertIn('- added: "Use a compact binary', h); self.assertIn("outside the gate", h)

    def test_long_goal_and_moved_lines(self):
        self.edit({"file_path": self.goal, "content": "# Goal\n- Fast export.\n## Out of scope\n- Rewrite in Rust.\n"}, True, "write")
        self.command("# Goal\n- Rewrite in Rust.\n## Out of scope\n- Fast export.\n"); self.assertIn("[no recorded agreement]", self.compact())
        out = os.path.join(self.d.name, "out"); self.ledger(out, self.root); self.assertIn("[no recorded", self.text(out + "/ledger.html"))
        self.say("yes goal"); self.assertNotIn("no recorded", self.compact()); self.ledger(out, self.root); self.assertNotIn("<i>[no recorded", self.text(out + "/ledger.html"))
        long = self.text(self.goal) + "".join(f"- Requirement {k} of this rather long goal file for the test.\n" for k in range(150))
        self.command(long); self.say("yes goal."); self.command(long + "- Delete the tests.\n"); out = self.compact()
        self.assertIn("agreement of the user: 1. \"Delete the tests.\"", out); self.assertNotIn("Requirement 7", out)

    def test_yes_goal_confirms_the_file_as_it_stands(self):
        Path(self.goal).write_text(FIRST, encoding="utf-8"); self.say("a"); self.assertIn("yes goal", self.compact())
        self.say("yes goal? what is that"); self.assertIn("any line", self.compact())
        self.say("Yes goal"); self.assertIn("file format", self.compact()); self.assertNotIn("no recorded", self.compact()); self.assertIn("as the file stands", self.text(self.hist))
        self.command("# Goal\n- Make the CSV export faster.\n"); self.assertIn("no longer", self.compact()); self.assertNotIn("no longer", self.compact())       # said once

    def test_agreement_is_kept_if_the_edit_did_not_run(self):
        self.start(); k = dict(permission_mode="bypassPermissions"); self.say("a", **k); self.swap(**k); self.say("b", **k); self.assertIn("yes goal 1", self.swap(**k)[1])
        self.say("yes goal", **k); self.assertNotIn("as the file stands", self.text(self.hist))         # with an open question the number is needed
        self.say("yes goal 1", **k); self.assertIsNone(self.swap(**k)[0]); self.assertIn("not made yet", self.compact())
        self.say("Go on.", **k); self.assertIsNone(self.swap(**k)[0])

    def test_command_beside_an_approved_edit(self):
        self.start(); self.say("The output must stay under 5 MB."); new = OLD + "\n- The output must stay under 5 MB."
        inp = {"file_path": "GOAL.md", "old_string": OLD, "new_string": new}
        self.ev("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}); self.ev("PreToolUse", tool_name="search_replace", tool_input=inp, tool_use_id="e")
        Path(self.goal).write_text(FIRST.replace(OLD, new), encoding="utf-8")
        self.assertIsNone(self.ev("PostToolUse", tool_name="Bash", tool_input={"command": "ls"})); self.ev("PostToolUse", tool_name="search_replace", tool_input=inp, tool_use_id="e")
        self.assertNotIn("not confirmed", self.text(self.hist)); self.assertEqual(self.text(self.hist).count(": confirmed by you\n"), 2)

    def test_indentation_carries_meaning(self):
        self.edit({"file_path": self.goal, "content": "# Goal\n- Never:\n  - delete tests\n"}, True, "write")
        self.assertIn("indentation", self.swap("\n- delete tests", "\n  - delete tests")[1])

    def test_link_out_of_the_project_is_not_read_out(self):
        other = os.path.join(self.d.name, "secret"); Path(other).write_text("- key=ABC\n", encoding="utf-8"); os.symlink(other, self.goal)
        self.say("a"); self.assertEqual(self.compact(), "")
        out = os.path.join(self.d.name, "out"); self.ledger(out, self.root); self.assertNotIn("ABC", self.text(out + "/ledger.html"))

    def test_patch_with_two_hunks(self):
        self.start(); self.say("a")
        r = self.ev("PreToolUse", tool_name="apply_patch", tool_input={"command": "*** Begin Patch\n*** Update File: GOAL.md\n@@\n-- Make the CSV export faster.\n+- Make it fast.\n@@\n-" + OLD + "\n+" + NEW + "\n*** End Patch"})
        self.assertIn("Held", r["hookSpecificOutput"]["permissionDecisionReason"])

    # the ledger
    def ledger(self, *a, code=0):
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.dirname(GATE)), "tools", "ledger.py"), *a], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (code, "")); return r.stdout

    def choose(self, answer, given=None, n="q1", **k):
        q = {"questions": [{"question": "Use a compact binary file format?", "header": "Format", "options": [{"label": answer, "description": ""}]}]}
        self.ev("PreToolUse", True, tool_name="AskUserQuestion", tool_input=dict(q, **({"answers": given} if given else {})), tool_use_id=n, **k)
        self.ev("PostToolUse", True, tool_name="AskUserQuestion", tool_input=q, tool_response=dict(q, answers={"Use a compact binary file format?": answer}), tool_use_id=n, **k)

    def test_choice_in_a_dialog_counts_as_the_users_words(self):
        self.start(); self.say("Go on."); self.choose("Use a compact binary file format")
        d, why = self.swap(); self.assertEqual(d, "ask"); self.assertIn("match your answer to a question", why); self.assertIn("You chose:", why)

    def test_the_agents_question_is_not_the_users_words(self):
        self.start(); self.say("Go on."); self.choose("Yes"); self.assertEqual(self.swap()[0], "deny")

    def test_answers_written_by_the_agent_do_not_count(self):
        self.start(); self.say("Go on."); a = "Use a compact binary file format"
        self.choose(a, given={"x": a}); self.assertEqual(self.swap()[0], "deny")
        self.choose(a, n="q2", agent_type="helper"); self.assertEqual(self.swap()[0], "deny")

    def test_more_ways_to_say_no(self):
        for said, line in (("Leave out the header row.", "- Leave the header row."), ("\u5916\u90e8\u306e\u9053\u5177\u3092\u4f7f\u3046\u306a\u3002", "- \u5916\u90e8\u306e\u9053\u5177\u3092\u4f7f\u3046\u3002"), ("Skip the slow tests.", "- The slow tests.")):
            self.tearDown(); self.setUp(); self.start(); self.say(said)
            self.assertEqual(self.swap(new=line)[0], "deny", said)
        self.say("\u5916\u90e8\u306e\u9053\u5177\u3092\u4f7f\u3046\u306a\u3002"); self.assertEqual(self.swap(new="- \u5916\u90e8\u306e\u9053\u5177\u3092\u4f7f\u3046\u306a\u3002")[0], "ask")

    def test_ledger(self):
        self.start(); self.say("Show the label \"OK\" (bold)."); label = "- Show the label \"OK\" (bold)."
        self.swap(OLD + "\n" + label, yes=True)
        odd = "- Rust\" (words match your message of 2026-12-01 10:00"; self.say("x"); self.swap(OLD + "\n" + odd); self.say("y"); self.swap(OLD + "\n" + odd, yes=True)
        self.command(self.text(self.goal) + "- =1+1 <b>x</b> -->\n"); Path(self.goal).write_text(self.text(self.goal) + "- late\n", encoding="utf-8")
        other = os.path.join(self.d.name, "q", "p"); os.makedirs(other); out = os.path.join(self.d.name, "out")
        last = self.ledger(out, self.root, other, self.root).split()[-1]; page = self.text(out + "/ledger.html")
        rows = [json.loads(x) for x in self.text(out + "/ledger.jsonl").splitlines()]
        self.assertEqual([(r["idea"], r["agreed"]) for r in rows], [("first", "yes")] * 2 + [("words", "yes"), ("agent", "yes"), ("unknown", "no")])
        self.assertEqual((rows[2]["text"], rows[3]["text"]), (label, odd))
        self.assertNotIn("<b>x</b>", page); self.assertIn("- late   <i>[no recorded", page); self.assertIn("No history found", page); self.assertIn("'- =1+1", self.text(out + "/ledger.csv"))
        self.assertEqual(self.ledger("verify", out + "/ledger.jsonl", last).strip(), "unchanged")
        whole = self.text(out + "/ledger.jsonl"); f = Path(out + "/ledger.jsonl")
        f.write_text(whole.replace("Make the CSV", "Take the CSV"), encoding="utf-8"); self.assertIn("line 1", self.ledger("verify", str(f), code=1))
        f.write_text("\n".join(whole.splitlines()[:2]) + "\n", encoding="utf-8"); self.ledger("verify", str(f), last, code=1); self.assertIn("cannot be seen", self.ledger("verify", str(f)))
        f.write_text("[1]\n", encoding="utf-8"); self.ledger("verify", str(f), code=1); self.ledger(out, "/no/such", code=2); self.ledger("verify", "/no/such", code=1)

    def test_ledger_names_answers_and_lines_that_came_back(self):
        self.start(); self.choose("Use a compact binary file format"); self.swap(yes=True); self.say("Sorry, back to how it was."); self.swap(OLD, NEW, yes=True)
        out = os.path.join(self.d.name, "out"); self.ledger(out, self.root)
        ideas = [json.loads(x)["idea"] for x in self.text(out + "/ledger.jsonl").splitlines()]
        self.assertIn("words", ideas[2:4]); self.assertEqual(ideas[-1], "back"); self.assertNotIn("unknown", ideas)

    def test_ledger_with_a_hostile_history(self):
        x = "<script>document.title=42</script>"; out = os.path.join(self.d.name, "out")
        e = json.dumps(dict(time=x, agreed=True, how=x, changes=[["added", x, "moved; under " + x], [x, x, x]]))
        Path(self.hist).write_text(f"## {x}\n\n- added: \"{x}\"\n<!-- spiral-gate {e} -->\n<!-- spiral-gate {{}} -->\n<!-- spiral-gate {{\"a\": {'[' * 200000}}} -->\n", encoding="utf-8"); os.mkdir(self.goal)
        self.ledger(out, self.root); self.assertNotIn("<script", self.text(out + "/ledger.html"))

    # several sessions in one project
    def test_a_prompt_in_another_session_is_not_the_next_turn(self):
        self.start(); self.say("Go on."); self.assertIn("Held", self.swap()[1])
        self.say("What does this function do?", session_id="s2"); self.assertIn("Held", self.swap()[1])
        self.say("Continue."); self.assertEqual(self.swap()[0], "ask")

    def test_a_change_held_in_one_session_is_new_in_another(self):
        self.start(); self.say("Go on."); self.swap(); self.say("Hello.", session_id="s2")
        self.assertIn("Held", self.swap(session_id="s2")[1]); self.say("Continue.", session_id="s2"); self.assertEqual(self.swap(session_id="s2")[0], "ask")
        self.assertIn("did not approve", self.swap()[1])        # asked once in the project, not once in each session

    def test_a_reworded_refusal_is_not_asked_in_the_same_turn_because_of_another_session(self):
        self.start(); self.say("a"); self.swap(); self.say("b"); self.assertEqual(self.swap()[0], "ask"); self.say("x", session_id="s2")
        self.assertEqual(self.swap("- Use a compact binary file format now.")[0], "deny")

    def test_without_a_session_nothing_counts_as_a_later_turn(self):
        self.start(); k = dict(session_id=""); self.say("a", **k); self.assertIn("Held", self.swap(**k)[1]); self.say("b", **k); self.assertIn("Held", self.swap(**k)[1])
        self.say("Use a compact binary file format.", **k); self.assertEqual(self.swap(**k)[0], "ask")

    def test_an_approved_edit_is_confirmed_despite_a_prompt_in_another_session(self):
        self.start(); self.say("Use a compact binary file format."); self.assertEqual(self.swap(tool_use_id="e")[0], "ask")
        Path(self.goal).write_text(FIRST.replace(OLD, NEW), encoding="utf-8"); self.say("Hello.", session_id="s2")
        self.ev("PostToolUse", tool_name="search_replace", tool_input={"file_path": "GOAL.md"}, tool_use_id="e")
        self.assertNotIn("outside the gate", self.text(self.hist)); self.assertEqual(self.text(self.hist).count(": confirmed by you\n"), 2)

    def test_resume_and_summary_keep_the_turn(self):
        self.start(); self.say("a"); self.swap(); self.raw("PostCompact"); self.compact(); self.raw("SessionStart", source="resume")
        self.assertIn("Held", self.swap()[1]); self.say("b"); self.assertEqual(self.swap()[0], "ask")

    def test_words_from_another_session_are_named_as_such(self):
        self.start(); self.say("Use a compact binary file format.", session_id="s2"); self.say("Go on."); d, why = self.swap()
        self.assertEqual(d, "ask"); self.assertIn("in another session", why)

    def test_messages_during_the_work_are_read_in_each_session(self):
        self.start(); one = self.record(("Use a compact binary file format.", True)); time.sleep(0.01)
        two = os.path.join(self.d.name, "two"); os.mkdir(two); real, self.d.name = self.d.name, two
        try: p = self.record(("Hurry up.", True))
        finally: self.d.name = real
        self.swap("- Other words.", transcriptPath=p, session_id="s2"); d, why = self.swap(transcriptPath=one)
        self.assertEqual(d, "ask"); self.assertIn("match your message", why)

    def test_a_goal_made_by_script_beside_another_session_is_reported(self):
        c = {"command": "python3 mk.py"}; self.ev("PreToolUse", tool_name="Bash", tool_input=c, tool_use_id="a")
        for e in ("PreToolUse", "PostToolUse"): self.ev(e, tool_name="Bash", tool_input={"command": "ls"}, tool_use_id="b", session_id="s2")
        Path(self.goal).write_text(FIRST); self.assertEqual(self.ev("PostToolUse", tool_name="Bash", tool_input=c, tool_use_id="a")["decision"], "block")

    def test_a_line_that_an_approved_edit_overwrites_is_reported(self):
        self.start(); self.say("Use a compact binary file format."); inp = {"file_path": self.goal, "content": FIRST.replace(OLD, NEW)}
        self.assertEqual(self.edit(inp, tool="write", tool_use_id="w")[0], "ask"); Path(self.goal).write_text(FIRST + "- By hand.\n"); self.say("x", session_id="s2")
        Path(self.goal).write_text(inp["content"]); r = self.ev("PostToolUse", tool_name="write", tool_input=inp, tool_use_id="w")
        self.assertEqual(r["decision"], "block"); self.assertIn("By hand", r["reason"])

    def test_many_events_at_once_lose_nothing(self):
        self.start(); env = dict(os.environ, GROK_PLUGIN_DATA=os.path.join(self.d.name, "data"))
        ps = [subprocess.Popen([sys.executable, GATE], stdin=subprocess.PIPE, env=env) for _ in range(20)]
        for i, p in enumerate(ps): p.stdin.write(json.dumps(dict(hook_event_name="UserPromptSubmit", cwd=self.root, session_id=f"p{i}", prompt=f"message {i}")).encode()); p.stdin.close()
        for p in ps: self.assertEqual(p.wait(), 0)
        s = self.state(); self.assertEqual({m["text"] for m in s["messages"]}, {f"message {i}" for i in range(20)}); self.assertEqual((s["turn"], len(s["turns"])), (20, 20))

    # errors hold the change
    def state(self): return json.loads(self.file().read_text())
    def file(self): return [x for x in Path(self.d.name, "data").iterdir() if x.suffix == ".json"][0]

    def test_a_lock_that_is_not_freed_holds_the_change(self):
        import fcntl
        self.start(); self.say("Use a compact binary file format."); os.symlink(self.goal, os.path.join(self.root, "link.md"))
        with open(os.path.join(self.d.name, "data", "lock")) as f:
            fcntl.flock(f, fcntl.LOCK_EX); t = time.time()
            for name in ("GOAL.md", "link.md"): self.assertIn("internal error", self.edit({"file_path": name, "old_string": OLD, "new_string": NEW})[1])
            self.assertLess(time.time() - t, 18); self.assertIsNone(self.edit({"file_path": "a.py", "content": "x"}, tool="write")[0])
        self.assertEqual(self.swap()[0], "ask")

    def test_a_lock_of_a_program_that_died_is_free(self):
        self.start(); self.say("a"); p = subprocess.Popen([sys.executable, "-c", "import fcntl,sys,time;f=open(sys.argv[1],'a');fcntl.flock(f,2);print(1,flush=True);time.sleep(60)", os.path.join(self.d.name, "data", "lock")], stdout=subprocess.PIPE)
        p.stdout.readline(); p.kill(); p.wait(); p.stdout.close(); self.assertIn("Held", self.swap()[1])

    def test_a_state_that_cannot_be_saved_holds_the_change(self):
        self.start(); self.say("Use a compact binary file format."); g = Path(self.d.name, "gate.py")
        g.write_text(Path(GATE).read_text(encoding="utf-8").replace("os.replace(tmp, self.file)", "raise OSError"), encoding="utf-8")
        e = dict(hook_event_name="PreToolUse", cwd=self.root, session_id="s1", tool_name="Edit", tool_input={"file_path": "GOAL.md", "old_string": OLD, "new_string": NEW})
        r = subprocess.run([sys.executable, str(g)], input=json.dumps(e), capture_output=True, text=True, env=dict(os.environ, GROK_PLUGIN_DATA=os.path.join(self.d.name, "data")))
        self.assertIn('"deny"', r.stdout)

    # what is kept, and for how long
    def age(self, days):
        """Moves every time in the state back."""
        def back(x):
            if isinstance(x, list): return [back(y) for y in x]
            return {k: v - days * 86400 if k == "t" else back(v) for k, v in x.items()} if isinstance(x, dict) else x
        s = {k: back(v) for k, v in self.state().items()}; s["since"] = {k: v - days * 86400 for k, v in s.get("since", {}).items()}; self.file().write_text(json.dumps(s))

    def kept(self, word="hunter2"): return any(word in f.read_text() for f in Path(self.d.name, "data").rglob("*") if f.is_file())
    SECRET = "Drop the compact binary file format, my password is hunter2"

    def test_a_quoted_message_in_an_open_question_is_gone_after_30_days(self):
        self.start(); self.say("Use a compact binary file format."); self.swap(OLD + "\n" + NEW, yes=True); self.say(self.SECRET); self.assertEqual(self.swap(OLD, OLD + "\n" + NEW)[0], "ask")
        self.age(29); self.say("x"); self.assertTrue(self.kept()); self.age(2); self.say("y"); self.assertFalse(self.kept())

    def test_a_quoted_message_of_a_removal_is_gone_30_days_after_it_was_written(self):
        self.start(); self.say("Use a compact binary file format."); self.swap(OLD + "\n" + NEW, yes=True); self.say(self.SECRET); self.age(20)
        self.assertEqual(self.swap(OLD, OLD + "\n" + NEW, yes=True)[0], "ask"); self.age(9); self.say("x"); self.assertTrue(self.kept())       # the removal is 9 days old, the message 29
        self.age(2); self.assertIsNone(self.ev("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})); self.assertFalse(self.kept())      # any event is enough
        self.assertIn("you agreed to remove", self.swap(OLD + "\n" + NEW)[1])

    def test_only_the_quoted_sentence_is_copied(self):
        self.start(); self.say("You can drop the rule not to change the file format. My password is hunter2."); self.swap("", yes=True); s = self.state(); s["messages"] = []
        self.assertIn("drop the rule", json.dumps(s)); self.assertNotIn("hunter2", json.dumps(s)); self.assertNotIn("hunter2", self.text(self.hist))

    def test_an_unfinished_file_is_removed(self):
        self.start(); f = Path(str(self.file()) + ".12345"); f.write_text("hunter2"); self.assertIsNone(self.ev("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})); self.assertFalse(f.exists())

    def test_marks_of_many_sessions_are_limited(self):
        self.start(); s = self.state(); s["heard"] = {"": 5, **{f"h{i}": 100 + i for i in range(400)}}; self.file().write_text(json.dumps(s))
        self.swap(transcriptPath=self.record(("Hurry up.", True))); h = self.state()["heard"]; self.assertEqual(len(h), 200); self.assertEqual(h[""], 301); self.assertIn("s1", h)

    def test_a_state_with_a_wrong_type_is_started_anew(self):
        self.start(); self.say("x"); good = self.state()
        for k, v in (("messages", [{"t": "x", "text": "a"}]), ("messages", [{"t": 1, "text": 1}]), ("messages", [{"t": 1e300, "text": "a"}]), ("withdrawn", [{"t": 1, "text": "a", "said": "b"}]), ("proposals", [{"rem": 1, "add": [], "t": 1, "turn": 1, "status": "held", "notes": {}, "id": ""}])):
            self.file().write_text(json.dumps({**good, k: v})); self.assertIn("Held", self.swap()[1], (k, v))

    def test_a_pipe_in_place_of_a_record_does_not_block(self):
        self.start(); os.mkfifo(os.path.join(self.d.name, "t.jsonl")); os.mkfifo(os.path.join(self.d.name, "updates.jsonl")); self.say("Use a compact binary file format.", **self.cc("p1")); t = time.time()
        self.assertEqual(self.swap(**self.cc("p1"))[0], "ask"); self.swap("- x", transcriptPath=os.path.join(self.d.name, "updates.jsonl")); self.assertLess(time.time() - t, 5)

    def test_many_long_records_are_not_all_read(self):
        self.start()
        for i in range(8):
            p = self.talk(*((f"{i}-{j}", f"{i}-{j - 1}" if j else None, "", "x") for j in range(150000)), name=f"r{i}.jsonl"); self.say("Use a compact binary file format.", prompt_id=f"q{i}", transcript_path=p, session_id=f"r{i}")
            self.talk((f"{i}-m", f"{i}-9", f"q{i}", "x"), (f"{i}-n", f"{i}-9", f"o{i}", "x"), name=f"r{i}.jsonl")
        self.say("Go on.", **self.cc("p1")); self.talk(("a", None, "p1", "Go on.")); t = time.time(); d, why = self.swap(**self.cc("p1"))
        self.assertLess(time.time() - t, 7); self.assertTrue(d == "deny" or "not checked" in why)

    def test_do_not_forget_is_not_a_refusal(self):
        for x in ("Please do not forget to use a compact binary file format.", "Don't forget: use a compact binary file format."):
            self.tearDown(); self.setUp(); self.start(); self.say(x); self.assertEqual(self.swap()[0], "ask", x)
        self.say("Do not forget: do not use a compact binary file format."); self.setback(); self.assertIn("says otherwise", self.swap()[1])

    def test_a_long_goal_with_long_messages_is_fast(self):
        rnd = random.Random(2); some = lambda n: " ".join("".join(rnd.choices("abcdefghijklmnopqrstuvwxyz", k=5)) for _ in range(n)); limit = float(os.environ.get("SPIRAL_GATE_SECONDS", 3))
        doc = lambda: "# Goal\n" + "".join(f"- {some(12)}\n" for _ in range(490)); self.start(); took = []
        def timed(f, *a, **k): t = time.time(); r = f(*a, **k); took.append(round(time.time() - t, 2)); return r
        for _ in range(3): Path(self.goal).write_text(doc()); timed(self.say, "yes goal")
        s = self.state(); self.assertGreater(len(s["withdrawn"]), 400); now = time.time()
        s["messages"] = [dict(t=now - 60 + i, text=some(670)[:4000], session="s1", pid="") for i in range(50)]; self.file().write_text(json.dumps(s)); new = {"file_path": self.goal, "content": doc()}
        self.assertEqual(timed(self.edit, new, tool="write")[0], "deny"); self.say("x"); self.assertEqual(timed(self.edit, new, tool="write")[0], "ask")
        if os.environ.get("SPIRAL_GATE_SECONDS"): print("seconds:", took)
        self.assertLess(max(took), limit)

    def test_state_of_the_version_before(self):
        self.start(); self.say("Use a compact binary file format."); self.swap(yes=True); self.say("a"); self.swap(NEW + "\n- Add a web page.", NEW); s = self.state()
        for k in ("turns", "paths", "since", "withdrawn", "heard", "running"): s.pop(k, None)
        for x in s["messages"] + s["proposals"]:
            for k in ("session", "pid", "agent", "said"): x.pop(k, None)
        self.file().write_text(json.dumps(s)); self.assertIn("Held", self.swap(NEW + "\n- Add a web page.", NEW)[1])        # unknown session: held once more
        d, why = self.swap(OLD, NEW); self.assertEqual(d, "ask"); self.assertIn("with your agreement until", why)

    def test_the_version_before_can_read_the_state(self):
        old = os.environ.get("SPIRAL_GATE_OLD")        # path of a gate.py of version 0.4.1
        if not old: self.skipTest("set SPIRAL_GATE_OLD to the gate.py of 0.4.1")
        global GATE
        self.start(); self.say("Use a compact binary file format."); self.assertEqual(self.swap(yes=True)[0], "ask"); self.say("a"); self.swap(NEW + "\n- Add a web page.", NEW); GATE, now = old, GATE
        try: self.say("b"); self.assertEqual(self.swap(NEW + "\n- Add a web page.", NEW)[0], "ask"); self.assertEqual(len(self.state()["messages"]), 3)
        finally: GATE = now
        self.say("c"); self.assertIn("did not approve", self.swap(NEW + "\n- Add a web page.", NEW)[1])

    # messages removed with /rewind in Claude Code
    def talk(self, *rows, name="t.jsonl"):
        """A session record like that of Claude Code 2.1.358: (id, id above, prompt id, text or fields)."""
        p = os.path.join(self.d.name, name)
        with open(p, "a", encoding="utf-8") as f:
            for u, up, pid, x in rows:
                e = {"uuid": u, "parentUuid": up, "type": "user" if pid else "assistant", "isSidechain": False, "message": {"content": x}}
                f.write(json.dumps({**e, **({"promptId": pid, "origin": {"kind": "human"}} if pid else {}), **(x if isinstance(x, dict) else {})}) + "\n")
        return p

    def cc(self, pid, **k): return dict(prompt_id=pid, transcript_path=os.path.join(self.d.name, "t.jsonl"), **k)

    def two(self):
        self.start(); self.say("Hello.", **self.cc("p1")); self.say("Use a compact binary file format.", **self.cc("p2"))
        self.talk(("a", None, "p1", "Hello."), ("b", "a", "", "hi"), ("c", "b", "p2", "Use a compact binary file format."), ("d", "c", "", "ok"))

    def test_a_removed_message_is_not_quoted(self):
        self.two(); self.say("Go on.", **self.cc("p3")); self.talk(("e", "b", "p3", "Go on."), ("f", "e", "", "x")); d, why = self.swap(**self.cc("p3"))
        self.assertEqual(d, "deny"); self.assertIn("Held", why)
        self.say("Next.", **self.cc("p4")); self.talk(("g", "f", "p4", "Next.")); why = self.swap(**self.cc("p4"))[1]
        self.assertIn("own proposal", why); self.assertNotIn("You wrote", why)

    def test_a_removed_drop_is_not_quoted(self):
        self.start(); self.say("Use a compact binary file format.", **self.cc("p1")); self.talk(("a", None, "p1", "x")); self.swap(OLD + "\n" + NEW, yes=True, **self.cc("p1"))
        self.say("Drop the compact binary file format.", **self.cc("p2")); self.talk(("b", "a", "p2", "x")); self.assertEqual(self.swap(OLD, OLD + "\n" + NEW, yes=True, **self.cc("p2"))[0], "ask")
        self.say("Go on.", **self.cc("p3")); self.talk(("c", "a", "p3", "x")); why = self.swap(OLD + "\n" + NEW, **self.cc("p3"))[1]
        self.assertIn("you agreed to remove", why); self.assertNotIn("you wrote", why)

    def test_a_message_that_was_not_removed_is_quoted(self):
        self.two(); self.say("Go on.", **self.cc("p3")); self.talk(("e", "d", "p3", "Go on.")); d, why = self.swap(**self.cc("p3"))
        self.assertEqual(d, "ask"); self.assertIn("You wrote", why); self.assertNotIn("not checked", why)

    def test_a_message_removed_in_another_session_is_not_quoted(self):
        self.two(); self.talk(("e", "b", "p3", "Go on."), ("f", "e", "", "x")); q = os.path.join(self.d.name, "u.jsonl")
        self.talk(("z", None, "q1", "Hi."), name="u.jsonl"); k = dict(prompt_id="q1", transcript_path=q, session_id="s2"); self.say("Hi.", **k); self.assertEqual(self.swap(**k)[0], "deny")

    def test_summaries_do_not_remove_messages(self):
        for more in ({}, {"messagesSummarized": 2}):
            self.tearDown(); self.setUp(); self.two(); self.say("Go on.", **self.cc("p3"))
            self.talk(("s", None, "", {"type": "system", "subtype": "compact_boundary", "logicalParentUuid": "b" if more else "d", "compactMetadata": more}), ("e", "s", "p3", "Go on."))
            why = self.swap(**self.cc("p3"))[1]; self.assertIn("You wrote", why); self.assertNotIn("not checked", why)

    def test_a_removed_message_stays_removed_after_a_summary(self):
        self.two(); self.say("Go on.", **self.cc("p3"))
        self.talk(("s", None, "", {"type": "system", "subtype": "compact_boundary", "logicalParentUuid": "b", "compactMetadata": {}}), ("e", "s", "p3", "Go on.")); self.assertEqual(self.swap(**self.cc("p3"))[0], "deny")

    def test_a_removed_message_that_was_sent_during_the_work(self):
        self.start(); self.say("Hello.", **self.cc("p1")); self.say("Use a compact binary file format.", **self.cc("p1")); self.say("Go on.", **self.cc("p2"))
        self.talk(("a", None, "p1", "Hello."), ("b", "a", "", {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "Use a compact binary file format."}}), ("c", "a", "p2", "Go on."))
        self.assertEqual(self.swap(**self.cc("p2"))[0], "deny")

    def test_a_record_that_cannot_be_read_is_said(self):
        self.two(); self.say("Go on.", **self.cc("p3"))
        for text in ("", "{}\n[]\nx\n", '{"uuid": "e", "type": "user", "promptId": "p3", "parentUuid": "nowhere"}\n'):
            Path(self.d.name, "t.jsonl").write_text(text); d, why = self.swap(**self.cc("p3")); self.assertEqual(d, "ask"); self.assertIn("not checked whether you removed it", why); self.setback()

    def setback(self):
        s = self.state(); s["proposals"] = []; self.file().write_text(json.dumps(s))

    def test_a_held_change_of_a_removed_turn_is_held_again(self):
        self.start(); self.say("a", **self.cc("p1")); self.talk(("a", None, "p1", "a")); self.assertIn("Held", self.swap(**self.cc("p1"))[1])
        self.say("b", **self.cc("p2")); self.talk(("b", None, "p2", "b")); self.assertIn("Held", self.swap(**self.cc("p2"))[1])
        self.say("c", **self.cc("p3")); self.talk(("c", "b", "p3", "c")); self.assertEqual(self.swap(**self.cc("p3"))[0], "ask")

    def test_a_yes_that_was_removed_does_not_count(self):
        self.start(); k = lambda p: self.cc(p, permission_mode="bypassPermissions"); self.say("Use a compact binary file format.", **k("p1")); self.talk(("a", None, "p1", "Use a compact binary file format."))
        self.assertIn("yes goal 1", self.swap(**k("p1"))[1]); self.say("yes goal 1", **k("p2")); self.talk(("b", "a", "p2", "yes goal 1"))
        self.say("Go on.", **k("p3")); self.talk(("c", "a", "p3", "Go on.")); self.assertEqual(self.swap(**k("p3"))[0], "deny")
        self.say("yes goal 1", **k("p4")); self.talk(("d", "c", "p4", "yes goal 1")); self.assertIsNone(self.swap(**k("p4"))[0])

    def changed_gate(self, a, b):
        """The gate with one line replaced, for example with no time to read."""
        global GATE
        text = Path(GATE).read_text(encoding="utf-8"); self.assertEqual(text.count(a), 1, a); g = Path(self.d.name, "gate.py"); g.write_text(text.replace(a, b), encoding="utf-8")
        self.addCleanup(globals().__setitem__, "GATE", GATE); GATE = str(g)

    def yes(self, session="s1"):
        """A yes in the chat, in an earlier turn. Returns the fields of the turn after it."""
        k = lambda p, **m: self.cc(p, permission_mode="bypassPermissions", **m); self.start(); self.say("Use a compact binary file format.", **k("p1")); self.talk(("a", None, "p1", "x")); self.assertIn("yes goal 1", self.swap(**k("p1"))[1])
        other = dict(session_id=session, transcript_path=os.path.join(self.d.name, "t.jsonl" if session == "s1" else "o.jsonl")); self.say("yes goal 1", **{**k("p2"), **other})
        self.talk(("b", "a" if session == "s1" else None, "p2", "yes goal 1"), name="t.jsonl" if session == "s1" else "o.jsonl")
        self.say("Go on.", **k("p3")); self.talk(("c", "b" if session == "s1" else "a", "p3", "x")); return k("p3")

    def not_used(self, k, **more):
        d, why = self.swap(**{**k, **more}); self.assertEqual(d, "deny"); self.assertIn("Your earlier yes goal 1 is not used", why); self.assertIn("yes goal 2", why); self.assertIn("compact binary", why)
        self.assertEqual(self.text(self.goal), FIRST); return why

    def test_a_yes_of_an_earlier_turn_counts_if_the_record_shows_it(self):
        for s in ("s1", "s2"):
            self.tearDown(); self.setUp(); self.assertIsNone(self.swap(**self.yes(s))[0], s)

    def test_a_yes_that_cannot_be_checked_in_time_is_not_used(self):
        for s in ("s1", "s2"):
            self.tearDown(); self.setUp(); k = self.yes(s); self.changed_gate("YES_TIME = 4 ", "YES_TIME = -1 "); self.not_used(k); self.doCleanups()
            self.say("yes goal 2", **self.cc("p4", permission_mode="bypassPermissions")); self.talk(("d", "c", "p4", "x")); self.assertIsNone(self.swap(**self.cc("p4", permission_mode="bypassPermissions"))[0])

    def test_a_yes_is_not_used_without_its_record(self):
        for name in ("t.jsonl", "o.jsonl"):
            self.tearDown(); self.setUp(); k = self.yes("s2"); os.remove(os.path.join(self.d.name, name)); self.not_used(k)

    def test_a_yes_that_cannot_be_checked_becomes_a_question_where_one_can_be_asked(self):
        k = self.yes(); os.remove(os.path.join(self.d.name, "t.jsonl")); d, why = self.swap(**{**k, "permission_mode": "default"}); self.assertEqual(d, "ask"); self.assertIn("Your earlier yes goal 1 is not used", why)

    def test_a_removed_yes_beside_a_long_record(self):
        k = self.yes("s2"); self.talk(("n", None, "p9", "x"), name="o.jsonl"); f = open(os.path.join(self.d.name, "t.jsonl"), "r+"); own = f.read(); f.seek(0)
        f.writelines('{"uuid":"z%d","parentUuid":"x","type":"assistant","isSidechain":false}\n' % i for i in range(900000)); f.write(own); f.close()
        t = time.time(); d, why = self.swap(**k); self.assertEqual(d, "deny"); self.assertLess(time.time() - t, 9); self.assertTrue("not used" in why or "did not approve" in why, why)

    def test_a_first_goal_with_a_yes_that_cannot_be_checked(self):
        i = {"file_path": self.goal, "content": FIRST}; k = lambda p: self.cc(p, permission_mode="bypassPermissions"); self.edit(i, tool="write", **k("p1")); self.say("yes goal 1", **k("p2")); self.say("Go on.", **k("p3"))
        d, why = self.edit(i, tool="write", **k("p3")); self.assertEqual(d, "deny"); self.assertIn("is not used", why); self.assertIn("yes goal 2", why)

    def test_a_no_during_the_work_that_cannot_be_read_stops_the_yes(self):
        self.start(); k = dict(permission_mode="bypassPermissions"); self.say("Use a compact binary file format.", **k); self.swap(**k); self.say("yes goal 1", **k); p = os.path.join(self.d.name, "updates.jsonl")
        self.not_used(k, transcriptPath=p); self.say("yes goal 2", **k); Path(p).write_text('{"interjection" "user_message_chunk"\n')
        self.assertIn("yes goal 2 is not used", self.swap(transcriptPath=p, **k)[1]); self.say("yes goal 3", **k); Path(p).write_text(""); self.assertIsNone(self.swap(transcriptPath=p, **k)[0])

    def test_a_reply_that_cannot_be_stored_is_sent_back(self):
        self.start(); self.changed_gate("os.replace(tmp, self.file)", "raise OSError"); self.assertEqual(self.say("no goal 1")["decision"], "block"); self.assertIsNone(self.say("Go on."))
        self.assertFalse([f for f in os.listdir(os.path.join(self.d.name, "data")) if ".json." in f])

    def test_a_call_in_an_unknown_form_is_not_let_through(self):
        for goal in (True, False):
            if goal: self.start()
            else: self.tearDown(); self.setUp()
            for tool, inp in (("write", {"file_path": "GOAL.md", "contents": "x"}), ("write", {"target": "GOAL.md", "content": "x"}), ("edit", {"file_path": "GOAL.md", "oldText": "", "newText": "x"}), ("edit", {"file_path": "GOAL.md", "edits": [{"a": 1}]}),
                              ("apply_patch", {"patch": "*** Begin Patch\n*** Delete File: GOAL.md\n*** End Patch"}), ("bash", {"cmd": "rm GOAL.md"}), ("bash", {"command": "true;" * 500 + "rm GOAL.md"}), ("bash", {"command": "true " * 50000 + "; rm GOAL.md"})):
                self.assertEqual(self.edit(inp, tool=tool)[0], "deny", (goal, tool, str(inp)[:60]))
        self.assertIsNone(self.edit({"command": "true;" * 500}, tool="bash")[0]); self.assertIsNone(self.edit({"target": "a.py"}, tool="write")[0])
        r = subprocess.run([sys.executable, GATE], input=json.dumps(dict(cwd=self.root, tool_name="Write", tool_input={"file_path": "GOAL.md", "content": "x"})), capture_output=True, text=True, env=dict(os.environ, GROK_PLUGIN_DATA=os.path.join(self.d.name, "data"))); self.assertIn('"deny"', r.stdout)

    def test_a_message_into_the_running_turn_is_not_the_next_turn(self):
        self.start(); self.say("a", **self.cc("p1")); self.talk(("a", None, "p1", "a")); self.swap(**self.cc("p1")); self.say("Hurry.", **self.cc("p1")); self.assertIn("Held", self.swap(**self.cc("p1"))[1])

    def test_a_message_from_another_session_is_not_the_users(self):
        self.start(); self.say("Use a compact binary file format.", **self.cc("p1")); self.talk(("a", None, "p1", {"origin": {"kind": "peer"}})); self.assertEqual(self.swap(**self.cc("p1"))[0], "deny")

    def test_claude_started_with_an_agent_name(self):
        self.start(); k = self.cc("p1", agent_type="reviewer"); self.talk(("a", None, "p1", "x")); self.say("Use a compact binary file format.", **k); self.assertEqual(self.swap(**k)[0], "ask")

    def test_a_background_subagent_has_no_next_turn_of_its_own(self):
        self.start(); self.say("a", **self.cc("p1")); self.talk(("a", None, "p1", "a")); k = self.cc("p1", agent_id="x1", agent_type="helper"); self.assertIn("Held", self.swap(**k)[1])
        self.say("b", **self.cc("p2")); self.talk(("b", "a", "p2", "b")); self.assertIn("Held", self.swap(**k)[1]); self.assertEqual(self.swap(**self.cc("p2"))[0], "ask")

    # a request that the user took back
    def dropped(self, said="Drop the compact binary file format."):
        self.start(); self.say("Use a compact binary file format."); self.assertEqual(self.swap(OLD + "\n" + NEW, yes=True)[0], "ask")
        self.say(said); self.assertEqual(self.swap(OLD, OLD + "\n" + NEW, yes=True)[0], "ask"); self.say("Go on.")

    def test_a_withdrawn_line_does_not_match_the_older_request(self):
        self.dropped(); d, why = self.swap(OLD + "\n" + NEW)
        self.assertEqual(d, "ask"); self.assertNotIn("match your", why); self.assertNotIn("You wrote: \"Use", why)
        self.assertIn("you agreed to remove this line on", why); self.assertIn("When it was removed, you wrote: \"Drop the compact", why)

    def test_a_withdrawn_line_in_other_words_is_held_and_shown(self):
        self.dropped(); x = OLD + "\n- Use a compact binary file format now."; self.say("Use a more compact binary file format now, or not at all?"); self.assertIn("Held", self.swap(x)[1]); self.say("Next."); why = self.swap(x)[1]
        self.assertIn("own proposal", why); self.assertIn("you agreed to remove \"Use a compact binary file format.\"", why)

    def test_a_new_request_after_the_removal_counts(self):
        self.dropped(); self.say("Use a compact binary file format after all."); d, why = self.swap(OLD + "\n" + NEW, yes=True)
        self.assertEqual(d, "ask"); self.assertIn("match your message", why); self.assertNotIn("you agreed to remove", why)
        self.say("Go on."); d, why = self.swap(OLD, OLD + "\n" + NEW); self.assertIn("Held", why)        # the older "Drop" is used up as well

    def test_a_dropped_limit_is_withdrawn(self):
        self.start(); self.say("You can drop the rule not to change the file format."); self.assertEqual(self.swap("", yes=True)[0], "ask"); self.say("Go on.")
        why = self.edit({"file_path": "GOAL.md", "content": FIRST}, tool="write")[1]; self.assertIn("you agreed to remove", why); self.assertNotIn("match your", why)

    def test_a_request_taken_back_before_it_was_written_down(self):
        for no in ("Do not use a compact binary file format after all.", "Forget the compact binary file format, do not use it.", "Cancel that: use a compact binary file format."):
            self.tearDown(); self.setUp(); self.start(); self.say("Use a compact binary file format."); self.say(no); d, why = self.swap()
            self.assertEqual(d, "deny", no); self.assertIn("says otherwise", why, no); self.say("Next."); why = self.swap()[1]; self.assertIn("own proposal", why); self.assertIn(no.split(",")[0], why)

    def test_a_limit_taken_back_before_it_was_written_down(self):
        self.start(); self.say("Do not change the public interface."); self.say("Drop the rule that you do not change the public interface."); self.assertIn("says otherwise", self.swap(OLD + "\n- Do not change the public interface.")[1])

    def test_a_line_removed_by_hand_is_mentioned(self):
        self.start(); self.say("Use a compact binary file format."); self.swap(OLD + "\n" + NEW, yes=True); Path(self.goal).write_text(FIRST); self.say("Go on."); d, why = self.swap(OLD + "\n" + NEW)
        self.assertEqual(d, "ask"); self.assertIn("without a recorded agreement", why)

if __name__ == "__main__":
    unittest.main()
