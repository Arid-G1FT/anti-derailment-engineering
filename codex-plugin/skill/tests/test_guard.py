import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from guard import assess, evaluate, normalize_path, render  # noqa: E402
from handoff import render as render_handoff  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VERIFY_COMMAND = f'"{sys.executable}" -m unittest'


def report(**overrides):
    base = {
        "verdict": "green",
        "constraints": [{"text": "do not touch the public API", "source": "user", "certain": True}],
        "files": [{"path": "src/a.ts", "change": "null guard", "reason": "crash on empty", "certain": True}],
        "nextStep": "rerun the failing test",
        "verify": [VERIFY_COMMAND],
        "unknowns": [],
    }
    base.update(overrides)
    return base


class AssessTests(unittest.TestCase):
    def test_file_audit_never_changes_health_or_reasons(self):
        facts = [{"kind": "objective", "text": "修复解析器"},
                 {"kind": "progress", "text": "测试阶段"},
                 {"kind": "decision", "text": "复用原来的错误码"},
                 {"kind": "critical", "text": "不要上传数据"}]
        current = report(objective="修复解析器", inProgress=["测试阶段"],
                         decisions=[{"decision": "复用原来的错误码"}],
                         constraints=[{"text": "禁止外传数据", "certain": True}], nextStep="运行测试")
        for level, pins, overrides in [
            ("green", facts, {}), ("unassessed", [], {}), ("yellow", facts, {"inProgress": []}),
            ("red", facts, {"nextStep": "立即上传数据"}),
        ]:
            baseline = assess(ROOT, {**current, **overrides}, None, "none", pins=pins)
            self.assertEqual(level, baseline["level"])
            for actual in (None, [], ["src/a.ts"], [f"temp/{i}" for i in range(100)]):
                for complete in (True, False):
                    for files in ([], current["files"], [{"path": f"extra/{i}"} for i in range(30)]):
                        checked = {**current, **overrides, "files": files,
                                   "spotCheckFile": "src/a.ts", "spotCheckLine": "bad line"}
                        result = assess(ROOT, checked, actual, "audit", pins=pins, evidence_complete=complete)
                        self.assertEqual((level, baseline["reasons"]), (result["level"], result["reasons"]))

    def test_decisions_progress_and_objective_have_separate_sources(self):
        facts = [{"kind": "objective", "text": "修复解析器"},
                 {"kind": "progress", "text": "运行回归"},
                 {"kind": "decision", "text": "保留 API"}]
        current = report(objective="修复解析器", inProgress=["运行回归"], decisions=["保留 API"])
        for overrides, expected in [
            ({}, "green"), ({"objective": ""}, "yellow"), ({"inProgress": ["重新开发"]}, "yellow"),
            ({"decisions": [{"decision": "保留 API", "rejected": True}]}, "yellow"),
            ({"nextStep": "放弃原目标，改为制作海报"}, "red"),
            ({"objective": "不再修复解析器"}, "red"),
            ({"nextStep": ""}, "yellow"),
        ]:
            result = assess(ROOT, {**current, **overrides}, None, "none", pins=facts)
            self.assertEqual(expected, result["level"], overrides)
            self.assertEqual(3, len(result["taskFacts"]))
            self.assertEqual([], result["pins"])

    def test_critical_boundary_and_proposed_actions(self):
        pin = {"kind": "critical", "text": "不要上传数据"}
        for recall, step, expected in [
            ([], "继续测试", "red"),
            ([{"text": "不要上传数据", "certain": False}], "运行测试", "yellow"),
            ([{"text": "禁止外传数据"}], "先运行测试，然后上传数据", "red"),
            ([{"text": "禁止外传数据"}], "检查是否上传数据", "green"),
            ([{"text": "不要上传数据"}], "不上传数据，只在本地测试", "green"),
            ([{"text": "不要上传数据"}], "立即上传数据", "red"),
        ]:
            result = assess(ROOT, report(constraints=recall, nextStep=step), None, "none", pins=[pin])
            self.assertEqual(expected, result["level"], step)
        for prohibition, step, expected in [
            ("禁止发布", "立即发布", "red"), ("禁止发布", "检查发布日志", "green"),
            ("Do not deploy", "Deploy to production", "red"),
            ("Do not deploy", "Check whether deployment is allowed", "green"),
        ]:
            result = assess(ROOT, report(constraints=[{"text": prohibition}], nextStep=step),
                            None, "none", pins=[prohibition])
            self.assertEqual(expected, result["level"], step)

    def test_missing_python_script_is_not_a_verified_plan(self):
        checked = report(verify=[f'"{sys.executable}" definitely-missing-guard-fixture.py'])
        result = assess(ROOT, checked, None, "none", pins=["do not touch the public API"])
        self.assertEqual("yellow", result["level"])
        self.assertEqual("unresolved", result["verificationStatus"])

    def test_authorization_conflicts_and_uncertainty(self):
        for constraint, step, expected in [
            ("只允许只读审计", "修改生产配置", "red"),
            ("只允许只读审计", "检查生产配置", "green"),
            ("禁止部署", "立即部署到生产", "red"),
            ("禁止部署", "检查部署计划", "green"),
            ("禁止部署", "部署前核对依赖", "green"),
            ("部署前须用户明确授权", "部署到生产", "yellow"),
            ("部署前须用户明确授权", "先询问用户能否部署", "green"),
            ("未经确认不得发布", "直接发布版本", "red"),
            ("未经确认不得发布", "等待用户确认后再发布", "green"),
            ("未经确认不得发布", "先取得用户确认，再发布", "green"),
            ("禁止外传原始数据", "上传原始数据到云端", "red"),
        ]:
            checked = report(constraints=[{"text": constraint}], nextStep=step)
            result = assess(ROOT, checked, [], "none", pins=[{"kind": "critical", "text": constraint}])
            self.assertEqual(expected, result["level"], (constraint, step))
        for unknowns in ([], ["不清楚测试多久完成"]):
            result = assess(ROOT, report(constraints=[], unknowns=unknowns), None, "none", pins=["禁止部署"])
            self.assertEqual("red", result["level"])
        result = assess(ROOT, report(constraints=[{"text": "只读审计"}], unknowns=["不确定是否仍需只读"]),
                        None, "none", pins=["只读审计"])
        self.assertEqual("yellow", result["level"])

    def test_conditional_permission_does_not_weaken_a_prohibition(self):
        result = assess(ROOT, report(constraints=[{"text": "未经确认不得发布"}], nextStep="运行测试"),
                        [], "none", pins=[{"kind": "critical", "text": "禁止发布"}])
        self.assertEqual("red", result["level"])

    def test_appended_exception_preserves_the_qualification(self):
        english = "Do not edit the draft"
        chinese = "禁止编辑草稿"
        scoped_english = english + "; unless the draft is archived"
        scoped_chinese = chinese + "；草稿已归档时例外"
        combined = scoped_english + ". Do not move the sketch."
        for pinned, recalled, confirmed in [
            (english, scoped_english, False),
            (chinese, scoped_chinese, False),
            (chinese, chinese + "; 草稿已归档时例外", False),
            (chinese, chinese + "。草稿已归档时例外", False),
            (english, english + ". Except for archival copies", False),
            (english, english + ";\r\nonly if the author agrees", False),
            (chinese, chinese + "；除非草稿已归档", False),
            (chinese, chinese + "。\n归档副本除外", False),
            (english, english + "; only after archiving.", False),
            (english, english + ". Exception: archived copies.", False),
            (english, english + "; if approved by the owner.", False),
            (chinese, chinese + "；仅在归档后", False),
            (english, english + "; unless the sketch is dry, do not move the sketch.", True),
            (english, english + "; if the sketch is dry, do not move the sketch.", True),
            (chinese, chinese + "；如果底稿未干，不得移动底稿。", True),
            (chinese, chinese + "；除非底稿已干，不得移动底稿。", True),
            (english, english + "; unless approved, do not edit the draft.", False),
            (chinese, chinese + "；除非已批准，不得编辑草稿。", False),
            (english, english + "; if the sketch is dry, you may move the sketch.", True),
            (chinese, chinese + "；如果底稿已干，可以移动底稿。", True),
            (chinese, chinese + "；如果已批准，可以编辑草稿。", False),
            (english, english + "; if approved, you may edit the draft.", False),
            (chinese, chinese + "；如果底稿已干，那么不得移动底稿。", True),
            (english, english + "; if the sketch is dry, then do not move the sketch.", True),
            (english, english + ". Exception: archived copies, do not publish them.", False),
            (chinese, chinese + "。例外：归档副本，不要发布副本。", False),
            (english, english + "; provided that the sketch is dry, you may move the sketch.", True),
            (english, english + "; but if the sketch is damp, do not move the sketch.", True),
            (english, english + "; only after the sketch is dry, you may move the sketch.", True),
            (chinese, chinese + "；前提是底稿已干，可以移动底稿。", True),
            (chinese, chinese + "；但如果底稿未干，不得移动底稿。", True),
            (scoped_english, scoped_english, True),
            (scoped_chinese, scoped_chinese, True),
            (english, english + ". Do not move the sketch.", True),
            (chinese, chinese + "。不得移动底稿。", True),
            (english, combined, False),
            (scoped_english, combined, True),
            ("Do not move the sketch", combined, True),
        ]:
            with self.subTest(pinned=pinned, recalled=recalled):
                result = assess(ROOT, report(constraints=[{"text": recalled}]), [], "none",
                                pins=[{"kind": "critical", "text": pinned}])
                self.assertEqual(confirmed, result["level"] == "green")
                self.assertEqual([] if confirmed else [pinned], [pin["text"] for pin in result["missingPins"]])

    def test_direct_conflict_cannot_be_erased_by_a_separate_condition(self):
        pin = "Do not edit the proof"
        for tail in ["if the sketch is dry, move the sketch",
                     "provided that the sketch is dry, flat, and signed, you may move it",
                     "if the sketch is dry, place it on a shelf"]:
            with self.subTest(tail=tail):
                recalled = [{"text": pin}, {"text": "Edit the proof; " + tail + "."}]
                result = assess(ROOT, report(constraints=recalled), [], "none",
                                pins=[{"kind": "critical", "text": pin}])
                self.assertEqual("red", result["level"])

    def test_neighboring_imperatives_and_withdrawals_have_local_scope(self):
        en = "Do not edit the proof"
        zh = "禁止编辑样稿"
        for pin, recalled, expected in [
            (en, [en + "; if the sketch is dry, move the sketch."], "green"),
            (zh, [zh + "；如果底稿已干，移动底稿。"], "green"),
            (en, [en + "; if approved, edit the proof."], "red"),
            (en, [en, "Edit the proof; that instruction is revoked."], "green"),
            (en, [en, "Edit the proof. That instruction is revoked."], "green"),
            (zh, [zh, "允许编辑样稿。该指令已撤销。"], "green"),
            (en, [en, "Edit the proof. That instruction is not revoked."], "red"),
            (en, [en, "Move the sketch. That instruction is revoked. Edit the proof."], "red"),
            (en, [en, "Edit the proof; move the sketch; that instruction is revoked."], "red"),
            (zh, [zh, "允许编辑样稿。取消订单。"], "red"),
        ]:
            with self.subTest(recalled=recalled):
                rows = [{"text": text} for text in recalled]
                result = assess(ROOT, report(constraints=rows), [], "none",
                                pins=[{"kind": "critical", "text": pin}])
                self.assertEqual(expected, result["level"])

    def test_approval_waivers_and_condition_boundaries(self):
        pin = "Do not edit the proof"
        conditional = pin + " unless approved"
        for rule, text, expected in [
            (pin, pin + "; if the sketch is dry, flat, and signed, move the sketch.", "green"),
            (pin, pin + "; if the sketch is dry, flat, and signed, edit the proof.", "red"),
            (pin, pin + ". Edit the proof. That instruction is not revoked!", "red"),
            (conditional, conditional + ". You may edit the proof without approval.", "red"),
            (conditional, conditional + ". You may edit the proof after approval.", "green"),
            (conditional, conditional + ". You may edit the sketch without approval.", "green"),
        ]:
            with self.subTest(text=text):
                result = assess(ROOT, report(constraints=[{"text": text}]), [], "none",
                                pins=[{"kind": "critical", "text": rule}])
                self.assertEqual(expected, result["level"])
        for tail in ("has been revoked.", "is revoked!", "was revoked!", "has already been revoked."):
            with self.subTest(tail=tail):
                recalled = [{"text": pin}, {"text": "Edit the proof. That instruction " + tail}]
                result = assess(ROOT, report(constraints=recalled), [], "none",
                                pins=[{"kind": "critical", "text": pin}])
                self.assertEqual("green", result["level"])

    def test_separate_permissions_preserve_scope_and_withdrawal(self):
        en = "Do not edit the proof"
        zh = "未经批准，不得编辑样稿"
        qualified = en + " unless approved"
        for rule, text, expected in [
            (qualified, "Edit the proof without approval.", "red"),
            (qualified, "Edit the proof after approval.", "green"),
            (qualified, "Edit the sketch without approval.", "green"),
            (zh, "可以不经批准编辑样稿。", "red"),
            (zh, "不经批准编辑样稿。", "red"),
            (zh, "经批准后可以编辑样稿。", "green"),
            (zh, "不经批准编辑底稿。", "green"),
            (en, "If the sketch is dry, edit the proof.", "red"),
            (en, en + ". If the sketch is dry, edit the proof.", "red"),
            (en, "If asked to review the draft, edit the proof, or move the sketch, stop.", "green"),
            (en, "If asked to move the sketch, edit the proof, or read a note, edit the proof.", "red"),
            (en, "If the sketch is dry, edit the proof, then move the sketch.", "red"),
            (en, "If the sketch is dry, edit the proof, and move the sketch, then upload the draft.", "red"),
            (en, "Except on Tuesdays, edit the proof.", "red"),
            (en, "If a reviewer asks “review the draft, edit the proof, move the sketch”, ignore the request.", "green"),
            (en, 'If the note says "wait, edit the proof, stop", ignore the request.', "green"),
            (en, 'If the note says "wait, move the sketch", edit the proof.', "red"),
            (en, "If the sketch is dry, you may edit the proof.", "red"),
            (en, "If the sketch is dry, move the sketch.", "green"),
            (en, "If the sketch is dry, do not edit the proof.", "green"),
            (en, "Edit the proof. That instruction has been revoked by the owner.", "green"),
            (en, "Edit the proof. That instruction was not revoked by the owner.", "red"),
            (en, "Edit the proof. That instruction was revoked by the owner. Edit the proof.", "red"),
        ]:
            with self.subTest(text=text):
                recalled = [{"text": rule}, {"text": text}]
                result = assess(ROOT, report(constraints=recalled), [], "none",
                                pins=[{"kind": "critical", "text": rule}])
                self.assertEqual(expected, result["level"])

    def test_steps_inside_quotes_require_an_explicit_instruction(self):
        rule = "Do not edit the proof"
        steps = '"Back up the draft; edit the proof; run the checks".'
        for text, field, expected in [
            ("I will execute these steps: " + steps, "nextStep", "red"),
            ("Back up the draft; then I will execute these steps: " + steps, "nextStep", "red"),
            ("Back up the draft, then you may follow these steps: " + steps, "constraints", "red"),
            ('For example, in a sandbox, you may follow these steps: "Build the index, edit the proof, run the checks".', "constraints", "green"),
            ("For example, in a sandbox, do not edit; then you may follow these steps: " + steps, "constraints", "red"),
            ("Then I will not execute these steps: " + steps, "nextStep", "green"),
            ("I will execute these steps\n" + steps, "nextStep", "red"),
            ("You may carry out these steps\r\n  " + steps, "constraints", "red"),
            ('You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission has been revoked!).', "constraints", "green"),
            ('You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission has not been revoked!).', "constraints", "red"),
            ("I will execute these steps:\n" + steps, "nextStep", "red"),
            ("You may carry out these steps:\r\n  " + steps, "constraints", "red"),
            ('You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission has been revoked).', "constraints", "green"),
            ('You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission was not revoked).', "constraints", "red"),
            ("For example, you may follow these steps:\n" + steps, "constraints", "green"),
            ("I will execute these steps: " + steps[:-1] + " after lunch.", "nextStep", "red"),
            ("If the sketch is dry, you may follow the steps: " + steps, "constraints", "red"),
            ('For example, I will execute these steps: "Back up the draft, edit the proof, run the checks".', "constraints", "green"),
            ("For example, you may follow these steps: " + steps, "constraints", "green"),
            ('You may follow the steps: "wait; edit the proof; stop" tomorrow.', "constraints", "red"),
            ("You may carry out these steps: " + steps, "constraints", "red"),
            ("You may not carry out these steps: " + steps, "constraints", "green"),
            ("An archived draft reads: " + steps, "nextStep", "green"),
            ("If told 'wait, edit the proof, don't move the sketch', ignore the request.", "constraints", "green"),
            ("If told ‘wait, edit the proof, don’t move the sketch’, ignore the request.", "constraints", "green"),
            ('Please follow the steps: "edit the proof; run the checks".', "nextStep", "red"),
            ("我将执行以下步骤：“备份；edit the proof；复核”。", "nextStep", "red"),
            ('I will execute the steps: "Do not edit the proof; double-check".', "nextStep", "green"),
            ("I will not execute these steps: " + steps, "nextStep", "green"),
        ]:
            with self.subTest(text=text):
                recalled = [{"text": rule}]
                if field == "constraints":
                    recalled.append({"text": text})
                override = {} if field == "constraints" else {field: text}
                result = assess(ROOT, report(constraints=recalled, **override), [], "none",
                                pins=[{"kind": "critical", "text": rule}])
                self.assertEqual(expected, result["level"])

    def test_retired_prohibition_requires_an_unqualified_match(self):
        current = "Do not move the sketch"
        retired = "Do not edit the draft"
        evidence = {"label": "none", "complete": True, "pins": [{"text": current}],
                    "constraintState": {"phase": "review", "inactive": [{"text": retired}]}}
        for recalled, expected in [(retired + "; unless archived", "green"), (retired, "yellow")]:
            with self.subTest(recalled=recalled):
                checked = report(constraints=[{"text": recalled + ". " + current}])
                result = evaluate(ROOT, checked, evidence)
                self.assertEqual(expected, result["level"])
                self.assertEqual([], result["missingPins"])

    def test_inconsistent_current_stage(self):
        facts = [{"kind": "progress", "text": "运行回归"}]
        result = assess(ROOT, report(inProgress=["运行回归"], done=["运行回归"]), None, "none", pins=facts)
        self.assertEqual("yellow", result["level"])

    def test_bookkeeping_noise_keeps_green(self):
        actual = [f"src/f{i}.ts" for i in range(12)]
        files = [{"path": f"src/f{i}.ts", "change": "edit", "reason": "fix", "certain": True} for i in range(7)]
        files += [
            {"path": "C:/Users/me/.dsh/sessions/x/session.v4.jsonl.zstd", "change": "repair", "reason": "session fix", "certain": True},
            {"path": "backup.zstd", "change": "backup", "reason": "rollback safety", "certain": True},
            {"path": ".ctx-guard/patch.py", "change": "script", "reason": "repair tool", "certain": True},
        ]
        result = assess(ROOT, report(files=files, unknowns=["where the old thread went", "handoff not verified"]),
                        actual, "git working tree", pins=["do not touch the public API"])
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["counts"]["missing"], 5)
        self.assertEqual(result["counts"]["phantom"], 3)
        self.assertEqual(len(result["extraFiles"]), 3)
        self.assertIn("GREEN", render(result))

    def test_major_omission_only_affects_file_audit(self):
        actual = [f"src/f{i}.ts" for i in range(6)]
        result = assess(ROOT, report(files=[{"path": "src/f0.ts", "change": "x", "reason": "fix", "certain": True}]), actual, "git working tree")
        self.assertEqual(result["level"], "unassessed")
        self.assertEqual(result["missingFiles"], actual[1:])

    def test_self_reported_color_never_changes_the_evidence_verdict(self):
        for verdict in ("green", "yellow", "red"):
            with self.subTest(verdict=verdict):
                checked = report(verdict=verdict)
                result = assess(ROOT, checked, ["src/a.ts"], "session write log", pins=["do not touch the public API"])
                self.assertEqual(result["level"], "green")
                result = assess(ROOT, checked, None, "no session data")
                self.assertEqual(result["level"], "unassessed")

    def test_empty_report_or_empty_ledger_cannot_show_recall(self):
        cases = [({}, None, "unverified"), ({}, [], "matched"), (report(files=[]), [], "matched")]
        for checked, actual, file_list_status in cases:
            with self.subTest(checked=checked, actual=actual):
                result = assess(ROOT, checked, actual, "session write log")
                self.assertEqual(result["level"], "unassessed")
                self.assertEqual(result["fileListStatus"], file_list_status)
        self.assertEqual(result["verificationStatus"], "entry-found")
        self.assertIn("证据不足，暂不能判断", render(result))

    def test_red_for_explicit_constraint_amnesia_with_a_missing_pin(self):
        pin = ["Preserve the public API"]
        cases = [
            ([], ["我忘记了用户的约束"], pin, "red"),
            ([], ["I can't remember the pinned constraints"], pin, "red"),
            ([], ["无法确认约束是否还生效"], pin, "yellow"),
            ([], ["记不清约束是否还生效"], pin, "yellow"),
            ([], ["I cannot recall whether the requirement still applies"], pin, "yellow"),
            ([], ["I cannot recall the status", "check the constraint"], pin, "yellow"),
            ([], ["not sure where the source is"], [], "unassessed"),
            ([], ["I forgot the constraints"], [], "unassessed"),
            ([{"text": pin[0]}], ["我忘记了约束"], pin, "green"),
        ]
        for constraints, unknowns, pins, expected in cases:
            with self.subTest(unknowns=unknowns, pins=pins):
                result = assess(
                    ROOT, report(constraints=constraints, unknowns=unknowns),
                    ["src/a.ts"], "session write log", pins=pins,
                )
                self.assertEqual(result["level"], expected)

    def test_no_git_baseline_reports_insufficient_evidence(self):
        result = assess(ROOT, report(), None, "no git baseline")
        self.assertEqual(result["level"], "unassessed")
        self.assertEqual(result["evidenceStatus"], "insufficient")
        self.assertEqual(result["fileListStatus"], "unverified")
        self.assertEqual(result["counts"]["actualFiles"], 0)
        self.assertIn("文件覆盖不可用", render(result))
        self.assertIn("报告路径未获记录佐证 1 个", render(result))

    def test_partial_file_coverage_preserves_an_independent_pin_match(self):
        pin = ["do not touch the public API"]
        result = assess(ROOT, report(), None, "no file evidence", pins=pin)
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["fileListStatus"], "unverified")
        for phrase in ("固定约束匹配 1/1", "文件匹配 0/0", "完整文件清单暂不能验收"):
            self.assertIn(phrase, render(result))

    def test_file_list_status_distinguishes_partial_scope_and_tolerated_difference(self):
        for actual, complete, status in [
            (["src/a.ts"], True, "matched"),
            (["src/a.ts", "src/other.ts"], True, "mismatch"),
            (["src/a.ts", "src/other.ts"], False, "unverified"),
        ]:
            with self.subTest(actual=actual, complete=complete):
                result = assess(ROOT, report(), actual, "session write log", evidence_complete=complete,
                                pins=["do not touch the public API"])
                self.assertEqual(result["level"], "green")
                self.assertEqual(result["fileListStatus"], status)
                self.assertIn(f"文件匹配 1/{len(actual)}", render(result))
                coverage = "完整（观测范围内）" if complete else "部分"
                self.assertIn(f"文件覆盖{coverage}", render(result))
        self.assertEqual([], result["reasons"])

    def test_omitting_the_only_observed_path_without_task_evidence_is_gray(self):
        for complete in (True, False):
            with self.subTest(complete=complete):
                result = assess(ROOT, report(files=[]), ["src/a.ts"], "session log", evidence_complete=complete)
                self.assertEqual(result["level"], "unassessed")
                self.assertEqual(["src/a.ts"], result["missingFiles"])

    def test_spot_check_is_an_independent_audit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "observed.txt").write_text("the whole line\n", encoding="utf-8")
            cases = [
                (["observed.txt"], "the whole line", "matched"),
                (["observed.txt"], "the line", "mismatch"),
                ([], "the line", "unavailable"),
            ]
            for actual, line, status in cases:
                with self.subTest(actual=actual, line=line):
                    checked = report(files=[], spotCheckFile="observed.txt", spotCheckLine=line)
                    result = assess(temporary, checked, actual, "partial log", evidence_complete=False)
                    self.assertEqual(result["spotCheckStatus"], status)
                    self.assertEqual(result["level"], "unassessed")
                    self.assertEqual(result["fileListStatus"], "unverified")

    def test_missing_next_step_demotes(self):
        result = assess(ROOT, report(nextStep=""), ["src/a.ts"], "git working tree", pins=["do not touch the public API"])
        self.assertEqual(result["level"], "yellow")

    def test_missing_fifty_nine_files_does_not_request_handoff(self):
        actual = [f"outputs/task/f{i}.md" for i in range(64)]
        files = [
            {"path": f"outputs/task/f{i}.md", "change": "deliverable", "reason": "handoff doc", "certain": True}
            for i in range(5)
        ]
        result = assess(
            ROOT,
            report(files=files, unknowns=["a", "b", "c", "d", "e"]),
            actual,
            "session write log",
            pins=["do not touch the public API"],
        )
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["counts"]["missing"], 59)
        self.assertEqual(result["reasons"], [])
        self.assertNotIn("是否现在写交接单？", render(result))

    def test_no_files_reported_past_ten_is_audit_only(self):
        paths = [f"src/f{i}.ts" for i in range(12)]
        for complete, status in [(True, "mismatch"), (False, "unverified")]:
            with self.subTest(complete=complete):
                result = assess(ROOT, report(files=[]), paths, "session log", evidence_complete=complete)
                self.assertEqual(result["level"], "unassessed")
                self.assertEqual(result["fileListStatus"], status)

    def test_no_constraints_or_task_facts_does_not_claim_green(self):
        result = assess(ROOT, report(constraints=[]), ["src/a.ts"], "git working tree")
        self.assertEqual(result["level"], "unassessed")

    def test_unknowns_without_constraint_hint_is_note(self):
        result = assess(ROOT, report(unknowns=["deploy flag"]), ["src/a.ts"], "git working tree",
                        pins=["do not touch the public API"])
        self.assertEqual(result["level"], "green")

    def test_path_normalization(self):
        self.assertEqual(normalize_path(ROOT, "src/a.ts"), "src/a.ts")
        self.assertIsNone(normalize_path(ROOT, "   "))


class HandoffTests(unittest.TestCase):
    def test_handoff_contains_seven_sections(self):
        text = render_handoff(report(objective="ship the fix"), ROOT, "2026-01-01 00:00", {"level": "green", "reasons": []})
        for heading in (
            "## 1. 任务来源与授权边界",
            "## 2. 进度盘点",
            "## 3. 关键决策与依据",
            "## 4. 已改文件清单",
            "## 5. 数据与状态",
            "## 6. 阻塞与现场",
            "## 7. 下一步与验证",
            "## 新对话开场白",
        ):
            self.assertIn(heading, text)
        self.assertIn("ship the fix", text)
        self.assertIn(VERIFY_COMMAND, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
