"""Keep proposal examples out of current goals and preserve owner sections (#217)."""
import unittest

import test_withdraw
import natural_task

PROPOSAL = "Proposal:\nNew task: Prepare a packing list."
LIVE = "Never edit current.txt."
FRESH = "New task: Prepare a timetable."


class EnglishProposal(unittest.TestCase):
    def test_proposal_block_does_not_switch_or_supply_a_rule(self):
        for text in (
            PROPOSAL, PROPOSAL.replace("Proposal:", "Proposal:\nExample:"),
            PROPOSAL.replace("Proposal:", "  PROPOSAL ： ").replace("\n", "\r\n\r\n"),
            PROPOSAL + "\n\n" + LIVE,
            "## " + PROPOSAL + "\n### Current task\n" + FRESH,
            'Proposal:\n“Sample\nCurrent request:\n' + FRESH + '”',
            "Proposal:\nNext task: Prepare a packing list.",
            "Proposal:\nExample:\nNever edit phantom.txt.",
        ):
            with self.subTest(text=text):
                self.assertEqual(natural_task.owned_scope(text), (None, []))

    def test_separate_owner_request_keeps_its_source_and_scope(self):
        for text, source, switched in (
            (PROPOSAL, None, False),
            (LIVE + "\n" + PROPOSAL, "note#1", False),
            (PROPOSAL + "\nCurrent request:\n" + LIVE, "note#4", False),
            (PROPOSAL + "\nCurrent requirements:\nOnly during review:\n" + LIVE, None, False),
            (FRESH + "\n" + LIVE + "\n" + PROPOSAL, "note#2", True),
            (PROPOSAL + "\nCurrent task:\n" + FRESH + "\n" + LIVE, "note#5", True),
        ):
            with self.subTest(text=text):
                hook = test_withdraw.LocalReview()
                hook.setUp()
                self.addCleanup(hook.doCleanups)
                hook.ask("Please prepare the schedule.", "goal")
                hook.ask("Never edit retired.txt.", "rule")
                hook.ask("Progress: Clay-47 checked.", "progress")
                hook.ask(text, "note")
                draft = hook.event("UserPromptSubmit", prompt="guard card export")["systemMessage"]
                self.assertIn("timetable" if switched else "schedule", draft)
                self.assertNotIn("packing list", draft)
                for token in ("retired.txt", "rule#1", "Clay-47"):
                    self.assertEqual(token in draft, not switched, token)
                if source:
                    self.assertIn(source, draft)
                hook.event("SessionStart", source="compact")
                for file in ("retired.txt", "current.txt", "free.txt"):
                    gate = hook.event("PreToolUse", tool_name="Edit", tool_use_id=file, tool_input={"file_path": file})
                    deny = not switched and file == "retired.txt" or source and file == "current.txt"
                    self.assertEqual(gate.get("hookSpecificOutput", {}).get("permissionDecision"),
                                     "deny" if deny else None, file)

    def test_example_headings_do_not_reopen_an_owner_section(self):
        for title in ("History:", "Proposal:"):
            example = title + "\nExample:\n\n    Current request:\n    "
            switch = example + "New task: Prepare a packing list."
            for text in (switch, example + "Never edit phantom.txt.",
                         switch.replace("    ", "\t"), switch.replace("    ", ""),
                         switch.replace("    ", "  ").replace("\n", "\r\n")):
                with self.subTest(text=text):
                    self.assertEqual(natural_task.owned_scope(text), (None, []))
            for text, offset in (
                (switch + "\nCurrent request:\n" + LIVE, 5),
                (title + "\n  Example:\n    Draft\n  Current request:\n" + LIVE, 4),
                (title + "\nNew task: Prepare a packing list.\n  Current request:\n" + LIVE, 3),
            ):
                with self.subTest(text=text):
                    self.assertEqual(natural_task.owned_scope(text), (None, [(LIVE, offset)]))

    def test_example_never_replaces_a_confirmed_veto(self):
        for title in ("History:", "Proposal:"):
            hook = test_withdraw.LocalReview()
            hook.setUp()
            self.addCleanup(hook.doCleanups)
            hook.ask("Please prepare the schedule.", "goal")
            hook.ask("Never edit retired.txt.", "rule")
            hook.ask(title + "\nExample:\n    Current task:\n    New task: Prepare a packing list."
                     "\n    Never edit phantom.txt.\nCurrent request:\n" + LIVE, "note")
            draft = hook.event("UserPromptSubmit", prompt="guard card export")["systemMessage"]
            for text in ("schedule", "rule#1", "note#7"):
                self.assertIn(text, draft)
            for text in ("packing list", "phantom.txt"):
                self.assertNotIn(text, draft)
            hook.event("SessionStart", source="compact")
            for file in ("retired.txt", "current.txt", "phantom.txt"):
                gate = hook.event("PreToolUse", tool_name="Edit", tool_use_id=file, tool_input={"file_path": file})
                self.assertEqual(gate.get("hookSpecificOutput", {}).get("permissionDecision"),
                                 None if file == "phantom.txt" else "deny")

    def test_real_switch_after_proposal_is_independent(self):
        hook = test_withdraw.LocalReview()
        hook.setUp()
        self.addCleanup(hook.doCleanups)
        hook.ask("Please prepare the schedule.", "goal")
        hook.ask(PROPOSAL, "note")
        hook.ask("New task: Prepare a proposal.", "fresh")
        draft = hook.event("UserPromptSubmit", prompt="guard card export")["systemMessage"]
        self.assertIn("Prepare a proposal", draft)
        self.assertNotIn("schedule", draft)
        self.assertNotIn("packing list", draft)
