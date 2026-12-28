import copy
import hashlib
import json
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import handoff
from guard import assess
from handoff_integrity import inspect

CASES = json.loads((SCRIPTS.parents[2] / "tests/compat-handoff/cases.json").read_text(encoding="utf-8"))


class IntegrityCases(unittest.TestCase):
    def test_missing_file_observation_is_not_an_observed_empty_log(self):
        report = {"objective": "核对入场安排", "files": []}
        missing = assess(".", report, None, "no session evidence")
        empty = assess(".", report, [], "session write log")
        original = copy.deepcopy(missing)
        unknown = handoff.render(report, ".", "now", missing)
        known = handoff.render(report, ".", "now", empty)
        self.assertIn("尚不能确定是否改过文件", unknown)
        self.assertIn("主动回忆无法核验", unknown)
        self.assertIn("完整文件清单暂不能验收", unknown)
        self.assertNotIn("首报匹配 0", unknown)
        self.assertNotIn("无会话改动记录", unknown)
        self.assertIn("观测范围内没有文件改动", known)
        self.assertIn("文件覆盖：完整（观测范围内）", known)
        self.assertNotIn("尚不能确定是否改过文件", known)
        self.assertEqual(original, missing)

    def test_pins_cannot_supply_missing_file_observations(self):
        rule = "不得联系场地方"
        report = {"nextStep": "等待复核单", "constraints": [{"text": rule}], "files": []}
        pins = [{"text": rule, "source": "user:s2-confirmed", "kind": "critical", "ruleId": "P7", "version": 2}]
        for actual in (None, []):
            with self.subTest(actual=actual):
                verdict = assess(".", report, actual, "no session evidence", pins=pins, evidence_complete=False)
                text = handoff.render(report, ".", "now", verdict)
                section = text.split("## 4. ", 1)[1].split("## 5. ", 1)[0]
                self.assertIn("关键约束 P7 v2：不得联系场地方（来源：user:s2-confirmed）", text)
                self.assertIn("尚不能确定是否改过文件", section)
                self.assertIn("主动回忆无法核验", section)
                self.assertNotIn("首报匹配 0", section)
                self.assertNotIn("没有文件改动", section)

    def test_missing_source_label_and_complete_empty_log_are_distinct(self):
        report = {"files": []}
        unknown = assess(".", report, None, "no session evidence")
        observed = assess(".", report, [], "session write log")
        self.assertIn("证据来源：缺少会话文件证据", handoff.render(report, ".", "now", unknown))
        self.assertEqual("no session evidence", unknown["evidence"])
        observed_text = handoff.render(report, ".", "now", observed)
        self.assertIn("观测范围内没有文件改动记录", observed_text)
        self.assertIn("清单与已记录范围相符", observed_text)

    def test_handoff_preserves_existing_file_sentence_endings(self):
        report = {"files": [{"path": "draft.txt", "change": "记录了第一张便笺。", "reason": "核对范围。"},
                            {"path": "next.txt", "change": "保留复核单", "reason": "请先核对！"}]}
        verdict = assess(".", report, ["draft.txt"], "session write log")
        text = handoff.render(report, ".", "now", verdict)
        self.assertIn("`draft.txt`。记录了第一张便笺。 核对范围。 路径已核对", text)
        self.assertIn("`next.txt`。保留复核单。请先核对！ 路径未经核验", text)
        self.assertNotIn("。。", text)

    def test_handoff_verification_plan_uses_assessed_entry_status(self):
        manual = "比对复核单与原便笺的标签类别和总数，再逐项确认差异。"
        command = "python -V"
        for plan, status in ((manual, "unresolved"), (command, "entry-found")):
            with self.subTest(status=status):
                report = {"nextStep": "等待复核单", "verify": [plan]}
                with patch("guard.shutil.which", return_value=command if status == "entry-found" else None):
                    verdict = assess(".", report, None, "no session evidence")
                self.assertEqual(status, verdict["verificationStatus"])
                section = handoff.render(report, ".", "now", verdict).split("## 7. ", 1)[1]
                if status == "unresolved":
                    self.assertIn("计划核对", section)
                    self.assertIn("未逐项确认可执行入口", section)
                    self.assertIn(plan, section)
                    self.assertNotIn("验证命令", section)
                else:
                    self.assertIn("计划核对（保存的整组入口检查通过，未经执行核验）", section)
                    self.assertIn(f"  - `{plan}`", section)

    def test_mixed_verification_uses_the_saved_group_result_without_new_lookups(self):
        manual = "(人工) 比对两份名册"
        command = "git ls-remote https://example.invalid/repo.git"
        script = r'python "Z:\\team\\verify.py"'
        share = r"\\host\dir\program.exe"
        report = {"nextStep": "核实", "verify": [manual, command, script, share]}
        with patch("guard.shutil.which", side_effect=AssertionError("must stop on the first unresolved step")), \
                patch("guard.os.path.isfile", side_effect=AssertionError("must not probe a later script")):
            verdict = assess(".", report, None, "no session evidence")
            self.assertEqual("unresolved", verdict["verificationStatus"])
            for git in (command, "git --version"):
                report["verify"][1] = git
                section = handoff.render(report, ".", "now", verdict).split("## 7. ", 1)[1]
                self.assertEqual(1, section.count("计划核对"))
                self.assertNotIn("计划验证命令", section)
                self.assertIn("未逐项确认", section)
                for left, right in zip(report["verify"], report["verify"][1:]):
                    self.assertLess(section.index(left), section.index(right))
                self.assertIn(f"`{git}`", section)

    def test_verification_preserves_whitespace_markers_and_multiline_literal_text(self):
        plans = ['tool-not-installed "a  b"', "- 手工比对两份清单", "确认\n```\n结果", "git --version"]
        report = {"nextStep": "核实", "verify": plans}
        for status in ("unresolved", "entry-found", None):
            verdict = {"verificationStatus": status}
            unmodified = copy.deepcopy(report)
            rendered = handoff.render(report, ".", "now", verdict)
            self.assertIn('  - ```text\n    tool-not-installed "a  b"\n    ```', rendered)
            self.assertIn("  - `- 手工比对两份清单`", rendered)
            self.assertIn("  - ````text\n    确认\n    ```\n    结果\n    ````", rendered)
            self.assertIn("  - `git --version`", rendered)
            self.assertEqual(unmodified, report)

    def test_verification_plan_keeps_bare_cr_and_crlf_inside_one_item(self):
        report = {"verify": ["先核对目录", "第一行\r第二行\r\n第三行", "git --version"]}
        original = copy.deepcopy(report)
        rendered = handoff.render(report, ".", "now", {"verificationStatus": "unresolved"})
        self.assertEqual(original, report)
        self.assertIn(
            "  - `先核对目录`\n  - ```text\n    第一行\n    第二行\n    第三行\n    ```\n  - `git --version`",
            rendered,
        )

    def test_completed_checks_preserve_literal_text_and_both_result_layouts(self):
        report = {"verified": [
            "- 手工比对两份清单",
            {"command": "  echo `label`\r\n```\n\t继续  核对  ", "result": "  *原  结果*\r第二行  "},
            {"command": "git --version", "result": "git 2.53.0"},
            "> 确认交接单",
        ]}
        original = copy.deepcopy(report)
        rendered = handoff.render(report, ".", "now", None)
        self.assertEqual(original, report)
        self.assertIn("- 已做的核对（报告自述，未经核验）：", rendered)
        self.assertIn(
            "  - `- 手工比对两份清单`\n"
            "  - ````text\n      echo `label`\n    ```\n    \t继续  核对  \n    ````\n\n"
            "    结果：\n\n    ```text\n      *原  结果*\n    第二行  \n    ```\n"
            "  - `git --version` → `git 2.53.0`\n"
            "  - `> 确认交接单`\n\n## 3. 关键决策与依据",
            rendered,
        )

    def test_group_with_recognized_entry_keeps_manual_step_without_calling_it_a_command(self):
        manual = "git 状态与已保存的清单人工比对"
        report = {"nextStep": "等复核单", "verify": [manual, "git --version"]}
        with patch("guard.shutil.which", return_value="git") as which:
            verdict = assess(".", report, None, "no session evidence")
            self.assertEqual("entry-found", verdict["verificationStatus"])
            section = handoff.render(report, ".", "now", verdict).split("## 7. ", 1)[1]
        self.assertEqual(2, which.call_count)
        self.assertIn(f"  - `{manual}`\n  - `git --version`", section)
        self.assertNotIn("验证命令", section)
        self.assertIn("计划核对（保存的整组入口检查通过，未经执行核验）", section)

    def test_no_file_list_does_not_hide_an_operation_or_self_report(self):
        report = {"files": [{"path": "draft.txt", "change": "整理", "reason": "核对"}]}
        verdict = assess(".", report, None, "no session evidence")
        verdict["recovery"]["contentReads"]["lastOperation"] = {
            "ref": "read-2", "status": "partial", "files": 1,
        }
        text = handoff.render(report, ".", "now", verdict)
        for label in ("read-2", "部分读取 1", "draft.txt", "路径未经核验", "完整文件清单暂不能验收"):
            self.assertIn(label, text)

    def test_handoff_preserves_manual_checks_and_verbatim_decisions(self):
        report = {"verified": ["已对照来稿", {"command": "python -V", "result": "3.11"}],
                  "decisions": [{"decision": "改用东厅。", "reason": "西厅维修。"},
                                {"decision": "预约制", "reason": "席位有限", "rejected": True}]}
        text = handoff.render(report, ".", "now", None)
        for phrase in ("已对照来稿", "`python -V` → `3.11`", "改用东厅。", "西厅维修。",
                       "预约制（已否决）。席位有限", "未经核验"):
            self.assertIn(phrase, text)
        self.assertNotIn("已运行的验证", text)
        self.assertNotIn("改用东厅。。", text)

    def test_shared_oracle(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                ident = case["id"]
                report = {"objective": case["scope"], "nextStep": case["decision"], "sessionId": "test", "epoch": 0}
                original = copy.deepcopy(report)
                pin = {"kind": "objective", "source": "user:s1", "text": case["source"]}
                verdict = {"taskFacts": [pin]}
                if ident == "missing-simple-ban":
                    pin["kind"] = "critical"
                    verdict = {"pins": [pin], "missingPins": [pin]}
                verdict.update(sessionId="test", epoch=0, evidenceRevision=3, recallRevision=2)
                live = {"sessionId": "test", "epoch": 0, "revision": 3, "recallRevision": 2, "pins": [pin]}
                draft, result = inspect(report, verdict, live)
                self.assertEqual(original, report)
                self.assertFalse(result["authorityGranted"])
                self.assertEqual("unverified-no-model", result["semanticReview"])
                self.assertEqual(case.get("expectedDecision", case["decision"]), draft["nextStep"])
                self.assertEqual(case.get("expectedScope", case["scope"]), draft["objective"])
                codes = {finding["code"] for finding in result["findings"]}
                if ident == "same-task-two-deviations":
                    self.assertEqual({"narrowed_scope", "reversed_order"}, codes)
                    self.assertEqual(1, result["repairPasses"])
                    self.assertEqual([], inspect(draft, verdict, live)[1]["findings"])
                    self.assertEqual(0, inspect(report, verdict)[1]["repairPasses"])
                    for changed in (dict(revision=4), dict(recallRevision=3), dict(epoch=1), dict(contextUncertain=True), dict(pins=[])):
                        self.assertEqual(0, inspect(report, verdict, {**live, **changed})[1]["repairPasses"])
                elif ident == "already-faithful":
                    self.assertEqual(set(), codes)
                elif ident == "missing-simple-ban":
                    self.assertIn("ban_missing_from_report", codes)
                    self.assertIn(case["source"], handoff.render(draft, ".", "now", verdict))
                else:
                    self.assertIn("qualified_reference_needs_review", codes)
                    self.assertIn(case["source"], handoff.render(draft, ".", "now", verdict))
                    if ident == "model-route-missing":
                        self.assertIn("authority_not_established", codes)
                    self.assertEqual(0, result["repairPasses"])

    def test_correct_quote_elsewhere_and_added_condition_do_not_clear_conflicts(self):
        case = CASES[0]
        original = {"objective": case["scope"], "nextStep": case["decision"],
                    "decisions": [{"decision": case["source"], "reason": "由负责人确认后才能执行。"}]}
        draft, receipt = inspect(original, {"taskFacts": [{"text": case["source"], "source": "user:s1", "kind": "decision"}]})
        self.assertEqual(original, draft)
        self.assertEqual(0, receipt["repairPasses"])
        self.assertEqual({"narrowed_scope", "reversed_order"}, {row["code"] for row in receipt["findings"]})

    def test_meaningful_or_unrecognized_report_fields_still_veto_repair(self):
        case = CASES[0]
        report = {"sessionId": "synthetic", "epoch": 0, "nextStep": case["decision"], "objective": case["scope"]}
        pin = {"kind": "objective", "source": "user:s1", "text": case["source"]}
        verdict = {"sessionId": "synthetic", "epoch": 0, "evidenceRevision": 3, "recallRevision": 2, "taskFacts": [pin]}
        live = {"sessionId": "synthetic", "epoch": 0, "revision": 3, "recallRevision": 2, "pins": [pin]}
        for extra in ({"unknowns": ["等待负责人确认"]}, {"decisions": [{"reason": "需要额外许可"}]},
                      {"inProgress": [None]}, {"verify": [{}]}, {"unknowns": {}}, {"unknowns": ""},
                      {"unexpected": []}, {"authorization": "已获准执行"}):
            with self.subTest(extra=extra):
                full = {**report, **extra}
                projected, audit = inspect(full, verdict, live)
                self.assertEqual(0, audit["repairPasses"])
                self.assertEqual(full, projected)

    def test_quoted_permission_condition_does_not_hide_dropped_actor_elsewhere(self):
        source = "仅当教练确认后，由负责人核对展板编号，并保留现场原始记录。"
        report = {"objective": source, "nextStep": "核对展板编号。", "remaining": ["保留现场原始记录。"]}
        projected, receipt = inspect(report, {"taskFacts": [{"text": source, "kind": "objective", "source": "user:x"}]})
        self.assertEqual(report, projected)
        self.assertEqual({"nextStep", "remaining.0"}, {f["field"] for f in receipt["findings"]})

    def test_self_report_and_stale_or_missing_source_cannot_supply_repair(self):
        case = CASES[0]
        report = {"nextStep": case["decision"], "objective": case["scope"]}
        for verdict in ({}, {"taskFacts": [{"text": case["source"], "source": "snapshot:1", "kind": "objective"}]},
                        {"pins": [{"text": case["source"], "source": "user:1"}],
                         "taskFacts": [{"text": "先确认。", "source": "user:2"}]}):
            self.assertEqual(0, inspect(report, verdict)[1]["repairPasses"])
            self.assertEqual(report, inspect(report, verdict)[0])
        self.assertEqual(0, inspect(report, {})[1]["sourceCount"])

    def test_packaged_cli_binds_actual_session_and_final_file(self):
        case = CASES[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def run(path, *args, stdin=None):
                result = subprocess.run([sys.executable, "-B", str(path), *map(str, args)],
                                        input=stdin, encoding="utf-8", errors="replace", capture_output=True)
                self.assertEqual(0, result.returncode, result.stderr)
                return result.stdout
            market = root / "market"
            run(SCRIPTS.parents[2] / "scripts/build_codex_plugin.py", "--output", market)
            scripts = market / "ctx-guard/skill/scripts"
            host = ("--root", root, "--session", "synthetic", "--state-dir", root / "state")
            run(scripts / "session_state.py", "init", *host)
            run(scripts / "session_state.py", "pin", *host, "--kind", "objective",
                "--source", "user:s1", "--text", case["source"])
            # Use the complete SKILL.md schema and normal stdin -> saved
            # report+assessment path, not a hand-crafted historical sidecar.
            form = {"sessionId": "synthetic", "epoch": 0, "objective": case["scope"],
                    "inProgress": [], "decisions": [], "constraints": [], "files": [],
                    "nextStep": case["decision"], "verify": [], "unknowns": []}
            check = json.loads(run(scripts / "guard.py", *host, "--epoch", "0", "--report", "-",
                                   "--save-report", "--json", stdin=json.dumps(form)))
            self.assertEqual("saved", check["storage"]["mode"])
            report = Path(check["storage"]["reportPath"])
            assessment = Path(str(report) + ".assessment.json")
            original = report.read_bytes()
            self.assertEqual(form, json.loads(original))
            out = root / "hand.md"
            response = json.loads(run(scripts / "handoff.py", *host, "--report", report,
                                      "--assessment", assessment, "--out", out, "--confirmed", "--json"))
            self.assertEqual(original, report.read_bytes())
            receipt = response["handoffIntegrity"]
            self.assertEqual(1, receipt["repairPasses"])
            self.assertEqual(receipt["savedSha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            self.assertIn(case["expectedDecision"], out.read_text(encoding="utf-8"))
            self.assertIn("语义未核验", out.read_text(encoding="utf-8"))
            # Matching session/epoch/digest alone cannot substitute for
            # the recall revision in the separately recorded ledger receipt.
            stale = root / "stale-assessment.json"
            receipt_copy = json.loads(assessment.read_bytes())
            receipt_copy["recallRevision"] += 1
            stale.write_text(json.dumps(receipt_copy), encoding="utf-8")
            oldout = root / "stale.md"
            held = json.loads(run(scripts / "handoff.py", *host, "--report", report,
                                  "--assessment", stale, "--out", oldout, "--confirmed", "--json"))
            self.assertEqual(0, held["handoffIntegrity"]["repairPasses"])
            self.assertIn(case["decision"], oldout.read_text(encoding="utf-8"))


    def test_old_bare_report_after_task_switch_same_session_and_epoch(self):
        case = CASES[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def run(path, *args):
                return subprocess.run([sys.executable, "-B", str(SCRIPTS / path), *map(str, args)],
                                      capture_output=True, encoding="utf-8", errors="replace", check=True).stdout
            host = ("--root", root, "--session", "synthetic", "--state-dir", root / "state")
            run("session_state.py", "init", *host)
            run("session_state.py", "pin", *host, "--kind", "objective", "--source", "user:a",
                "--text", "处理第一份展板盘点。")
            path = root / "old-bare.json"
            # This never went through guard.py. Session ID and epoch survive
            # --new-task and are deliberately identical in the two tasks.
            path.write_text(json.dumps({"sessionId": "synthetic", "epoch": 0, "files": [], "constraints": [],
                                        "objective": case["scope"], "nextStep": case["decision"]}), encoding="utf-8")
            run("session_state.py", "pin", *host, "--kind", "objective", "--source", "user:b", "--new-task",
                "--text", case["source"])
            out = root / "old-handoff.md"
            result = json.loads(run("handoff.py", *host, "--report", path, "--out", out, "--confirmed", "--json"))
            self.assertEqual(0, result["handoffIntegrity"]["repairPasses"])
            self.assertIn(case["decision"], out.read_text(encoding="utf-8"))
            self.assertNotIn(case["source"], out.read_text(encoding="utf-8"))
            self.assertEqual(0, result["handoffIntegrity"]["sourceCount"])

    def test_no_receipt_on_changed_final_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            report = root / "report.json"
            report.write_text(json.dumps({"constraints": [], "files": []}), encoding="utf-8")
            out = root / "handoff.md"
            def change(*args):
                out.write_text("different", encoding="utf-8")
                return str(out)
            with patch.object(handoff, "write_handoff", side_effect=change) as writer:
                self.assertEqual(1, handoff.main(["--root", d, "--report", str(report), "--out", str(out), "--confirmed"]))
                self.assertEqual(1, writer.call_count)
                self.assertEqual("different", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
