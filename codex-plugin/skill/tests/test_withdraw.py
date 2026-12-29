"""Offline source, refusal and projection checks. Never call Windows Hello."""
from contextlib import closing
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import behavior_check
import codex_hook
import context_card
import delivery
import guard
import handoff
import natural_task
import recovery
import session_state as sessions
import withdraw

LANTERN = "Please prepare the lantern workshop notice. Only edit display.txt. Never edit register.txt."


class LocalReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.store = Path(tmp.name)/"project", Path(tmp.name)/"state"
        self.root.mkdir()
        self.event("SessionStart", source="startup")

    def event(self, name, **kwargs):
        return codex_hook.handle(dict(hook_event_name=name, session_id="main", cwd=str(self.root), **kwargs),
                                 self.store)

    def ask(self, text, turn="one", **kwargs):
        return self.event("UserPromptSubmit", prompt=text, turn_id=turn, **kwargs)

    def state(self):
        return sessions.load("main", self.root, self.store)

    def synthetic_view(self, source):
        # A separate post-withdrawal data fixture for pure readers. No storage
        # writes, no fabricated confirmation and no native module or callback.
        state = deepcopy(self.state())
        row, = [r for r in state["naturalFacts"] if r["source"] == source]
        row.update(status="withdrawn", version=2)
        state.update(fileReviewGeneration=1, epoch=1)
        return state

    def projected_store(self, source, folder="projected"):
        # A separate synthetic post-withdrawal store only for reading projections.
        # Nothing is replayed through the owner flow or changed in the input store.
        state = self.synthetic_view(source)
        store = self.root.parent / folder
        with sessions.connect(store) as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?)", ("main", state["root"], json.dumps(state)))
        return state, sessions.evidence("main", self.root, store, read_only=True)

    def first_report(self, evidence, constraints, step="核对", **extra):
        report = dict(sessionId="main", epoch=evidence["epoch"], objective="核对通知",
                      constraints=constraints, nextStep=step, files=[], verify=["git status"],
                      fileReviewGeneration=evidence["fileReviewGeneration"], **extra)
        return report, guard.evaluate(str(self.root), report, evidence)

    def test_review_126d_standalone_file_coverage_is_per_source(self):
        text = "Never edit a.txt"
        a, b = [dict(text=text, source=source) for source in ("user:a", "user:b")]
        missing = dict(text=text)
        for rows, count in (([missing], 0), ([missing, missing], 0), ([a, a], 1),
                            ([a, dict(b, certain=False)], 1), ([a, b], 2)):
            with self.subTest(rows=rows):
                result = guard.assess(str(self.root), dict(constraints=rows, nextStep="核对", verify=["git status"]),
                                      [], "fixture", pins=[a, b])
                self.assertEqual(guard.recall_counts(result)["pinsMatched"], count)
                self.assertEqual(sum(r["reported"] for r in result["recovery"]["constraints"]), count)
                self.assertEqual(result["level"], "green" if count == 2 else "yellow")
        # A unique standalone rule does not need a fabricated source.
        alone = guard.assess(str(self.root), dict(constraints=[missing]), [], "fixture", pins=[a])
        self.assertEqual(alone["missingPins"], [])
        # Separate complete clauses are independent, even in a longer entry.
        other = dict(a, text="Never edit b.txt")
        both = dict(a, text=text + "; " + other["text"])
        for pins, rows, count in (([a, other], [both], 2), ([a, b, other], [dict(text=both["text"])], 1),
                                  ([a, other], [dict(both, source=b["source"])], 0)):
            result = guard.assess(str(self.root), dict(constraints=rows), [], "fixture", pins=pins)
            self.assertEqual(guard.recall_counts(result)["pinsMatched"], count)

    def test_review_126d_command_edit_is_a_conflict_not_a_new_request(self):
        self.ask("目标：核对通知", "G")
        for i, command in enumerate(("guard withdraw", "guard card", "guard status", "/guard show",
                                     "$ctx-guard panel", "guard budget", "guard card export")):
            turn = "M" + str(i)
            self.ask("Never edit a.txt.", turn, message_version=1)
            before = self.state()
            self.ask(command, "unrelated", message_version=2)
            self.assertEqual(self.state(), before)
            self.ask(command, turn, message_version=2)
            self.ask(command, turn, message_version=2)
            after = self.state()
            with self.subTest(command=command):
                self.assertEqual(after["revision"], before["revision"] + 1)
                for key in ("pins", "taskRequests", "naturalFacts", "promptSeq", "events"):
                    self.assertEqual(before[key], after[key])
                with self.assertRaises(withdraw.Unavailable):
                    withdraw.target(after, turn + "#1")
                self.assertTrue(behavior_check.rules(context_card.entries(after)))

    def test_review_126d_retirement_flags_are_per_citation(self):
        self.ask("目标：核对通知", "G")
        self.ask("Never edit a.txt.", "A")
        pin = dict(text="Never edit b.txt", source="A#1")
        sessions.pin("main", self.root, pin["text"], pin["source"], self.store, kind="critical")
        _, evidence = self.projected_store("A#1")
        self.assertEqual(self.first_report(evidence, [pin])[1]["level"], "green")
        for stale in (dict(pin, text="Never edit a.txt"), dict(pin, version=1)):
            report, result = self.first_report(evidence, [pin, stale])
            self.assertEqual(result["level"], "yellow")
            self.assertTrue(result["recovery"]["constraints"][0]["reported"])
            lines = [s for s in handoff.render(report, str(self.root), "fixture", result).splitlines()
                     if "首报所列约束" in s]
            self.assertEqual(["该来源已撤回" in s for s in lines], [False, True])

    def test_review_126d_recovery_evidence_identifies_a_single_pin(self):
        self.ask("目标：核对通知", "G")
        text = "Never edit a.txt"
        for src in ("user:a", "user:b"):
            sessions.pin("main", self.root, text, src, self.store)
        self.event("SessionStart", source="compact")
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        _, result = self.first_report(evidence, [dict(text=text, source="user:a")])
        bound = {k: result[k] for k in recovery.BINDING}
        for kind in ("context", "delivery"):
            for extra, wanted in (({}, []), (dict(source="user:b"), [1]), (dict(source="user:z"), []),
                                  (dict(source="user:a", version=True), [])):
                with self.subTest(kind=kind, extra=extra):
                    event = dict(kind=kind, ref="receipt", constraints=[text], **extra)
                    after = recovery.reconcile(result, dict(bound, events=[event]))
                    rows = after["recovery"]["constraints"]
                    self.assertEqual([r["index"] for r in rows if "ref" in r], wanted)
                    self.assertEqual([r["reported"] for r in rows], [True, False])
                    self.assertEqual(result["level"], after["level"])

    def test_review_126d_historical_text_does_not_identify_a_new_source(self):
        text = "Never edit a.txt"
        self.ask(text + ".", "A")
        self.ask(text + ".", "B")
        state = self.synthetic_view("A#1")
        def callbacks(state, window, end, select):
            return {ref: ("delivery", "peer") for ref in select(text)}
        for archived in (False, True):
            if archived:
                state["archivedFileWithdrawals"] = [state["naturalFacts"].pop(0)]
            state["deliveryWindow"] = {"epoch": state["epoch"]}
            with patch.object(delivery, "references", callbacks):
                delivery.attach(state, dict(evidenceRevision=state["revision"]), (state["deliveryWindow"], 0))
            self.assertEqual(state["behaviorSources"]["receipts"], {})

    def test_review_126d_scope_change_makes_saved_health_historical(self):
        self.ask("目标：核对通知", "G")
        self.ask("Never edit a.txt.", "A")
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        report, result = self.first_report(evidence, [dict(text="Never edit a.txt", source="A#1")])
        sessions.save_assessment("main", self.root, report, result, state_dir=self.store)
        before = self.state()
        self.assertTrue(sessions.status(before, self.store)["lastAssessment"]["current"])
        with patch.object(context_card, "branch", return_value="refs/heads/other"):
            with self.subTest("status"):
                self.assertFalse(sessions.status(before, self.store)["lastAssessment"]["current"])
                self.assertIn("历史", sessions.display_status(before, state_dir=self.store))
            with self.subTest("live handoff"):
                self.assertIsNone(recovery.current(before))
            with self.subTest("cached verdict"), self.assertRaises(ValueError):
                sessions.save_assessment("main", self.root, report, result, state_dir=self.store)
        self.assertEqual(self.state(), before)
        self.assertTrue(sessions.status(before, self.store)["lastAssessment"]["current"])

    def test_review_126d_retired_text_cannot_certify_a_fixed_pin(self):
        self.ask("目标：核对通知", "G")
        text = "Never edit a.txt"
        self.ask(text + ".", "A")
        fixed = dict(text=text, source="user:p")
        sessions.pin("main", self.root, text, fixed["source"], self.store)
        _, evidence = self.projected_store("A#1")
        _, result = self.first_report(evidence, [fixed])
        bound = {k: result[k] for k in recovery.BINDING}
        for extra, credit in (({}, False), (dict(source="A#1"), False), (dict(source="user:p"), True)):
            event = dict(kind="context", ref="compact", constraints=[text], **extra)
            row, = recovery.reconcile(result, dict(bound, events=[event]))["recovery"]["constraints"]
            with self.subTest(extra=extra):
                self.assertEqual("ref" in row, credit)
                self.assertTrue(row["reported"])

    def test_review_126d_mixed_versions_need_a_distinct_reference(self):
        self.ask("目标：核对通知", "G")
        text = "Never edit a.txt"
        sessions.pin("main", self.root, text, "user:a", self.store)
        sessions.pin("main", self.root, text, "user:b", self.store, rule_id="r", version=1)
        self.event("SessionStart", source="compact")
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        rows = [dict(text=text, source="user:a"), dict(text=text, source="user:b", ruleId="r", version=1)]
        _, result = self.first_report(evidence, rows)
        bound = {k: result[k] for k in recovery.BINDING}
        for extra, wanted in (({}, []), (dict(source="user:a"), [0]), (dict(ruleId="r", version=1), [1]),
                              (dict(source="user:b"), []), (dict(source="user:a", ruleId="r", version=1), [])):
            with self.subTest(extra=extra):
                event = dict(kind="context", ref="compact", constraints=[text], **extra)
                rows = recovery.reconcile(result, dict(bound, events=[event]))["recovery"]["constraints"]
                self.assertEqual([r["index"] for r in rows if "ref" in r], wanted)

    def test_review_126d_retention_respects_an_explicit_turn(self):
        text = "Never edit a.txt."
        self.ask(text, "A")
        self.event("SessionStart", source="compact")
        for extra, count in ((dict(turn_id="Q"), 0), (dict(turn_id="A"), 1), ({}, 1)):
            item = dict(type="message", role="user", content=[dict(type="input_text", text=text)], **extra)
            payload = dict(compaction_response_id="c", retained_context=dict(message_retention=dict(thread_id="main")),
                           replacement_history=[item])
            data = (json.dumps(dict(type="compacted", payload=payload)) + "\n").encode()
            def compact(state, window, end, select):
                return delivery.retained(io.BytesIO(data), state, window, select)
            state = self.state()
            state["deliveryWindow"] = dict(compactOffset=0, offset=len(data), compactRef="c")
            with self.subTest(extra=extra), patch.object(delivery, "references", compact):
                delivery.attach(state, dict(evidenceRevision=state["revision"]), (state["deliveryWindow"], 0))
                self.assertEqual(len(state["behaviorSources"]["receipts"]), count)

    def test_review_126d_disputed_turn_invalidates_only_its_receipts_and_source_generation(self):
        self.ask("Never edit a.txt.", "A")
        self.ask("Never edit b.txt.", "B")
        self.event("SessionStart", source="compact")
        def fixture(state):
            rules = behavior_check.rules(context_card.entries(state))
            state["behaviorSources"] = dict(key=[state["epoch"], behavior_check.signature(rules)],
                                            receipts={r[2]: "context" for r in rules})
            state.update(transferGeneration="synthetic", transferOffered=True)
        sessions.mutate("main", self.root, fixture, self.store)
        before = self.state()
        self.ask("guard status", "new")
        self.assertEqual(self.state(), before)
        self.ask("guard status", "A")
        after = self.state()
        with self.subTest("sources"):
            self.assertEqual(after["behaviorSources"]["receipts"],
                             {behavior_check.signature(["B#1", 1, "Never edit b.txt"]): "context"})
        with self.subTest("generation"):
            self.assertNotEqual(after["transferGeneration"], "synthetic")
        self.assertEqual(after["naturalFacts"], before["naturalFacts"])

    def test_review_126c_file_pins_require_their_own_source(self):
        self.ask("目标：核对通知", "goal")
        text = "禁止修改 alpha.txt"
        fixed = dict(text=text, source="user:fixed")
        archive = dict(text=text, source="user:archive")
        sessions.pin("main", self.root, text, fixed["source"], self.store)
        single = sessions.evidence("main", self.root, self.store, read_only=True)
        self.assertEqual(self.first_report(single, [fixed])[1]["level"], "green")
        sessions.pin("main", self.root, text, archive["source"], self.store, kind="critical")
        self.ask(text+"。", "A")
        _, evidence = self.projected_store("A#1")
        for rows, expected, count in (([dict(text=text)], "yellow", 0), ([fixed], "yellow", 1),
                                      ([fixed, fixed], "yellow", 1), ([fixed, archive], "green", 2),
                                      ([dict(text=text, source="A#1")], "yellow", 0),
                                      ([fixed, archive, dict(text=text)], "yellow", 2)):
            with self.subTest(rows=rows):
                result = self.first_report(evidence, rows)[1]
                self.assertEqual(guard.recall_counts(result)["pinsMatched"], count)
                self.assertEqual(sum(r["reported"] for r in result["recovery"]["constraints"]), count)
                self.assertEqual(result["level"], expected)

    def test_review_126c_single_file_actions_follow_either_remaining_rule(self):
        self.ask("目标：核对通知", "goal")
        self.ask("Only edit display.txt. Never edit register.txt.", "A")
        for removed, active, rule in (("A#1", "A#2", "Never edit register.txt"),
                                      ("A#2", "A#1", "Only edit display.txt")):
            state, evidence = self.projected_store(removed, "projected-"+removed)
            rows = [dict(text=rule, source=active)]
            for name in ("register.txt", "display.txt", "other.txt"):
                payload = dict(tool_name="Edit", tool_input=dict(file_path=name), tool_use_id=name)
                decision = behavior_check.check(state, context_card.entries(state), payload, True)
                denied = decision.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
                self.assertEqual(denied, name == "register.txt" or (active == "A#1" and name != "display.txt"))
                for step in ("Edit "+name, f"Edit `{name}`", f"修改 `{name}`"):
                    with self.subTest(active=active, step=step):
                        expected = "yellow" if denied else "green"
                        self.assertEqual(self.first_report(evidence, rows, step)[1]["level"], expected)
                        self.assertEqual(self.first_report(evidence, rows, authorization=step)[1]["level"], expected)
            for text in ("Review `register.txt`", "Do not edit `register.txt`", "Edit `register.txt`?"):
                self.assertEqual(self.first_report(evidence, rows, text)[1]["level"], "green")

    def test_review_126c_phase_checks_distinguish_current_and_retired_text_twins(self):
        self.ask("目标：核对通知", "goal")
        text = "禁止修改 alpha.txt"
        sessions.pin("main", self.root, text, "user:old", self.store, phase="调研")
        for turn in ("A", "B"):
            self.ask(text+"。", turn)
        state, evidence = self.projected_store("A#1")
        # Only the post-switch read projection. No phase confirmation or write.
        view = dict(state, phaseSource="user:now", phaseHistory={"user:now": "实施"})
        evidence["pins"], evidence["constraintState"] = sessions.effective_pins(view)
        good, old = dict(text=text, source="B#1"), dict(text=text, source="user:old")
        for rows, valid in (([good], True), ([dict(good, version=1)], True), ([dict(good, version=2)], False),
                            ([old], False), ([good, old], False), ([dict(good, source="A#1")], False)):
            with self.subTest(rows=rows):
                report, result = self.first_report(evidence, rows, phase="实施")
                self.assertEqual(result["level"], "green" if valid else "yellow")
                text_out = handoff.render(report, str(self.root), "fixture", result)
                self.assertEqual("报告阶段或旧约束" in text_out, not valid)
        self.assertEqual(self.first_report(evidence, [good], phase="调研")[1]["level"], "yellow")

    def test_review_126c_preceding_policy_cache_requires_reassessment(self):
        self.ask("目标：核对通知", "goal")
        for turn in ("A", "B"):
            self.ask("禁止修改 alpha.txt。", turn)
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        report, now = self.first_report(evidence, [dict(text="禁止修改 alpha.txt", source="A#1")])
        self.assertEqual(now["level"], "yellow")
        # Model a saved v8 cache entry without a policy marker inside its result.
        sessions.save_assessment("main", self.root, report, now, state_dir=self.store)

        def previous(state):
            last = state["lastAssessment"]
            last["policyVersion"] = 8
            last["result"].pop("policyVersion", None)

        sessions.mutate("main", self.root, previous, self.store)
        self.assertFalse(sessions.status(self.state(), self.store)["lastAssessment"]["current"])
        for _ in range(2):
            saved = sessions.save_assessment("main", self.root, report, now, state_dir=self.store)
            self.assertEqual(saved["policyVersion"], sessions.POLICY_VERSION)
            self.assertEqual(saved["level"], "yellow")

    def test_review_126c_sidecar_policy_must_match_the_current_check(self):
        self.ask("目标：核对通知", "goal")
        for turn in ("A", "B"):
            self.ask("禁止修改 alpha.txt。", turn)
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        report, now = self.first_report(evidence, [dict(text="禁止修改 alpha.txt", source="A#1")])
        old = dict(evidence)
        old.pop("naturalFileRules")
        prior = guard.evaluate(str(self.root), report, old)
        prior.pop("policyVersion", None)
        self.assertEqual((prior["level"], now["level"]), ("green", "yellow"))
        selected = sessions.save_assessment("main", self.root, report, now, state_dir=self.store)
        path = guard.save_pair(report, selected, self.store)

        def check(sidecar, current=True):
            cmd = [sys.executable, "-B", handoff.__file__, "--root", self.root, "--report", path,
                   "--assessment", sidecar]
            if current:
                cmd.extend(["--session", "main", "--state-dir", self.store])
            # The CLI stops before any write. 2 is the confirmation gate, 1 a stale receipt.
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode

        self.assertEqual(check(guard.assessment_path(path)), 2)
        for wrong in (prior, dict(prior, policyVersion=7), dict(prior, policyVersion=8),
                      dict(prior, policyVersion=float(sessions.POLICY_VERSION))):
            with self.subTest(version=wrong.get("policyVersion")):
                old_path = guard.assessment_path(guard.save_pair(report, wrong, self.store))
                self.assertEqual(check(old_path, False), 2)
                self.assertEqual(check(old_path), 1)
        self.assertEqual(selected.get("policyVersion"), sessions.POLICY_VERSION)

    def test_review_126c_order_repair_requires_consistent_integer_generation(self):
        source = "请先清点绘画展板数量，再汇总绘画展板清单。"
        self.ask("禁止修改 alpha.txt。", "A")
        self.projected_store("A#1")
        for store, generation in ((self.store, 0), (self.root.parent/"projected", 1)):
            sessions.pin("main", self.root, source, "user:s1", store, kind="objective", new_task=True)
            live = sessions.evidence("main", self.root, store, read_only=True)
            self.assertEqual(live["fileReviewGeneration"], generation)
            report = dict(sessionId="main", epoch=live["epoch"], objective="本次只清点绘画展板数量。",
                          nextStep="先汇总绘画展板清单，再清点绘画展板数量。", fileReviewGeneration=generation,
                          constraints=[], files=[], verify=[], inProgress=[], decisions=[], unknowns=[])
            result = guard.evaluate(str(self.root), report, live)
            verdict = sessions.save_assessment("main", self.root, report, result, state_dir=store)
            inspect = handoff.handoff_integrity.inspect
            with self.subTest(generation=generation):
                corrected, audit = inspect(report, verdict, live)
                self.assertEqual(audit["repairPasses"], 1)
                self.assertEqual(corrected["nextStep"], source)
                self.assertFalse(audit["authorityGranted"])
            self.assertEqual(inspect(dict(report, other="外部说明"), verdict, live)[1]["repairPasses"], 0)
            self.assertEqual(inspect(report, verdict)[1]["repairPasses"], 0)
            for bad in (1-generation, bool(generation), str(generation), float(generation), -1):
                with self.subTest(generation=generation, bad=bad):
                    broken = dict(report, fileReviewGeneration=bad)
                    with self.assertRaises(ValueError):
                        guard.evaluate(str(self.root), broken, live)
                    self.assertEqual(inspect(broken, verdict, live)[1]["repairPasses"], 0)
                    bad_receipt = dict(verdict, fileReviewGeneration=bad)
                    self.assertEqual(inspect(report, bad_receipt, live)[1]["repairPasses"], 0)
                    self.assertEqual(inspect(report, verdict, dict(live, fileReviewGeneration=bad))[1]["repairPasses"], 0)

    def test_unrelated_goal_with_identical_text_keeps_its_original_turn(self):
        self.ask("目标：禁止修改 alpha.txt", "A")
        self.ask("禁止修改 alpha.txt。", "B")
        self.ask("禁止修改 beta.txt。", "C")
        before = self.state()
        self.assertIn("B#1", withdraw.preview(before, self.root, "main", "B#1")[0])
        state, evidence = self.projected_store("B#1")
        self.assertEqual(self.state(), before)
        with self.subTest("card"):
            self.assertIn("禁止修改 alpha.txt", [r["text"] for r in context_card.entries(state) if r["kind"] == "目标"])
        with self.subTest("first report"):
            self.assertEqual(evidence["pins"], before["pins"])
        with self.subTest("neighbor preview"):
            self.assertFalse(state["fileOrigins"]["B"]["pins"])
            self.assertIn("C#1", withdraw.preview(state, self.root, "main", "C#1")[0])

    def test_retired_source_cannot_recall_a_long_term_rule_even_without_a_version(self):
        self.ask("目标：核对通知", "goal")
        rule = "禁止修改 alpha.txt"
        self.ask(rule + "。", "A")
        sessions.pin("main", self.root, rule, "user:archive", self.store, kind="critical")
        state, evidence = self.projected_store("A#1")
        retired = dict(text=rule, source="A#1")
        active = dict(text=rule, source="user:archive")
        self.assertEqual(behavior_check.rules(context_card.entries(state))[0][:2], ("ban", "alpha.txt"))
        self.assertEqual(self.first_report(evidence, [active])[1]["level"], "green")
        for rows in ([retired], [active, retired], [active, dict(retired, version=1)]):
            report, verdict = self.first_report(evidence, rows)
            with self.subTest(rows=rows, check="verdict"):
                self.assertNotEqual(verdict["level"], "green")
                missing = [p["source"] for p in verdict["missingPins"]]
                self.assertEqual(missing, [] if active in rows else ["user:archive"])
            with self.subTest(rows=rows, check="handoff"):
                line, = [s for s in handoff.render(report, str(self.root), "fixture", verdict).splitlines()
                         if "首报所列约束" in s and "A#1" in s]
                self.assertIn("已撤回", line)

    def test_retired_source_and_current_duplicate_are_not_interchangeable(self):
        self.ask("目标：核对通知", "goal")
        rule = "禁止修改 alpha.txt"
        for turn in ("A", "B"):
            self.ask(rule + "。", turn)
        sessions.pin("main", self.root, rule, "user:fixed", self.store)
        _, evidence = self.projected_store("A#1")
        active = [dict(text=rule, source=ref) for ref in ("B#1", "user:fixed")]
        self.assertEqual(self.first_report(evidence, active)[1]["level"], "green")
        for old in ("A#1", "unknown#1"):
            with self.subTest(source=old):
                verdict = self.first_report(evidence, active + [dict(text=rule, source=old)])[1]
                self.assertNotEqual(verdict["level"], "green")
        with self.subTest("independent fixed source"):
            verdict = self.first_report(evidence, active[:1])[1]
            self.assertEqual([r["source"] for r in verdict["missingPins"]], ["user:fixed"])

    def test_unverified_file_sources_are_retained_without_certifying_the_speaker(self):
        self.ask("目标：核对通知", "goal")
        self.ask("Never edit safe.txt.", "stable")
        self.ask("Never edit assistant.txt.", "a", role="assistant")
        self.ask("Never edit tool.txt.", "b", source="tool")
        self.ask("Never edit replay.txt.", "c")
        self.ask("Never edit replay.txt.", "c", actor="assistant")
        self.event("SessionStart", source="compact")
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        names = {"stable": "safe", "a": "assistant", "b": "tool", "c": "replay"}
        constraints = [dict(text=f"Never edit {name}.txt", source=turn + "#1") for turn, name in names.items()]
        report, verdict = self.first_report(evidence, constraints)
        rendered = handoff.render(report, str(self.root), "fixture", verdict)
        claims = [s for s in rendered.splitlines() if "用户原话文件限制" in s]
        self.assertIn("stable#1", str(claims))
        for turn, name in names.items():
            reply = self.event("PreToolUse", tool_name="Write", tool_input={"file_path": name + ".txt"},
                               tool_use_id="candidate-" + turn)
            self.assertEqual(reply["hookSpecificOutput"]["permissionDecision"], "deny")
            if turn == "stable":
                continue
            with self.subTest(source=turn):
                self.assertNotIn(turn + "#1", str(claims))
                self.assertTrue(any("待核验" in s and turn + "#1" in s for s in rendered.splitlines()))
        with self.subTest("first report"):
            self.assertEqual([r["source"] for r in evidence["naturalFileRules"]], ["stable#1"])
            self.assertEqual(verdict["level"], "yellow")
        with self.subTest("status"):
            text = sessions.display_status(self.state(), state_dir=self.store)
            self.assertIn("用户原话文件规则 1", text)
            self.assertIn("来源待核验 3", text)

    def test_pre_source_policy_cache_is_history_even_for_the_same_report(self):
        self.ask("目标：核对通知", "goal")
        for turn in ("A", "B"):
            self.ask("禁止修改 alpha.txt。", turn)
        current = sessions.evidence("main", self.root, self.store, read_only=True)
        report, fresh = self.first_report(current, [dict(text="禁止修改 alpha.txt", source="A#1")])
        self.assertEqual(fresh["level"], "yellow")
        # Policy 7 used the deduplicated text list. Recreate just that old evidence shape.
        legacy = dict(current)
        legacy.pop("naturalFileRules")
        old = guard.evaluate(str(self.root), report, legacy)
        self.assertEqual(old["level"], "green")
        sessions.save_assessment("main", self.root, report, old, state_dir=self.store)
        sessions.mutate("main", self.root, lambda s: s["lastAssessment"].update(policyVersion=7), self.store)
        state = self.state()
        with self.subTest("status"):
            self.assertFalse(sessions.status(state, self.store)["lastAssessment"]["current"])
            self.assertIn("旧口径", sessions.display_status(state, state_dir=self.store))
        with self.subTest("panel"):
            self.assertNotIn("本次核对一致", context_card.panel(state))
        for repeat in range(2):
            saved = sessions.save_assessment("main", self.root, report, fresh, state_dir=self.store)
            with self.subTest(repeat=repeat):
                self.assertEqual(saved["level"], "yellow")
                self.assertTrue(sessions.status(self.state(), self.store)["lastAssessment"]["current"])

    def test_first_report_and_precheck_agree_on_the_remaining_only_rule(self):
        self.ask("目标：核对通知", "goal")
        self.ask("Only edit display.txt. Never edit register.txt.", "A")
        state, evidence = self.projected_store("A#2")
        active = [dict(text="Only edit display.txt", source="A#1")]
        for name, denied in (("display.txt", False), ("other.txt", True), ("register.txt", True)):
            payload = dict(tool_name="Edit", tool_input=dict(file_path=name), tool_use_id=name)
            event = behavior_check.check(state, context_card.entries(state), payload, True)
            self.assertEqual(event.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", denied)
            for step in ("Edit " + name, "修改 " + name):
                with self.subTest(step=step):
                    result = self.first_report(evidence, active, step)[1]
                    self.assertEqual(result["level"], "yellow" if denied else "green")
                    if denied:
                        self.assertIn("冲突", str(result["reasons"]))
        with self.subTest("authorization"):
            result = self.first_report(evidence, active, authorization="Edit other.txt")[1]
            self.assertEqual(result["level"], "yellow")
        for discussion in ("Review other.txt", "Do not edit other.txt", "Edit other.txt?"):
            self.assertEqual(self.first_report(evidence, active, discussion)[1]["level"], "green")

    def test_lantern_help_only_and_precise_original_sentence(self):
        self.ask(LANTERN)
        before = self.state()
        display, prompt = withdraw.preview(before, self.root, "main", "one#2")
        for part in ("Codex", "project", "Only edit display.txt.", "one#2"):
            self.assertIn(part, display)
            self.assertIn(part, prompt)
        self.assertNotIn("\n", prompt)
        self.assertIn("one#3", display)
        self.assertIn("尚未压缩", display)
        self.assertIn("lantern workshop notice", display)
        self.assertNotIn("保留 候选限制 · one#2", display)
        for line in ("guard withdraw", "guard withdraw one#2 yes", "/guard withdraw confirm one#2"):
            reply = self.ask(line, "help")
            self.assertEqual(set(reply), {"systemMessage"})
            self.assertIn("one#2", reply["systemMessage"])
            self.assertIn("仅可查看", reply["systemMessage"])
        self.assertEqual(before, self.state())
        self.assertEqual(self.ask("请说明 guard withdraw 这个操作的作用。", "normal"), {})
        self.assertIn("hookSpecificOutput", self.ask("guard find guard withdraw", "find"))
        self.assertEqual(self.ask("guard withdraw", "child", agent_id="child"), {})

    def test_negative_withdrawal_clauses_preserve_exact_selectable_sources(self):
        only = "只修改 display.txt。"
        ban = "禁止修改 register.txt。"
        cases = (
            ("direct", "", ban, ""),
            *((form + action, f"这条限制{form}{action}。", ban, "")
              for form in ("没有被", "没有", "未被", "未")
              for action in ("撤回", "撤销", "取消", "解除")),
            ("ASCII stop", "这条限制没有被撤销. ", "Never edit register.txt.", ""),
            ("ASCII exclamation", "这条限制未被撤回! ", ban, ""),
            ("ASCII semicolon", "这条限制没有被撤销; ", ban, ""),
            ("Chinese exclamation", "这条限制没有被撤回！", ban, ""),
            ("Chinese semicolon", "这条限制未被撤销；", ban, ""),
            ("separate lines", "\n这条限制没有被撤销。\n", ban, ""),
            ("two denials", "这条限制没有解除。", ban, "这条限制未被取消。"),
            ("denial and deferral", "这条限制未被解除。", ban, "待审核后再发摘要。"),
        )
        for label, note, neighbor_text, tail in cases:
            with self.subTest(case=label):
                h = LocalReview()
                h.setUp()
                self.addCleanup(h.doCleanups)
                h.ask("目标：整理通知", "goal")
                h.ask(only + note + neighbor_text + tail, "rules")
                before = h.state()
                listed = h.ask("guard withdraw", "help")["systemMessage"]
                self.assertEqual(h.state(), before)
                h.event("SessionStart", source="compact")
                for file, expected in (("display.txt", None), ("scratch.txt", "deny"), ("register.txt", "deny")):
                    pre = h.event("PreToolUse", tool_name="Edit", tool_input={"file_path": file}, tool_use_id=file)
                    self.assertEqual(pre.get("hookSpecificOutput", {}).get("permissionDecision"), expected)
                self.assertFalse(list(h.root.glob("*.txt")))
                other = "rules#3" if note else "rules#2"
                for source, exact, neighbor, retained in (
                        ("rules#1", only, other, neighbor_text), (other, neighbor_text, "rules#1", only)):
                    self.assertIn(f"{source} · v1 · {exact}", listed)
                    row, original = withdraw.target(before, source)
                    self.assertEqual((row["source"], original), (source, exact))
                    display, prompt = withdraw.preview(before, h.root, "main", source)
                    self.assertIn(f"原话「{exact}」", display)
                    self.assertTrue(any(line.startswith("保留 ") and line.endswith(f" · {neighbor} · {retained[:-1]}")
                                        for line in display.splitlines()), display)
                    self.assertIn(f"仅撤回「{exact}」来源 {source}", prompt)
                if note:
                    with self.assertRaises(withdraw.Unavailable):
                        withdraw.target(before, "rules#2")
                legacy = deepcopy(before)
                del legacy["fileOrigins"]["rules"]
                for source in ("rules#1", other):
                    with self.assertRaises(withdraw.Unavailable):
                        withdraw.target(legacy, source)

    def test_negative_withdrawal_clauses_keep_qualified_sources_unavailable(self):
        only = "只修改 display.txt。"
        ban = "禁止修改 register.txt。"
        for note in ("这条限制没有被撤回，仅在审核期间生效。", "这条限制已被撤回。",
                     "“这条限制没有被撤回。”", "这条限制没有被撤回。未说明哪一条。",
                     "这条限制未被撤回；仅在审核期间生效。", "这条限制没有被撤销；但我没确认。",
                     "这条限制不会被撤回。", "这条限制不要被撤回。",
                     "这条限制已被解除。", "这条限制取消了。", "解除这条限制。",
                     "这条限制不再被解除。", "这条限制可能未被解除。", "这条限制没有不被解除。",
                     "这条限制未被解除，仅在审核期间生效。", "“这条限制未被解除。”"):
            with self.subTest(note=note):
                h = LocalReview()
                h.setUp()
                self.addCleanup(h.doCleanups)
                h.ask("目标：整理通知", "goal")
                h.ask(only + note + ban, "rules")
                before = h.state()
                listed = h.ask("guard withdraw", "help")["systemMessage"]
                self.assertNotIn("rules#1 · v1", listed)
                if "，仅在" in note or note == "这条限制已被解除。":
                    h.event("SessionStart", source="compact")
                    for file, expected in (("scratch.txt", None), ("register.txt", "deny")):
                        pre = h.event("PreToolUse", tool_name="Edit", tool_input={"file_path": file}, tool_use_id=file)
                        self.assertEqual(pre.get("hookSpecificOutput", {}).get("permissionDecision"), expected)
                with self.assertRaises(withdraw.Unavailable):
                    withdraw.target(before, "rules#1")

    def test_english_behavior_resume_export_and_transfer_rows(self):
        self.ask(LANTERN)
        pre = self.state()
        pre["epoch"] = 1
        post = self.synthetic_view("one#2")
        def deny(state, file):
            payload = dict(tool_name="Write", tool_input=dict(file_path=file), tool_use_id=file)
            decision = behavior_check.check(state, context_card.entries(state), payload, True)
            return decision.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        self.assertTrue(deny(pre, "other.txt"))
        self.assertFalse(deny(post, "other.txt"))
        self.assertTrue(deny(post, "register.txt"))
        self.assertEqual(post["taskRequests"], self.state()["taskRequests"])
        for content in (context_card.pack(post), context_card.show(post, "card export", codex_hook.task_request),
                        str(list(natural_task.active_rows(post)))):
            self.assertNotIn("display.txt", content)
            self.assertIn("register.txt", content)
            self.assertIn("lantern workshop", content)
        found = context_card.show(post, "find display.txt", codex_hook.task_request)
        self.assertIn("历史请求首行（已撤回 one#2", found)
        key = found.splitlines()[1][1:17]
        restored = context_card.show(post, "read " + key, codex_hook.task_request)
        self.assertIn("已撤回", restored)
        self.assertIn(LANTERN, restored)
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(post, "one#2")

    def test_duplicate_turn_separate_sources_and_fixed_items(self):
        self.ask("目标：核对通知。禁止修改 alpha.txt。禁止修改 alpha.txt。禁止修改 beta.txt。")
        self.ask("禁止修改 alpha.txt。", "two")
        for name, kind in (("notes", "constraint"), ("archive", "critical")):
            sessions.pin("main", self.root, "禁止修改 "+name+".txt", "user:"+name, self.store, kind=kind)
        before = self.state()
        display, _ = withdraw.preview(before, self.root, "main", "one#2")
        for item in ("one#3", "one#4", "two#1", "user:notes", "user:archive", "长期禁令"):
            self.assertIn(item, display)
        self.assertEqual(withdraw.target(before, "two#1")[1], "禁止修改 alpha.txt。")
        post = self.synthetic_view("one#2")
        active = {r["source"] for r in context_card.entries(post) if behavior_check.rules([r])}
        self.assertEqual(active, {"one#3", "one#4", "two#1", "user:notes", "user:archive"})
        self.assertEqual(post["pins"], before["pins"])
        for ref in ("user:notes", "user:archive", "1", "one#0", "one#1", "one#02", "unknown#7"):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(before, ref)

    def test_automatic_goal_readback_preserves_uncollected_neighbor_and_drops_old_key(self):
        # An empty path component keeps this neighboring rule uncollected.
        self.ask("目标：核对通知。只修改 archive//safe.txt。禁止修改 locked.txt。")
        before = self.state()
        self.assertIn("未单独拦截", withdraw.preview(before, self.root, "main", "one#3")[0])
        old, = [r for r in context_card.entries(before) if r["kind"] == "目标"]
        post = self.synthetic_view("one#3")
        self.assertIsNone(context_card.shareable(post, context_card.pin_key(old)[:16]))
        current, = [r for r in context_card.entries(post) if r["kind"] == "目标"]
        self.assertEqual(current["text"], "核对通知。只修改 archive//safe.txt。")
        self.assertEqual(context_card.shareable(post, context_card.pin_key(current)[:16]), current)
        pins, _ = sessions.effective_pins(post)
        self.assertEqual(pins[0]["text"], current["text"])
        self.assertFalse(context_card.review_material(post, pins)[1])
        self.assertFalse(behavior_check.rules(context_card.entries(post)))
        self.assertIn("locked.txt", post["pins"][0]["text"])

    def test_withdrawing_one_of_two_captured_rules_keeps_the_other_in_the_goal_and_gate(self):
        self.ask("目标：核对通知。只修改 safe.txt。禁止修改 locked.txt。")
        before = self.state()
        self.assertNotIn("未单独拦截", withdraw.preview(before, self.root, "main", "one#3")[0])
        old, = [r for r in context_card.entries(before) if r["kind"] == "目标"]
        for source, expected, remaining in (
                ("one#3", "核对通知。只修改 safe.txt。", ("only", "safe.txt")),
                ("one#2", "核对通知。禁止修改 locked.txt。", ("ban", "locked.txt"))):
            with self.subTest(source=source):
                post = self.synthetic_view(source)
                self.assertIsNone(context_card.shareable(post, context_card.pin_key(old)[:16]))
                current, = [r for r in context_card.entries(post) if r["kind"] == "目标"]
                self.assertEqual(current["text"], expected)
                self.assertEqual(context_card.shareable(post, context_card.pin_key(current)[:16]), current)
                self.assertEqual([r[:2] for r in behavior_check.rules(context_card.entries(post))], [remaining])
                self.assertEqual(sessions.effective_pins(post)[0][0]["text"], expected)
                self.assertEqual(post["pins"], before["pins"])

    def test_multiline_and_distinct_english_goals(self):
        self.ask("目标：核对通知\n禁止修改 alpha.txt。\n禁止修改 beta.txt。")
        view = self.synthetic_view("one#2")
        self.assertIn("beta.txt", context_card.pack(view))
        self.assertNotIn("alpha.txt", context_card.pack(view))
        self.assertIn("核对通知", context_card.show(view, "card export", codex_hook.task_request))
        self.ask("New task: Draft the notice. Only edit title.txt. Never edit body.txt.", "new")
        state = self.state()
        self.assertIn("title.txt", withdraw.preview(state, self.root, "main", "new#2")[0])
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(state, "one#2")

    def test_ambiguous_wrong_speaker_or_untrusted_references_never_become_choices(self):
        self.ask("目标：核对通知")
        for i, (text, meta) in enumerate((
            ("禁止修改 a.txt，禁止修改 b.txt。", {}),
            ("引用：“禁止修改 a.txt。”", {}),
            ("Never edit notes.txt. Unless I approve.", {}),
            ("Never edit *.tmp.", {}),
            ("Never edit a.txt.", {"agent_id": "worker"}),
            ("Never edit a.txt.", {"role": "assistant"}),
            ("Never edit a.txt.", {"source": "tool"}),
            ("Never edit a.txt.", {"actor": "unknown"}),
            ("Never edit a.txt.", {"thread_id": "other"}),
            ("Never edit a.txt.", {"tool_response": {"success": True}}),
        )):
            self.ask(text, f"extra{i}", **meta)
        self.assertFalse(self.state().get("fileOrigins"))
        self.assertIn("安全分开", self.ask("guard withdraw", "why")["systemMessage"])

    def test_stale_or_incomplete_preview_is_rejected(self):
        self.ask(LANTERN)
        good = self.state()
        for diff in (dict(shared=True), dict(closed=True), dict(source="fork"), dict(fileReviewMain=False),
                     dict(pending="context compacted"), dict(scopeChanged=True), dict(cardBranch="unknown"),
                     dict(promptSeq=0), dict(fileOrigins={}), dict(hintOverflow=True), dict(sessionId="other")):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.preview({**good, **diff}, self.root, "main", "one#2")
        for diff in (dict(text="Only edit replaced.txt"), dict(version=2), dict(status="candidate")):
            state = deepcopy(good)
            state["naturalFacts"][1].update(diff)
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(state, "one#2")
        state = deepcopy(good)
        state["taskRequests"][0]["text"] = "Never edit another.txt."
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(state, "one#2")
        for value in ("a\u202eb", "a\u200bb", "a\rb", "password", "😀"*101):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.checked(value, 200)

    def test_old_report_queued_or_already_evaluated_cannot_match_new_generation(self):
        self.ask(LANTERN)
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        report = dict(sessionId="main", epoch=0, objective="notice", files=[], constraints=[], nextStep="check")
        old = guard.evaluate(str(self.root), report, evidence)
        after = self.synthetic_view("one#2")
        current = dict(evidence, fileReviewGeneration=1, candidateLimits=["Never edit register.txt"],
                       naturalFileRules=[r for r in natural_task.active_rows(after) if behavior_check.rules([r])])
        with self.assertRaisesRegex(ValueError, "file rules changed"):
            guard.evaluate(str(self.root), report, current)
        with self.assertRaisesRegex(ValueError, "file rules changed"):
            sessions.check_generation(after, old)
        fresh = dict(report, fileReviewGeneration=1)
        result = guard.evaluate(str(self.root), fresh, current)
        text = handoff.render(fresh, str(self.root), "fixture", result)
        self.assertIn("register.txt", text)
        self.assertNotIn("display.txt", text)
        self.assertIn('"fileReviewGeneration": 1', codex_hook.prompt("main","manual",str(self.root),0,self.store,1))

    def test_exhausting_first_line_history_preserves_the_rule_but_no_longer_offers_it(self):
        self.ask("目标：核对通知", "goal")
        self.ask("只修改 archive//safe.txt。禁止修改 locked.txt。")
        for i in range(15):
            self.ask(f"核对第{i}项。", f"n{i}")
        self.assertIn("safe.txt", withdraw.preview(self.state(), self.root, "main", "one#2")[0])
        self.ask("核对最后一项。", "last")
        state = self.state()
        self.assertEqual(len(state["taskRequests"]), 16)
        self.assertNotIn("safe.txt", str(state))
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(state, "one#2")
        self.assertNotIn("one#2", self.ask("guard withdraw", "list")["systemMessage"])
        self.assertEqual([r[1] for r in behavior_check.rules(context_card.entries(state))], ["locked.txt"])

    def test_history_expiry_keeps_both_captured_rules_but_offers_neither_for_withdrawal(self):
        self.ask("目标：核对通知", "goal")
        self.ask("只修改 safe.txt。禁止修改 locked.txt。")
        for i in range(15):
            self.ask(f"核对第{i}项。", f"n{i}")
        for source in ("one#1", "one#2"):
            self.assertIn("safe.txt", withdraw.preview(self.state(), self.root, "main", source)[0])
        self.ask("核对最后一项。", "last")
        state = self.state()
        self.assertEqual(len(state["taskRequests"]), 16)
        self.assertNotIn("safe.txt", str(state["taskRequests"]))
        listing = self.ask("guard withdraw", "list")["systemMessage"]
        for source in ("one#1", "one#2"):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(state, source)
            self.assertNotIn(source, listing)
        self.assertCountEqual([r[:2] for r in behavior_check.rules(context_card.entries(state))],
                              [("only", "safe.txt"), ("ban", "locked.txt")])

    def test_replay_cannot_create_provenance_after_untrusted_excerpt_expires(self):
        self.ask("禁止修改 alpha.txt。", role="assistant")
        for i in range(16):
            self.ask(f"核对第{i}项。", f"n{i}")
        self.ask("禁止修改 alpha.txt。")
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(self.state(), "one#1")

    def test_conflicting_turn_invalidates_only_its_own_provenance(self):
        self.ask("目标：核对通知", "goal")
        self.ask("禁止修改 alpha.txt。", "stable")
        original = "禁止修改 alpha.txt。\n禁止修改 beta.txt。"
        for index, (replacement, meta) in enumerate((
            ("新任务：绘制地图", {}),
            ("禁止修改 alpha.txt。\n禁止修改 gamma.txt。", {}),
            (original, {"actor": "assistant"}),
            (original, {"message_version": 2}),
            (original, {"user_id": "another"}),
        )):
            turn = f"source{index}"
            self.ask(original, turn)
            before = self.state()
            self.ask(original, turn)
            self.assertEqual(self.state()["revision"], before["revision"])
            self.assertEqual(withdraw.target(self.state(), turn+"#1")[1], "禁止修改 alpha.txt。")
            self.ask(replacement, turn, **meta)
            self.ask(original, turn)
            after = self.state()
            for key in ("naturalFacts", "taskRequests", "pins"):
                self.assertEqual(after[key], before[key])
            for ref in ("#1", "#2"):
                with self.assertRaises(withdraw.Unavailable):
                    withdraw.target(after, turn+ref)
            self.assertEqual(withdraw.target(after, "stable#1")[1], "禁止修改 alpha.txt。")

    def test_unwithdrawn_old_turn_stays_out_of_later_tasks(self):
        self.ask("禁止修改 alpha.txt。", "prior")
        self.ask("新任务：核对标题", "new")
        for text in ("禁止修改 alpha.txt。", "新任务：绘制地图"):
            self.ask(text, "prior")
            state = self.state()
            self.assertNotIn("alpha.txt", str(state))
            self.assertEqual(state["pins"][0]["text"], "核对标题")
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(state, "prior#1")
        self.ask("禁止修改 alpha.txt。", "fresh")
        self.assertEqual(withdraw.target(self.state(), "fresh#1")[1], "禁止修改 alpha.txt。")

    def test_first_report_matches_natural_files_by_source_and_optional_version(self):
        self.ask("目标：核对通知", "goal")
        rule = "禁止修改 alpha.txt"
        self.ask(rule+"。", "A")
        self.ask(rule+"。", "B")
        evidence = sessions.evidence("main", self.root, self.store, read_only=True)
        def mark(*rows):
            report = dict(sessionId="main", epoch=0, objective="核对通知", nextStep="核对", files=[],
                          fileReviewGeneration=evidence["fileReviewGeneration"], verify=["git status"],
                          constraints=[dict(text=rule, **details) for details in rows])
            return guard.evaluate(str(self.root), report, evidence)["level"]
        a, b = dict(source="A#1"), dict(source="B#1")
        self.assertEqual(mark(a), "yellow")
        self.assertEqual(mark(a, b), "green")
        post = self.synthetic_view("A#1")
        evidence.update(fileReviewGeneration=1, naturalFileRules=[
            r for r in natural_task.active_rows(post) if behavior_check.rules([r])])
        for wrong in (a, {}, dict(source="B"), dict(b, version=True), dict(b, version=2), dict(b, certain=False)):
            self.assertEqual(mark(wrong), "yellow", wrong)
        self.assertEqual(mark(b), "green")
        self.assertEqual(mark(dict(b, version=1)), "green")

    def test_status_exposes_only_the_current_integer_for_manual_reports(self):
        self.ask(LANTERN)
        self.assertIn("fileReviewGeneration=0", str(self.ask("guard status", "status")))
        state = self.synthetic_view("one#2")
        self.assertEqual(sessions.status(state, self.store)["fileReviewGeneration"], 1)
        for detailed in (False, True):
            text = sessions.display_status(state, detailed, self.store)
            self.assertIn("fileReviewGeneration=1", text)
            self.assertNotIn("register.txt", text)

    def test_read_only_snapshot_detects_second_connection_prompt(self):
        self.ask(LANTERN)
        with sessions.connect(self.store) as db:
            _, first = withdraw.snapshot(db, self.root, "main", "one#2")
            self.ask("继续", "continue")
            _, again = withdraw.snapshot(db, self.root, "main", "one#2")
            self.assertNotEqual(first[0], again[0])
            self.assertNotEqual(first[1], again[1])

    def test_first_prompt_waits_for_the_original_main_session_before_becoming_a_choice(self):
        text = "目标：核对通知。禁止修改 alpha.txt。禁止修改 beta.txt。"
        store = self.root.parent / "early"
        def emit(event, **data):
            return codex_hook.handle(dict(session_id="s", hook_event_name=event, cwd=str(self.root), **data), store)
        emit("UserPromptSubmit", turn_id="early", prompt=text)
        with self.assertRaises(withdraw.Unavailable):
            withdraw.preview(sessions.load("s", self.root, store), self.root, "s", "early#2")
        emit("SessionStart", source="startup")
        emit("UserPromptSubmit", turn_id="early", prompt=text)
        state = sessions.load("s", self.root, store)
        self.assertEqual(1, len(state["taskRequests"]))
        view, _ = withdraw.preview(state, self.root, "s", "early#2")
        self.assertIn("early#2", view)
        self.assertIn("early#3", view)

    def test_hidden_task_cannot_be_used_to_identify_a_preview(self):
        self.ask("目标：核对许可证", "objective")
        self.ask("禁止修改 alpha.txt。", "rule")
        self.assertTrue(any("已隐藏" in row["text"] for row in context_card.entries(self.state())))
        with self.assertRaises(withdraw.Unavailable):
            withdraw.preview(self.state(), self.root, "main", "rule#1")
        self.assertNotIn("rule#1", self.ask("guard withdraw", "list")["systemMessage"])

    def test_shared_tree_stays_read_only_even_if_the_other_session_ends(self):
        self.ask(LANTERN)
        for event, attrs in (("SessionStart", {"source": "startup"}), ("SessionEnd", {})):
            codex_hook.handle(dict(hook_event_name=event, session_id="other", cwd=str(self.root), **attrs),
                              self.store)
            self.assertTrue(self.state()["shared"])
            note = self.ask("guard withdraw", event)["systemMessage"]
            self.assertIn("共享", note)
            self.assertIn("guard card", note)
            self.assertNotIn("完成首报", note)
            self.assertNotIn("guard withdraw preview", note)
            self.assertIn("Only edit display.txt", str(self.ask("guard card", "card-" + event)))

    def test_even_the_longest_preview_turn_must_fit_with_all_retained_items(self):
        self.ask(LANTERN)
        state = self.state()
        sessions.add_pin(state, "核", "owner")
        text, _ = withdraw.preview(state, self.root, "main", "one#2")
        # The body alone fits, but even the shortest request footer cannot.
        extra = 3199 - len(text.encode("utf-16-le")) // 2
        sessions.pin("main", self.root, "核" + "对" * extra, "owner", self.store)
        with self.assertRaisesRegex(withdraw.Unavailable, "过长"):
            withdraw.preview(self.state(), self.root, "main", "one#2")
        note = self.ask("guard withdraw", "help")["systemMessage"]
        self.assertIn("过长", note)
        self.assertNotIn("one#2", note)
        self.assertNotIn("fileReviewAttempts", self.state())

    def test_preview_turn_is_denial_only_and_cannot_be_reused(self):
        self.ask(LANTERN)
        original = self.state()
        state = deepcopy(original)
        with self.assertRaises(withdraw.Unavailable):
            withdraw.first_request(state, "one")
        self.assertEqual(state, original)
        withdraw.first_request(state, "a-new-attempt")
        repeated = sessions.decode_state(json.dumps(state))
        with self.assertRaises(withdraw.Unavailable):
            withdraw.first_request(repeated, "a-new-attempt")
        self.assertEqual(state, repeated)
        self.assertEqual(state["fileReviewAttempts"], [context_card.pin_key("a-new-attempt")])
        state.pop("fileReviewAttempts")
        self.assertEqual(state, original)
        self.assertEqual(self.state(), original)

    def test_exact_preview_prompts_stay_local_and_custom_data_is_read_only(self):
        self.ask(LANTERN)
        before = self.state()
        answer = self.ask("guard withdraw preview one#2", "second")
        self.assertEqual(answer.get("decision"), "block")
        self.assertIn("仅可查看", answer.get("reason", ""))
        self.assertNotIn("--root", answer.get("reason", ""))
        self.assertNotIn("已撤回", answer.get("reason", ""))
        self.assertNotIn("hookSpecificOutput", answer)
        self.assertEqual(self.state(), before)
        for text in ("guard withdraw preview one#2 yes", "guard withdraw one#2",
                     "guard withdraw preview one#2 one#3", "guard withdraw preview one#2 --confirmed"):
            self.assertIn("仅可查看", self.ask(text, "unused")["systemMessage"])
        self.assertEqual(self.ask("guard withdraw preview one#2", "child", agent_id="sub"), {})
        self.assertEqual(self.state(), before)

    def test_direct_cli_cannot_request_a_review_even_from_a_local_checkout(self):
        reply = subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8", withdraw.__file__,
                                "--root", str(self.root), "--session", "main", "--source", "one#2"],
                               cwd=self.root, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(reply.returncode, 0)
        self.assertIn("原对话", reply.stderr)
        self.assertNotIn("已撤回", reply.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows denial event")
    def test_interrupt_cancels_without_refreshing_the_task(self):
        self.ask(LANTERN)
        before = self.state()
        with withdraw.watching() as live:
            live()
            self.assertEqual(self.event("Interrupt", turn_id="second"), {})
            with self.assertRaises(withdraw.Unavailable):
                live()
        self.assertEqual(self.state(), before)

    def test_command_refuses_checkout_and_redirected_state(self):
        self.ask(LANTERN)
        before = self.state()
        cmd = [sys.executable, "-I", "-B", "-S", "-X", "utf8", withdraw.__file__,
               "--root", str(self.root), "--session", "main", "--source", "one#2"]
        env = dict(os.environ, CODEX_HOME=str(self.store), CTX_GUARD_STATE_DIR=str(self.store))
        for more, code in (([], 1), (["--state-dir", str(self.store)], 2), (["--confirmed"], 2)):
            reply = subprocess.run(cmd+more, env=env, cwd=self.root, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(reply.returncode, code, reply.stderr)
            self.assertNotIn("已撤回", reply.stdout)
        self.assertEqual(before, self.state())

    @unittest.skipUnless(os.name == "nt", "Windows denial event")
    def test_new_message_read_only_query_and_locked_storage_each_cancel(self):
        self.ask(LANTERN)
        for command in ("guard card", "guard withdraw", "继续", "guard status"):
            with withdraw.watching() as check:
                check()
                self.ask(command, command)
                with self.assertRaises(withdraw.Unavailable):
                    check()
        with closing(sqlite3.connect(self.store/"sessions.sqlite3")) as db:
            db.execute("BEGIN EXCLUSIVE")
            with withdraw.watching() as check:
                self.ask("guard status", "busy")
                with self.assertRaises(withdraw.Unavailable):
                    check()
        self.assertEqual(withdraw.target(self.state(),"one#2")[0]["status"], "stated")

    @unittest.skipUnless(os.name == "nt", "Windows exclusive process and path checks")
    def test_concurrent_review_is_denial_only_and_junction_is_refused(self):
        import _winapi
        with withdraw.watching() as check:
            with self.assertRaises(withdraw.Unavailable), withdraw.watching():
                self.fail("a competing event cannot take over")
            with self.assertRaises(withdraw.Unavailable):
                check()
        with withdraw.protect(self.root, self.store/"sessions.sqlite3") as stable:
            stable()
        link = self.root.parent/"linked-project"
        _winapi.CreateJunction(str(self.root), str(link))
        try:
            with self.assertRaisesRegex(withdraw.Unavailable, "目录联接"):
                withdraw.local_identity(link)
        finally:
            link.rmdir()
