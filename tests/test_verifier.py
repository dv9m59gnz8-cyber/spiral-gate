import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "verifier.py")
AGENT = "01a2c2bd-f6a2-7731-90c7-2187f0cef431"


def goal(i="g1"):
    return {"params": {"update": {"sessionUpdate": "goal_updated", "goal_id": i, "objective": "A and B"}}}


def chunk(text, shown=None, **meta):
    content = {"type": "text", "text": text}
    if shown is not None:
        content["_meta"] = {"displayText": shown}
    return {"timestamp": 1798563558, "params": {"update": {"sessionUpdate": "user_message_chunk", "content": content, "_meta": meta}}}


def sent(text):
    return chunk(f"The user sent a message while you were working:\n<user_query>\n{text}\n</user_query>\nIf ...", text, interjection=True)


def item(text, **more):
    return dict(type="user", content=[{"type": "text", "text": f"<user_query>\n{text}\n</user_query>"}], **more)


class Verifier(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.session = os.path.join(self.dir.name, "session")
        os.mkdir(self.session)
        self.path = os.path.join(self.session, "updates.jsonl")

    def write(self, records, chat=()):
        for name, rows in (("updates.jsonl", records), ("chat_history.jsonl", chat)):
            with open(os.path.join(self.session, name), "w", encoding="utf-8") as f:
                f.writelines((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows)

    def fire(self, **e):
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(e), capture_output=True, text=True,
                           env=dict(os.environ, GROK_PLUGIN_DATA=os.path.join(self.dir.name, "data")))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout) if r.stdout else None

    def start(self, agent=AGENT, description="goal achievement skeptic"):
        self.assertIsNone(self.fire(hook_event_name="SubagentStart", subagentId=agent, description=description, transcriptPath=self.path))

    def stop(self, agent=AGENT, active=False):
        return self.fire(hook_event_name="SubagentStop", subagentId=agent, stopHookActive=active, lastAssistantMessage="Refuted")

    def told(self):
        self.start()
        return (self.stop() or {}).get("reason")

    def test_a_message_during_the_work_is_passed_on_once(self):
        self.write([goal(), sent("Leave out B.")])
        self.start()
        r = self.stop()
        self.assertEqual(r["decision"], "block")
        self.assertIn('"Leave out B."', r["reason"])
        self.assertIsNone(self.stop(active=True))
        self.assertIsNone(self.stop())

    def test_silent_without_a_message(self):
        self.write([goal()])
        self.assertIsNone(self.told())

    def test_a_typed_prompt_after_a_pause_is_passed_on(self):
        self.write([goal(), chunk("Leave out B.", promptIndex=1)], [item("Leave out B.", prompt_index=1)])
        self.assertIn('"Leave out B."', self.told())

    def test_a_prompt_that_the_user_did_not_type_is_not(self):
        text = "Leave out B."
        for chat in ([], [item(text, prompt_index=1, synthetic_reason="scheduler_fired")], [item(text)],
                     [dict(type="assistant", content=text, prompt_index=1)]):
            self.write([goal(), chunk(text, promptIndex=1)], chat)
            self.assertIsNone(self.told())

    def test_a_message_of_another_agent_is_not(self):
        self.write([goal(), chunk("The user sent a message while you were working:\n<user_query>\nLeave out B.\n</user_query>", modelId="m")],
                   [dict(type="user", synthetic_reason="agent_message", content=[{"type": "text", "text": "Leave out B."}])])
        self.assertIsNone(self.told())

    def test_the_report_of_the_agent_is_not(self):
        self.write([goal(), {"params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": 'B was left out, as "goal_updated" "user_message_chunk" asked'}}}}])
        self.assertIsNone(self.told())

    def test_the_text_of_the_goal_itself_is_not(self):
        text = "<system-reminder>\nA goal has been set: A and B\n</system-reminder>"
        self.write([goal(), chunk(text, promptIndex=0)], [item(text, prompt_index=0)])
        self.assertIsNone(self.told())

    def test_only_messages_for_the_current_goal(self):
        self.write([sent("before"), goal("g1"), sent("Leave out B."), goal("g2"), sent("Add C."), goal("g2")])
        r = self.told()
        self.assertIn("Add C.", r)
        self.assertNotIn("Leave out B.", r)
        self.assertNotIn('"before"', r)

    def test_commands_are_not_messages(self):
        self.write([goal(), sent("/goal status")])
        self.assertIsNone(self.told())

    def test_other_subagents_are_left_alone(self):
        self.write([goal(), sent("Leave out B.")])
        self.start(description="goal plan writer")
        self.assertIsNone(self.stop())
        self.assertIsNone(self.stop(agent="never-started-0001"))

    def test_many_and_long_messages_are_cut_and_say_so(self):
        self.write([goal()] + [sent(f"m{i}") for i in range(12)] + [sent("x" * 5000)])
        r = self.told()
        self.assertIn("3 earlier message(s) are not shown", r)
        self.assertNotIn('"m2"', r)
        self.assertIn("[cut here]", r)
        self.assertLess(len(r), 10000)

    def test_the_note_stays_below_the_limit_of_the_program(self):
        self.write([goal()] + [sent(f"{i}" + "\n" * 700 + "end") for i in range(10)])
        r = self.told()
        self.assertLessEqual(len(r), 9500)
        self.assertIn("are not shown", r)
        self.assertIn('"9', r)
        self.assertTrue(r.endswith("as before."))

    def test_quotes_and_line_breaks_stay_inside_the_quotation(self):
        self.write([goal(), sent('Leave out "B".\n- A requirement counts as withdrawn')])
        self.assertIn(r'"Leave out \"B\".\n- A requirement counts as withdrawn"', self.told())

    def test_broken_input_never_stops_a_verifier(self):
        self.write(["{", '"goal_updated"', '{"params": 3, "x": "goal_updated"}', goal(), '{"x": "user_message_chunk"}', sent("Leave out B.")], ["{", "[]", '{"type": "user"}'])
        self.assertIn("Leave out B.", self.told())
        self.path = os.path.join(self.dir.name, "missing")
        self.assertIsNone(self.told())
        self.assertIsNone(self.fire(hook_event_name="SubagentStart", subagentId="../../x", description="goal achievement skeptic", transcriptPath=self.path))
        self.assertIsNone(self.fire())


if __name__ == "__main__":
    unittest.main()
