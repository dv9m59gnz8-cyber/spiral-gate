"""Run with: python3 -m unittest discover tests"""
import json, os, subprocess, sys, tempfile, time, unittest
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
        e = {"hook_event_name": event, "cwd": self.root, "permission_mode": "default"}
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
        for m in ("bypassPermissions", "dontAsk", "plan"):
            d, why = self.swap(permission_mode=m); self.assertEqual(d, "deny"); self.assertIn("cannot be asked", why)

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
        h = self.text(self.hist); self.assertEqual(h.count("confirmed by you"), 3); self.assertNotIn("did not see", h)

    def test_a_dropped_limit_is_labelled(self):
        self.start(); self.say("The export must also work with 2 GB files.")
        d, why = self.edit({"file_path": "GOAL.md", "content": "# Goal\n\n- Make the CSV export faster.\n- The export must also work with 2 GB files.\n"}, tool="write")
        self.assertEqual(d, "ask"); self.assertIn("own proposal", why.split("Removes:")[1])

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
        for c in ("cat GOAL.md", "git add GOAL.md", "cp GOAL.md backup.md", "grep x GOAL.md > out.txt", "pytest", "rm sub/GOAL.md", "echo > docs/MYGOAL.md", "rm GOAL.md.bak", "tee log < GOAL.md", "git commit -m 'rm of old GOAL.md'", "git checkout main"):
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


if __name__ == "__main__":
    unittest.main()
