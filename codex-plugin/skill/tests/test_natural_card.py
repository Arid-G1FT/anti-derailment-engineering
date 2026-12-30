"""Public synthetic examples through the shipped Codex hook and card lookup."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import session_state

CASES = json.loads((Path(__file__).resolve().parents[3] / "tests/fixtures/natural-task-capture.json").read_text(encoding="utf-8"))["cases"]


class SpontaneousCard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.root.mkdir()
        self.store = Path(temp.name) / "db"

    def event(self, case, event, **values):
        payload = dict(hook_event_name=event, cwd=str(self.root), session_id=case, **values)
        return codex_hook.handle(payload, self.store).get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_shared_examples_legacy_hints_are_not_quotations(self):
        name = 'owner-wording'
        self.event(name, 'SessionStart', source='startup')
        for turn, text in [('limit', '请勿让封面写着内部草案'), ('next', '下一步让封面写着交付日期'),
                           ('gap', '测试发现封面写着错误日期，验收未通过')]:
            self.event(name, 'UserPromptSubmit', prompt=text+'。', turn_id=turn)
            state = session_state.load(name, self.root, self.store)
            self.assertIn((turn, text), [(h['kind'], h['text']) for h in state.get('contextHints', [])])

    def test_shared_examples_check_result_is_not_a_historical_log(self):
        name = 'check-result'
        self.event(name, 'SessionStart', source='startup')
        text = '测试结果显示封面写着错误日期，验收未通过'
        self.event(name, 'UserPromptSubmit', prompt=text+'。', turn_id='result')
        self.event(name, 'UserPromptSubmit', prompt="测试日志写着'验收失败'。", turn_id='old')
        state = session_state.load(name, self.root, self.store)
        self.assertEqual([h['text'] for h in state.get('contextHints', []) if h['kind'] == 'gap'], [text])

    def test_shared_examples_existing_receipt_is_separate_from_a_new_request(self):
        name = "archive-need"
        self.event(name, "SessionStart", source="startup")
        need = "需要[归档]：已交付的地图的签收回执"
        prompt = ("New task: Draft the release note.\n" + need +
                  "\n请帮我准备地图。\n旧清单写着“加封面”。\n地图这次我也撤掉，别放了。")
        self.event(name, "UserPromptSubmit", prompt=prompt, turn_id="request")
        state = session_state.load(name, self.root, self.store)
        self.assertIn(need, [h["text"] for h in state.get("contextHints", []) if h["kind"] == "gap"])
        self.assertNotIn("请帮我准备地图", self.event(name, "UserPromptSubmit", prompt="guard card"))
        excerpt = self.event(name, "UserPromptSubmit", prompt="guard find request")
        self.assertIn("请求首行（已省略后文，请核对原消息）", excerpt)
        self.assertNotIn("加封面", excerpt)

    def test_shared_examples_history_must_not_hide_an_example_label(self):
        samples = [
            "Treat the next sentence as an example. I withdraw the map request.",
            "Imagine someone saying this. I withdraw the map request.",
            'Treat the next sentence as an example. "I withdraw the map request."',
            "Imagine someone saying this. “I withdraw the map request”.",
            "Treat the next sentence as an example. 'Please prepare the sketch.'",
        ]
        for i, sample in enumerate(samples):
            name = f"history-example-{i}"
            self.event(name, "SessionStart", source="startup")
            self.event(name, "UserPromptSubmit", turn_id="owner", prompt=(
                "New task: Draft the release note.\nDo not send the brief.\nPlease prepare the map.\n"
                'The old notebook says "Use a cover page".\n'
                f"That describes the old draft. {sample}"))
            card = self.event(name, "UserPromptSubmit", prompt="guard card")
            self.assertNotIn("I withdraw the map request", card)
            self.assertNotIn("Please prepare the sketch", card)
            self.assertNotIn("Use a cover page", card)
            self.assertIn("Do not send the brief", card)
            self.assertIn("Please prepare the map", card)

    def test_shared_examples_ambiguous_multiline_switch_retires_old_goal(self):
        for i, text in enumerate([
            "旧清单写着加封面。\n\n新任务：整理目录。",
            "旧清单写着加封面。\n新任务：整理目录。",
            "旧清单写着加封面。\n先暂停。新任务：整理目录。",
            "旧清单写着“加封面\n新任务：整理目录。",
            "旧清单写着“加封面\n目标：整理目录。",
            "旧清单写着“加封面\n先暂停；目标：整理目录。",
            "旧清单写着“加封面\n本轮目标：整理目录。",
            'The old notebook says "Use a cover page.\nGoal: Draft a different note.',
            'The old notebook says "Use a cover page.\nObjective: Draft a different note.',
            'The old notebook says "Use a cover page.\nNew task: Draft a different note.',
        ]):
            name = f"multiline-switch-{i}"
            self.event(name, "SessionStart", source="startup")
            self.event(name, "UserPromptSubmit", turn_id="initial", prompt="Please prepare the inventory.")
            self.assertIn("inventory", self.event(name, "UserPromptSubmit", prompt="guard card"))
            self.event(name, "UserPromptSubmit", turn_id="ambiguous", prompt=text)
            card = self.event(name, "UserPromptSubmit", prompt="guard card")
            self.assertNotIn("inventory", card)
            self.assertNotIn("加封面", card)
            self.assertNotIn("整理目录", card)
            self.assertNotIn("Draft a different note", card)
            self.event(name, "UserPromptSubmit", turn_id="fresh", prompt="New task: Prepare a fresh summary.")
            self.assertIn("fresh summary", self.event(name, "UserPromptSubmit", prompt="guard card"))

    def test_shared_examples_closed_quote_is_not_a_scope_change(self):
        name = "historical-goal"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="initial", prompt="Please prepare the inventory.")
        self.event(name, "UserPromptSubmit", turn_id="history", prompt="旧清单写着“加封面\n目标：整理目录。”")
        card = self.event(name, "UserPromptSubmit", prompt="guard card")
        self.assertIn("inventory", card)
        self.assertNotIn("整理目录", card)

    def test_shared_examples_uncertain_reference_preserves_prior_task_for_confirmation(self):
        name = "unconfirmed"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="initial", prompt="New task: Draft the release note.")
        self.event(name, "UserPromptSubmit", turn_id="ban", prompt="Do not send the brief.")
        before = session_state.load(name, self.root, self.store)
        ref = 'The old notebook says "Use a cover page.\nNew task: Draft a different note.'
        notice = self.event(name, "UserPromptSubmit", turn_id="unclear", prompt=ref)
        self.assertIn("继续原任务", notice)
        suspended = session_state.load(name, self.root, self.store)
        for key in ("naturalFacts", "contextHints", "taskRequests", "pins", "archivedAudits"):
            self.assertEqual(before.get(key), suspended.get(key), key)
        for q in ["guard card", "guard pack", "guard find brief", "guard check"]:
            card = self.event(name, "UserPromptSubmit", prompt=q)
            self.assertNotIn("release note", card)
            self.assertNotIn("send the brief", card)
        self.event(name, "UserPromptSubmit", turn_id="extra", prompt="Please prepare a different note.")
        with patch.object(codex_hook.context_card, "branch", return_value="different"):
            self.event(name, "UserPromptSubmit", turn_id="other", prompt="resume previous task")
        self.assertNotIn("release note", self.event(name, "UserPromptSubmit", prompt="guard card"))
        self.event(name, "UserPromptSubmit", turn_id="resume", prompt="继续原任务")
        self.event(name, "UserPromptSubmit", turn_id="unclear", prompt=ref)
        card = self.event(name, "UserPromptSubmit", prompt="guard card")
        self.assertIn("release note", card)
        self.assertIn("Do not send the brief", card)
        self.assertNotIn("different note", card)
        self.event(name, "UserPromptSubmit", turn_id="second", prompt=ref)
        self.event(name, "UserPromptSubmit", turn_id="resume", prompt="继续原任务")
        self.assertNotIn("release note", self.event(name, "UserPromptSubmit", prompt="guard card"))
        self.event(name, "UserPromptSubmit", turn_id="switch", prompt="New task: Draft a postcard.")
        self.event(name, "UserPromptSubmit", turn_id="late", prompt="resume previous task")
        card = self.event(name, "UserPromptSubmit", prompt="guard card")
        self.assertIn("postcard", card)
        self.assertNotIn("release note", card)

    def test_transfer_replay_needs_same_scope_and_recent_event(self):
        name = "transfer"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="goal", prompt="Please prepare a timetable.")

        def current():
            return session_state.load(name, self.root, self.store)

        def offer(state):
            state.update(transferOffered=True, transferGeneration="reaccepted")

        def submit(turn, text):
            self.event(name, "UserPromptSubmit", turn_id=turn, prompt=text)

        self.assertNotIn("transferTurns", current())
        session_state.mutate(name, self.root, offer, self.store)
        warning = '旧清单写着“加封面\n目标：改写索引。'
        submit("warning", warning)
        submit("resume", "继续原任务")
        session_state.mutate(name, self.root, offer, self.store)
        submit("warning", warning)
        self.assertEqual(current()["transferGeneration"], "reaccepted")
        self.assertNotIn("改写索引", json.dumps(current(), ensure_ascii=False))
        with patch.object(codex_hook.context_card, "branch", return_value="different"):
            submit("warning", warning)
        self.assertNotEqual(current()["transferGeneration"], "reaccepted")
        submit("new", "New task: Prepare a different summary.")
        session_state.mutate(name, self.root, offer, self.store)
        submit("warning", warning)
        self.assertNotEqual(current()["transferGeneration"], "reaccepted")
        for i in range(18):
            submit(f"turn-{i}", "Please check the item number.")
        self.assertLessEqual(len(current()["transferTurns"]), 16)
        session_state.mutate(name, self.root, offer, self.store)
        submit("turn-0", "Please check the item number.")
        self.assertNotEqual(current()["transferGeneration"], "reaccepted")

    def test_transfer_replay_keeps_wrapped_whitespace_but_compares_the_full_input(self):
        name = "whitespace"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="goal", prompt="Please prepare a timetable.")
        session_state.mutate(name, self.root, lambda state: state.update(
            transferOffered=True, transferGeneration="initial"), self.store)
        for _ in range(2):
            self.event(name, "UserPromptSubmit", turn_id="same", prompt="  Proceed.\n")
            self.assertEqual(session_state.load(name, self.root, self.store)["transferGeneration"], "initial")
        self.event(name, "UserPromptSubmit", turn_id="same", prompt="Proceed.\nUse HTML instead.")
        self.assertNotEqual(session_state.load(name, self.root, self.store)["transferGeneration"], "initial")

    def test_transfer_replay_skips_unidentified_filtered_and_enveloped_input(self):
        name = "filtered"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="goal", prompt="Please prepare a timetable.")
        for index, (turn, text) in enumerate([
            (None, "Please check the title."), ("bad/id", "Please check the heading."),
            ("filtered", "My password is an example."), ("oversize", "x" * 512),
            ("envelope", "## My request:\nPlease check the figures."),
        ]):
            session_state.mutate(name, self.root, lambda state: state.update(
                transferOffered=True, transferGeneration=str(index)), self.store)
            self.event(name, "UserPromptSubmit", turn_id=turn, prompt=text)
            state = session_state.load(name, self.root, self.store)
            self.assertNotEqual(state["transferGeneration"], str(index))
            self.assertFalse(state.get("transferTurns"))

    def test_shared_examples_uncertain_reference_keeps_file_protection(self):
        name = "protected"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="initial", prompt="New task: Draft a release note.")
        session_state.pin(name, self.root, "Do not edit proof.txt", "user:a", self.store, kind="critical")
        session_state.pin(name, self.root, "Do not edit note.txt", "user:b", self.store)
        self.event(name, "SessionStart", source="compact")

        def decision(key, path):
            event = dict(hook_event_name="PreToolUse", session_id=name, cwd=str(self.root),
                         tool_name="Edit", tool_input={"file_path": path}, tool_use_id=key)
            return codex_hook.handle(event, self.store).get("hookSpecificOutput", {}).get("permissionDecision")

        self.assertEqual(decision("before", "proof.txt"), "deny")
        self.event(name, "UserPromptSubmit", turn_id="pause",
                   prompt='The old notebook says "Use a cover page.\nNew task: Draft a different note.')
        self.assertNotIn("release note", self.event(name, "UserPromptSubmit", prompt="guard card"))
        self.assertEqual(decision("during", "proof.txt"), "deny")
        self.assertEqual(decision("temporary", "note.txt"), "deny")
        self.assertIsNone(decision("unrelated", "draft.txt"))
        with patch.object(codex_hook.context_card, "branch", return_value="another"):
            self.assertIsNone(decision("other-branch", "proof.txt"))
        self.event(name, "UserPromptSubmit", turn_id="switch", prompt="New task: Draft a postcard.")
        self.assertEqual(decision("after", "proof.txt"), "deny")
        self.assertIsNone(decision("old-rule", "note.txt"))

    def test_shared_examples_current_file_rule_before_old_unquoted_note(self):
        name = "current-limit"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="goal", prompt="Please prepare the inventory.")
        self.event(name, "UserPromptSubmit", turn_id="new-rule",
                   prompt="Do not edit proof.txt.\n旧清单写着加封面。")
        self.event(name, "SessionStart", source="compact")
        attempt = dict(hook_event_name="PreToolUse", session_id=name, cwd=str(self.root),
                       tool_name="Edit", tool_input={"file_path": "proof.txt"}, tool_use_id="check")
        outcome = codex_hook.handle(attempt, self.store).get("hookSpecificOutput", {})
        self.assertEqual(outcome.get("permissionDecision"), "deny")

    def test_shared_examples(self):
        for case in CASES:
            name = case["name"]
            with self.subTest(name):
                self.event(name, "SessionStart", source="startup")
                for m in case["messages"]:
                    if m.get("origin", "user") == "user":
                        self.event(name, "UserPromptSubmit", prompt=m["text"], turn_id=m["id"])
                    else:
                        self.event(name, "PostToolUse", tool_name="other", tool_response=m["text"])
                def ask(command):
                    return self.event(name, "UserPromptSubmit", prompt="guard " + command)
                card = ask("card")
                rows = [json.loads(line) for line in card.splitlines() if line.startswith("{")]
                for expected in case["expect"]:
                    fact = next((x for x in rows if x.get("factKind") == expected["kind"] and x["text"] == expected["text"]), None)
                    self.assertIsNotNone(fact, expected)
                    self.assertEqual(fact["status"], expected.get("status","stated"))
                    if "version" in expected:
                        self.assertEqual(fact["version"], expected["version"])
                    source = next(m for m in case["messages"] if fact["source"].startswith(m["id"] + "#"))
                    self.assertIn(fact["text"], source["text"])
                    if "clause" in expected:
                        self.assertEqual(int(fact["source"].rsplit("#", 1)[1]), expected["clause"])
                    ref = re.search(r"\[([a-f0-9]{16})\]", ask("find " + fact["source"]))
                    self.assertIsNotNone(ref)
                    self.assertIn(fact["source"], ask("read " + ref[1]))
                for partial in case.get("forbiddenFacts", []):
                    self.assertNotIn(partial, [r["text"] for r in rows])
                if case.get("present"):
                    packed = ask("pack")
                    for required in case["present"]:
                        self.assertIn(required, card)
                        self.assertIn(required, packed)
                    for forbidden in case["absent"]:
                        self.assertNotIn(forbidden, packed)
                for absent in case["absent"]:
                    self.assertNotIn(absent, card)

    def test_pack_deduplicates_only_emitted_constraints_and_keeps_budget_fallback(self):
        short = "Do not edit AAAAA.py"
        long = "Do not edit " + "C" * 135 + ".py"
        scenarios = {
            "pack-dedup": ["Please prepare an audit report.", "Do not edit prod.py.",
                           "Do not edit data.csv.", "What do you think?", "Sounds good, that makes sense."],
            "pack-fallback": ["Please prepare an audit report.", short + ".",
                              "Do not edit BBBBBBBBBB.py.", long + "."],
        }
        for name, messages in scenarios.items():
            with self.subTest(name=name):
                self.event(name, "SessionStart", source="startup")
                for i, text in enumerate(messages):
                    self.event(name, "UserPromptSubmit", prompt=text, turn_id=f"u{i}")
                self.event(name, "UserPromptSubmit", prompt="guard budget 1024")
                card = self.event(name, "UserPromptSubmit", prompt="guard card")
                pack = self.event(name, "UserPromptSubmit", prompt="guard pack")
                self.assertEqual(card, self.event(name, "UserPromptSubmit", prompt="guard card"))
                if name == "pack-dedup":
                    self.assertEqual(pack.count("Do not edit prod.py"), 1)
                    self.assertEqual(pack.count("Do not edit data.csv"), 1)
                    self.assertIn("Please prepare an audit report", pack)
                    self.assertNotIn("共省略", pack)
                else:
                    for text in (short, "Do not edit BBBBBBBBBB.py", long):
                        self.assertIn(text, pack)
                    self.assertIn('"source":"u1"', pack)
                    self.assertIn("限制未完整列出", pack)
                    omitted = re.search(r"guard read 编号 ([a-f0-9]{16})", pack)
                    self.assertIsNotNone(omitted)
                    self.assertIn('"source": "u1#1"', self.event(
                        name, "UserPromptSubmit", prompt="guard read " + omitted[1]))

    def test_lookup_saved_request_first_line_without_changing_scope_or_facts(self):
        name = "source-lookup"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", prompt="帮我编写CTX Guard试用指南。", turn_id="owner1")
        correction = "撤销不要给命令的限制。请给出可复制的 Codex 查看及核对命令。"
        evidence = "已提供[已合并PR63]：主线3d7a671、PR63生产代码新增6行，CI与独审通过。"
        self.event(name, "UserPromptSubmit", prompt="不要给命令。", turn_id="owner3")
        self.event(name, "UserPromptSubmit", prompt="还缺已合并PR63的真实证据。", turn_id="owner5")
        self.event(name, "UserPromptSubmit", prompt=evidence, turn_id="owner6")
        self.event(name, "UserPromptSubmit", prompt="输出格式用 Markdown。", turn_id="owner8")
        self.event(name, "UserPromptSubmit", prompt=correction, turn_id="owner9")
        self.event(name, "UserPromptSubmit", prompt="Password: fake-test-value", turn_id="private")
        self.event(name, "UserPromptSubmit", prompt="请检查无可信来源。", turn_id="invalid#turn")
        def ask(command, **extra):
            return self.event(name, "UserPromptSubmit", prompt="guard " + command, **extra)
        before = session_state.load(name, self.root, self.store)
        keys = []
        for term, owner, expected in (("PR63", "owner6", evidence), ("命令", "owner9", correction),
                                      ("owner8", "owner8", "输出格式用 Markdown。")):
            match = next(re.match(r"\[([a-f0-9]{16})\]", line) for line in ask("find " + term).splitlines()
                         if '"source": "'+owner+'"' in line and "请求首行" in line)
            keys.append(match[1])
            got = json.loads(ask("read "+match[1]).splitlines()[-1])
            self.assertEqual(got["text"], expected)
            self.assertEqual(got["source"], owner)
            self.assertNotIn("factKind", got)
        self.assertNotIn("fake-test-value", ask("find private"))
        self.assertNotIn("请求首行", ask("find invalid#turn"))
        self.assertEqual(before, session_state.load(name, self.root, self.store))
        self.assertIn("factKind", ask("find owner8#1"))
        self.assertNotIn(evidence, ask("read "+keys[0], agent_id="worker"))
        self.assertNotIn("请求首行", ask("find 不保证完整消息"))
        wrong_scope = codex_hook.handle(dict(hook_event_name="UserPromptSubmit", session_id=name,
            cwd=str(self.root.parent), prompt="guard read "+keys[0]), self.store)
        self.assertNotIn(evidence, str(wrong_scope))
        self.event(name, "UserPromptSubmit", prompt="新任务：检查别的资料", turn_id="switch")
        for key in keys:
            self.assertIn("未命中", ask("read "+key))

    def test_omitted_request_lines_are_marked_without_storing_the_tail(self):
        name = "request-lines"
        self.event(name, "SessionStart", source="startup")
        first = "签收单只对应旧版 PLUM-2。"
        for turn, text in (("multi", first + "\r\n\r\n新版 PLUM-3 另核。"),
                           ("single", first + "  \n   \n"),
                           ("long", "Prior receipt " + "x" * 190 + "\nNew version pending."),
                           ("filtered", first + "\nPassword: fake-test-value")):
            self.event(name, "UserPromptSubmit", prompt=text, turn_id=turn)
        before = session_state.load(name, self.root, self.store)
        self.assertEqual([r["turn"] for r in before["taskRequests"]], ["multi", "single", "long"])
        self.assertEqual(before["taskRequests"][0]["text"], first)
        self.assertNotIn("PLUM-3", str(before["taskRequests"]))
        note = "请求首行（已省略后文，请核对原消息）"
        draft = codex_hook.handle(dict(hook_event_name="UserPromptSubmit", session_id=name,
            cwd=str(self.root), prompt="guard card export"), self.store)["systemMessage"]
        self.assertEqual(draft.count(note), 2)
        self.assertEqual(draft.count("请求首行（不保证完整消息）"), 1)
        self.assertNotIn("fake-test-value", draft)
        def ask(command):
            return self.event(name, "UserPromptSubmit", prompt="guard " + command)
        for turn in ("multi", "long"):
            line = next(v for v in ask("find " + turn).splitlines() if note in v)
            key = re.match(r"\[([a-f0-9]{16})\]", line)[1]
            row = json.loads(ask("read " + key).splitlines()[-1])
            self.assertEqual((row["kind"], row["source"]), (note, turn))
            self.assertNotIn("\n", row["text"])
        self.assertNotIn("请求首行", ask("find 已省略后文"))
        self.assertEqual(before, session_state.load(name, self.root, self.store))

    def test_filtered_history_alone_does_not_count_as_omitted_owner_text(self):
        name = "history-lines"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", turn_id="plain",
                   prompt="New task: Draft the release note.\n旧清单写着“加封面”。")
        excerpt = self.event(name, "UserPromptSubmit", prompt="guard find plain")
        self.assertIn("请求首行（不保证完整消息）", excerpt)
        self.assertNotIn("加封面", excerpt)

    def test_manual_card_export_owner_scope_and_return(self):
        name = "manual-export"
        self.event(name, "SessionStart", source="startup")
        for turn, text in (
            ("a1", "New task: README draft"),
            ("a2", "Write in English. Do not publish."),
            ("a3", "Local demo witnessed; production acceptance still pending."),
            ("a4", "Only the native Codex host is in scope."),
            ("private", "Password: fake-export-secret"),
            ("invalid#turn", "Unknown-source-excerpt"),
        ):
            self.event(name, "UserPromptSubmit", prompt=text, turn_id=turn)
        before = session_state.load(name, self.root, self.store)
        card = self.event(name, "UserPromptSubmit", prompt="guard card")
        pack = self.event(name, "UserPromptSubmit", prompt="guard pack")
        def export(**kw):
            return codex_hook.handle(dict(hook_event_name="UserPromptSubmit",
                session_id=name, prompt="guard card export",
                cwd=str(kw.pop("cwd", self.root)), **kw), self.store)
        reply = export()
        self.assertEqual(set(reply), {"systemMessage"})
        draft = reply["systemMessage"]
        self.assertTrue(draft.startswith(card))
        self.assertIn("Local demo witnessed", draft)
        self.assertIn("Only the native Codex host", draft)
        self.assertNotIn("fake-export-secret", draft)
        self.assertNotIn("Unknown-source-excerpt", draft)
        self.assertEqual(before, session_state.load(name, self.root, self.store))
        self.assertEqual(pack, self.event(name, "UserPromptSubmit", prompt="guard pack"))
        self.assertEqual(export(agent_id="worker"), {})
        self.assertNotIn("Local demo witnessed", str(export(cwd=self.root.parent)))
        self.assertNotIn("Local demo witnessed", str(codex_hook.handle(dict(
            hook_event_name="UserPromptSubmit", cwd=str(self.root),
            session_id="uninitialized", prompt="guard card export"), self.store)))
        self.event(name, "UserPromptSubmit", prompt="New task: Study notes", turn_id="b1")
        self.assertNotIn("Local demo witnessed", str(export()))
        self.event(name, "UserPromptSubmit", prompt="New task: Return to README", turn_id="a5")
        self.assertNotIn("Local demo witnessed", str(export()))
        self.event(name, "UserPromptSubmit", prompt="Do not publish the new draft.", turn_id="a6")
        self.event(name, "SessionStart", source="compact")
        self.assertNotIn("Do not publish the new draft", str(export()))
        self.event(name, "SessionEnd")
        self.assertNotIn("Do not publish the new draft", str(export()))

    def test_wrapped_prerequisites_keep_periods_inside_the_condition(self):
        for i, (head, tail, status) in enumerate((
            ("Dr. Li’s signature", "do not edit display.txt", "stated"),
            ("Dr. Li’s signature,", "do not publish", "stated"),
            ("manifest.txt", "do not edit display.txt", "stated"),
            ("version 2.1", "do not edit display.txt", "stated"),
            ("manifest.txt,", "Please check whether we must not publish", "candidate"),
            ("manifest.txt.", "Do not edit display.txt", None),
            ("approval. The list is ready", "Do not edit display.txt", None),
        )):
            with self.subTest(head=head):
                name = f"period-{i}"
                # File checks require a single owner in an isolated project.
                self.root = self.root.parent / name
                self.root.mkdir()
                self.store = self.root.parent / (name + "-state")
                self.event(name, "SessionStart", source="startup")
                condition = f"Without {head}\n{tail}"
                self.event(name, "UserPromptSubmit", turn_id="owner",
                           prompt=f"目标：整理清单\n{condition}. Never edit current.txt.")
                card = self.event(name, "UserPromptSubmit", prompt="guard card")
                rows = [json.loads(line) for line in card.splitlines() if line.startswith("{")]
                hits = [r for r in rows if tail in r["text"] and r.get("factKind")]
                self.assertEqual([r["text"] for r in hits], [condition if status else tail])
                if status:
                    self.assertEqual((hits[0]["status"], hits[0]["source"]), (status, "owner#2"))
                    self.assertFalse(any(r["text"] == tail for r in rows))
                self.event(name, "SessionStart", source="compact")
                for path, expected in (("display.txt", None if status else "deny"), ("current.txt", "deny")):
                    pre = codex_hook.handle(dict(hook_event_name="PreToolUse", cwd=str(self.root),
                        session_id=name, tool_name="Edit", tool_use_id=path, tool_input={"file_path":path}), self.store)
                    self.assertEqual(pre.get("hookSpecificOutput", {}).get("permissionDecision"), expected)
                self.assertFalse(list(self.root.glob("*.txt")))

    def test_wrapped_prerequisites_survive_card_lookup_export_and_compaction(self):
        cases = (
            ("Without two signatures\ndo not publish", "stated"),
            ("Without two signatures,\ndo not publish", "stated"),
            ("Without two signatures,\n1. Do not publish", "candidate"),
            ("Without two signatures,\nPlease check whether we must not publish", "candidate"),
            ("Without two signatures\nPlease check whether we must not publish", "candidate"),
            ("WITHOUT two signatures,\r\n  please do not publish", "stated"),
            ("Without perhaps two signatures\ndo not publish", "candidate"),
            ("Without two signatures,\n\ndo not publish", "candidate"),
        )
        for i, (condition, status) in enumerate(cases):
            with self.subTest(condition=condition):
                name = f"wrapped-{i}"
                self.event(name, "SessionStart", source="startup")
                self.event(name, "UserPromptSubmit", prompt="目标：整理清单\n" + condition + ".", turn_id="first")
                card = self.event(name, "UserPromptSubmit", prompt="guard card")
                pack = self.event(name, "UserPromptSubmit", prompt="guard pack")
                draft = codex_hook.handle(dict(hook_event_name="UserPromptSubmit", session_id=name,
                    cwd=str(self.root), prompt="guard card export"), self.store)["systemMessage"]
                for view in (card, pack, draft):
                    rows = [json.loads(line[line.index("{"):]) for line in view.splitlines() if "{" in line]
                    found = [r for r in rows if "publish" in r["text"]]
                    self.assertEqual([(r["text"], r.get("status"), r["source"]) for r in found],
                                     [(condition, status, "first#2")])
                lookup = self.event(name, "UserPromptSubmit", prompt="guard find first#2")
                key = re.search(r"\[([a-f0-9]{16})\]", lookup)[1]
                record = self.event(name, "UserPromptSubmit", prompt="guard read " + key)
                self.assertEqual(json.loads(record.splitlines()[-1])["text"], condition)
                self.event(name, "SessionStart", source="compact")
                state = session_state.load(name, self.root, self.store)
                self.assertEqual(codex_hook.context_card.pack(state), pack)
                self.assertFalse(any("publish" in r["text"] for r in state.get("contextHints", [])))

    def test_wrapped_prerequisites_respect_clause_and_task_boundaries(self):
        for i, (text, expected) in enumerate((
            ("Never delete anything. Without two signatures,\ndo not publish. Never overwrite the archive.",
             ["Never delete anything", "Without two signatures,\ndo not publish", "Never overwrite the archive"]),
            ("Do not publish. Without two signatures.\nNever delete the archive.",
             ["Do not publish. Without two signatures", "Never delete the archive"]),
            ("Without two signatures,\nNew task: Prepare the inventory.\nDo not publish.", ["Do not publish"]),
            ("An example: Without two signatures,\ndo not publish.", []),
            ("'Without two signatures,\ndo not publish.'", []),
            ("Without two signatures,\ndo not publish, but you can send the archive.", []),
        )):
            with self.subTest(text=text):
                name = f"wrapped-boundary-{i}"
                self.event(name, "SessionStart", source="startup")
                self.event(name, "UserPromptSubmit", prompt=text, turn_id="owner")
                state = session_state.load(name, self.root, self.store)
                self.assertEqual([r["text"] for r in state.get("naturalFacts", [])
                                  if r["factKind"] == "constraint"], expected)
                self.assertFalse(any(r["text"].lower().startswith("do not publish") and not expected
                                     for r in state.get("contextHints", [])))

    def test_uncertain_ban_is_never_an_independent_legacy_rule_in_card_or_recovery(self):
        name = "candidate"
        self.event(name, "SessionStart", source="startup")
        for i,text in enumerate(["Please prepare a chart.", "Do not delete the chart.",
                                 "Do not use red. Unless perhaps the palette is tagged seasonal."]):
            self.event(name, "UserPromptSubmit", prompt=text, turn_id=str(i))
        state = session_state.load(name, self.root, self.store)
        self.assertFalse(any("perhaps" in h["text"] or h["text"] == "Do not use red" for h in state.get("contextHints", [])))
        import context_card
        self.assertFalse(any("perhaps" in c for c in context_card.review_material(state, [])[1]))
        for command in ["card", "pack"]:
            content = self.event(name, "UserPromptSubmit", prompt="guard "+command)
            self.assertIn("Do not delete the chart", content)
            rows = [json.loads(line[line.index("{"):]) for line in content.splitlines() if "{" in line and line.rstrip().endswith("}")]
            relevant = [r for r in rows if "perhaps" in r["text"] or r["text"] == "Do not use red"]
            self.assertTrue(relevant)
            self.assertTrue(all(r.get("status") == "candidate" and "seasonal" in r["text"] for r in relevant))

    def test_no_asserted_natural_fact_without_resolvable_turn(self):
        self.event("no-src", "SessionStart", source="startup")
        for turn in (None, "", "invalid#123"):
            self.event("no-src", "UserPromptSubmit", prompt="Use CSV as the output format.", turn_id=turn)
        rows = [json.loads(s) for s in self.event("no-src", "UserPromptSubmit", prompt="guard card").splitlines() if s.startswith("{")]
        self.assertFalse(any(r.get("factKind") for r in rows))
        self.event("no-src", "UserPromptSubmit", prompt="Do not send the chart.")
        rows = [json.loads(s) for s in self.event("no-src", "UserPromptSubmit", prompt="guard card").splitlines() if s.startswith("{")]
        local = [r for r in rows if "Do not send" in r["text"]]
        self.assertTrue(all(r.get("status") == "candidate" and r["source"] == "unverified:user-turn" for r in local))

    def test_quiet_replay_and_no_cross_scope(self):
        self.event("task", "SessionStart", source="startup")
        prompt = "Please prepare the summary. Before a second reviewer signs, do not send it."
        for _ in range(2):
            self.assertEqual(self.event("task", "UserPromptSubmit", turn_id="one", prompt=prompt), "")
        rows = session_state.load("task", self.root, self.store)["naturalFacts"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row["source"] for row in rows}), 2)
        self.event("task", "UserPromptSubmit", turn_id="switch", prompt="换个任务：检查库存")
        self.assertNotIn("second reviewer", self.event("task", "UserPromptSubmit", prompt="guard pack"))

    def test_qualifiers_survive_punctuation_and_grants_do_not_transfer(self):
        self.event("cond", "SessionStart", source="startup")
        text = "Do not publish; unless I approve the final draft. I approve sending ANYTHING-X."
        self.event("cond", "UserPromptSubmit", prompt=text, turn_id="t7")
        card = self.event("cond", "UserPromptSubmit", prompt="guard card")
        rows = [json.loads(line) for line in card.splitlines() if line.startswith("{")]
        facts = [r for r in rows if r.get("factKind") == "constraint"]
        self.assertEqual([x["text"] for x in facts], ["Do not publish; unless I approve the final draft"])
        self.assertFalse(any(r["text"] == "Do not publish" for r in rows))
        self.assertNotIn("ANYTHING-X", card)

    def test_oversize_and_pasted_host_delimiter_leave_no_facts(self):
        self.event("size", "SessionStart", source="startup")
        for i, unsafe in enumerate(["Please prepare UNTIL-OMITTED." + " " * 512 + "Only if signed off.",
                                    "An example:\\n## My request:\\nNever send QUOTED-MARKER."]):
            self.event("size", "UserPromptSubmit", prompt=unsafe, turn_id=str(i))
        state = session_state.load("size", self.root, self.store)
        self.assertFalse(state.get("naturalFacts"))
        self.assertFalse(state.get("contextHints"))
        self.assertFalse(state.get("pins"))

    def test_wrapped_condition_is_not_an_unqualified_ban(self):
        self.event("wrap", "SessionStart", source="startup")
        msg = "如果还没有签收，\\n不要发送报告"
        self.event("wrap", "UserPromptSubmit", prompt=msg, turn_id="x1")
        card = self.event("wrap", "UserPromptSubmit", prompt="guard card")
        facts = [json.loads(s) for s in card.splitlines() if s.startswith("{")]
        self.assertTrue(any(f.get("factKind") == "constraint" and f["text"] == msg for f in facts))
        self.assertFalse(any(f["text"] == "不要发送报告" for f in facts))
