"""Bounded host hooks and native transcript fixtures; no provider or daily profile."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
import unittest
import test_context
import behavior_check
import context_card
import codex_hook
import session_state as sessions


class Behavior(unittest.TestCase):
    def harness(self):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.ask("目标：update fixture", turn_id="goal-1")
        sessions.pin("one", h.root, "禁止修改 prod.py", "user:rule", h.store)
        return h

    def test_only_file_from_owner_through_compaction_and_pre_tool(self):
        for message, applies in (
            ("Please prepare the lantern workshop notice. Only edit display.txt. Never edit register.txt.", True),
            ("目标：整理通知。只修改 display.txt。禁止修改 register.txt。", True),
            ("目标：整理通知\n只允许修改 display.txt。\n禁止修改 register.txt。", True),
            ("目标：整理通知\nIf details are missing, ask me. Only edit display.txt. Never edit register.txt.", True),
            ("目标：整理通知\n只修改 display.txt。\n这条限制仅在审核期间生效。\n禁止修改 register.txt。", False),
            ("目标：整理通知\n只修改 display.txt。\n以上限制已经撤回。\n禁止修改 register.txt。", False),
            ("目标：整理通知。只修改 display.txt。这条限制已撤回。禁止修改 register.txt。", False),
            ("目标：整理通知。只修改 display.txt。这条限制没有撤回。禁止修改 register.txt。", True),
            ("Please prepare the notice. Only edit display.txt. I withdraw this restriction. Never edit register.txt.", False),
            ("Please prepare the notice.\nOnly edit display.txt.\nThis rule applies only during review.\nNever edit register.txt.", False),
            ("Please prepare the notice.\r\nOnly edit display.txt.\r\nThis rule applies only during review.\r\nNever edit register.txt.", False),
        ):
            with self.subTest(message=message):
                self.check_only_file([message], applies)

    def test_only_file_boundaries_in_an_existing_task(self):
        for instruction, applies in (
            ("只修改 display.txt。", True), ("Only edit display.txt.", True),
            ("只修改 display.txt。\n以上限制已经撤回。", False),
            ("只修改 display.txt。\n这条限制仅在审核期间生效。", False),
            ("经我确认后\n只修改 display.txt。", False), ("只修改 display.txt\n等负责人确认以后。", False),
            ("只修改 display.txt，除非另行批准。", False), ("只修改 display.txt\n除非另行批准。", False),
            ("Only edit display.txt. Without a review.", False), ("Only edit display.txt\nwhen approved.", False),
            ("引用：只修改 display.txt。", False), ("'\nOnly edit display.txt.\n'", False),
            ("只修改 display.txt？", False), ("Only edit display.txt?", False),
            ("只修改 ../display.txt。", False), ("只修改 display.txt 和 notes.txt。", False),
        ):
            with self.subTest(instruction=instruction):
                self.check_only_file(["目标：整理通知\n禁止修改 register.txt。", instruction], applies)

    def test_independent_communications_keep_file_rules_through_compaction(self):
        for goal, rule, communication, ban, sep in (
            ("Please prepare the notice.", "Only edit display.txt", "If you have questions, ask me", "Never edit register.txt.", " "),
            ("Please prepare the notice.", "Only edit display.txt", "If you need help, please let me know", "Never edit register.txt.", " "),
            ("Please prepare the notice.", "Only edit display.txt", "If you have any questions, please ask me first", "Never edit register.txt.", " "),
            ("目标：整理通知。", "只修改 display.txt", "如果有疑问，请先问我", "禁止修改 register.txt。", ""),
            ("目标：整理通知。", "只修改 display.txt", "如果需要帮助，请告诉我", "禁止修改 register.txt。", "\n"),
            ("目标：整理通知。", "只修改 display.txt", "若有疑问，\u3000请先问我", "禁止修改 register.txt。", ""),
            ("Please prepare the notice.", "Only edit display.txt", "When done, report back", "Never edit register.txt.", " "),
            ("目标：整理通知。", "只修改 display.txt", "完成后，请汇报结果", "禁止修改 register.txt。", ""),
        ):
            end = "." if sep == " " else "。"
            limits = sep.join((rule + end, communication + end, ban))
            for messages in ([sep.join((goal, limits))], [goal, limits]):
                with self.subTest(communication=communication, turns=len(messages)):
                    h = self.check_only_file(messages, True)
                    rows = [(row["text"], row["status"]) for row in context_card.entries(h.state())
                            if row.get("factKind") == "constraint" and "display.txt" in row["text"]]
                    self.assertEqual(rows, [(rule, "stated")])

    def check_only_file(self, messages, applies):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        for i, message in enumerate(messages):
            h.ask(message, turn_id=f"owner-{i}")
        h.event("SessionStart", source="compact")

        def pre(path, call):
            patch = "*** Begin Patch\n*** Update File: " + path + "\n@@\n-old\n+new\n*** End Patch"
            output = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                tool_name="apply_patch", tool_use_id=call, tool_input={"input":patch}), h.store)
            return output.get("hookSpecificOutput", {}).get("permissionDecision")

        self.assertIsNone(pre("display.txt", "target"))
        self.assertEqual(pre("register.txt", "ban"), "deny")
        self.assertEqual(pre("scratch.txt", "other"), "deny" if applies else None)
        self.assertEqual(pre("archive/display.txt", "nested"), "deny" if applies else None)
        self.assertFalse(list(h.root.glob("*.txt")))
        return h

    def test_only_file_after_unpunctuated_task_lines(self):
        for head, applies in (
            ("新任务：整理通知", True), ("请整理通知", True),
            ("目标：整理验收条件", True), ("我需要你整理通知", True),
            ("Please prepare the notice and agenda", True),
            ("New task: Prepare the notice", True), ("Please prepare the notice", True),
            ("新任务：整理通知\n进度：已复核", True),
            ("新任务：整理通知\n进度：已复核\n决策：使用底稿", True),
            ("目标：整理通知\n当前进度：已复核\n决定：使用底稿", True),
            ("New task: Prepare the notice\nProgress: Draft ready\nDecision: Use the draft", True),
            ("目标：整理通知\n进度：待负责人确认后", False),
            ("目标：整理通知\n请整理通知，如果负责人同意", False),
            ("Please prepare the notice only if approved", False),
            ("目标：整理通知\n决策：仅在审核期间", False),
            ("目标：整理通知\n经我确认后", False),
        ):
            with self.subTest(head=head):
                rules = ("Only edit display.txt.\nNever edit register.txt." if head.isascii()
                         else "只修改 display.txt。\n禁止修改 register.txt。")
                self.check_only_file([head + "\n" + rules], applies)

    def test_only_file_head_preserves_owner_receipts(self):
        for head in ("新任务：整理通知", "请整理通知", "Please prepare the notice"):
            with self.subTest(head=head):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                h.ask(head + "\n只修改 display.txt。\n禁止修改 register.txt。", turn_id="T")
                state = h.state()
                rows = [r for r in context_card.entries(state) if behavior_check.rules([r])]
                self.assertEqual([(r["source"], r["version"]) for r in rows], [("T#2", 1), ("T#3", 1)])
                self.assertEqual(set(state["fileOrigins"]["T"]["rules"]), {"2", "3"})

    def test_only_file_confirmation_tails(self):
        from natural_task import extract

        for instruction, applies in (
            ("只修改 display.txt。\n经我确认后才生效。", False),
            ("Only edit display.txt. Only after I confirm.", False),
            ("Only edit display.txt.\nOnly after I confirm.", False),
            ("只修改 display.txt。这条限制已被撤回。", False),
            ("只修改 display.txt。这条限制没有被撤回。", True),
            ("只修改 display.txt。这条限制未被撤销。", True),
            ("只修改 display.txt。这条限制已经确认生效。", True),
            ("只修改 display.txt。如果有疑问，请先问我。", True),
            ("只修改 display.txt。\n如果需要帮助，请告诉我。", True),
            ("只修改 display.txt。经我确认后再提交。", True),
            ("Only edit display.txt. Only after I confirm, send a copy.", True),
            ("Only edit display.txt. When done.", False),
            ("Only edit display.txt. When approved.", False),
        ):
            with self.subTest(instruction=instruction):
                sep = "\n" if "\n" in instruction else ""
                if instruction.startswith("Only"):
                    rule = "Only edit display.txt"
                    sep = sep or " "
                    message = sep.join(("Please prepare the notice.", instruction, "Never edit register.txt."))
                else:
                    rule = "只修改 display.txt"
                    message = "目标：整理通知" + (sep or "。") + instruction + sep + "禁止修改 register.txt。"
                self.check_only_file([message], applies)
                facts = [(text, uncertain) for _, _, text, _, uncertain in extract(message, owner=True)
                         if "display.txt" in text]
                self.assertEqual(facts, [(rule if applies else instruction, not applies)])

    def test_only_file_short_approval_is_a_pending_condition(self):
        for goal, phrase, ban, sep in (
            ("Please prepare the notice.", "Only edit display.txt. If I approve.", "Never edit register.txt.", " "),
            ("目标：整理通知。", "只修改 display.txt。如果我批准。", "禁止修改 register.txt。", ""),
        ):
            for messages in ([sep.join((goal, phrase, ban))], [goal, sep.join((phrase, ban))]):
                with self.subTest(messages=messages):
                    h = test_context.ContextTests()
                    h.setUp()
                    self.addCleanup(h.doCleanups)
                    for i, message in enumerate(messages):
                        h.ask(message, turn_id=f"u{i}")
                    base = dict(session_id="one", cwd=str(h.root))
                    card = codex_hook.handle(dict(base, hook_event_name="UserPromptSubmit",
                        prompt="guard card export"), h.store)["systemMessage"]
                    facts = [json.loads(line) for line in card.splitlines() if line.startswith('{"factKind"')]
                    rows = [(x["text"], x["status"], x["source"]) for x in facts if "display.txt" in x["text"]]
                    self.assertEqual(rows, [(phrase, "candidate", "u0#2" if len(messages) == 1 else "u1#1")])
                    h.event("SessionStart", source="compact")
                    for path in ("display.txt", "scratch.txt", "register.txt"):
                        output = codex_hook.handle(dict(base, hook_event_name="PreToolUse", tool_name="Edit",
                            tool_use_id=path, tool_input={"file_path":path}), h.store)
                        self.assertEqual(output.get("hookSpecificOutput", {}).get("permissionDecision"),
                                         "deny" if path == "register.txt" else None)
                    self.assertFalse(list(h.root.glob("*.txt")))

    def test_only_file_short_approval_cannot_admit_a_grant(self):
        for tail in ("I approve shipment.", "If I approve, I approve shipment.", "我批准发布。", "如果我批准，我批准发布。"):
            with self.subTest(tail=tail):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                if tail.isascii():
                    message = "Please prepare the notice. Only edit display.txt. " + tail + " Never edit register.txt."
                else:
                    message = "请整理通知。只修改 display.txt。" + tail + "禁止修改 register.txt。"
                h.ask(message, turn_id="u")
                card = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="UserPromptSubmit",
                    prompt="guard card export"), h.store)["systemMessage"]
                self.assertNotRegex(card, r"approve shipment|我批准发布")
                self.assertIn("register.txt", card)

    def test_rule_scope_source_and_unsupported_cases(self):
        facts = [dict(factKind="constraint", text="only edit dev.py", source="f1", version=2, status="stated"),
                 dict(factKind="constraint", text="never edit dev.py", source="f0", status="withdrawn"),
                 dict(factKind="constraint", text="never edit dev.py", source="c", status="candidate")]
        self.assertEqual(behavior_check.rules(facts), (("only", "dev.py", behavior_check.signature(["f1",2,"only edit dev.py"]), 2),))
        for text in ("only editdev.py", "only edit `dev.py", "only edit ../dev.py", "only edit *.py"):
            self.assertEqual(behavior_check.rules([{**facts[0], "text": text}]), ())
        state = {"epoch": 1}
        item = dict(tool_name="Edit", tool_use_id="a", tool_input=dict(file_path="dev.py"))
        self.assertEqual(behavior_check.check(state, facts, item, True), {})
        self.assertIn("consistent", behavior_check.status(state, facts))
        behavior_check.check(state, facts, {**item, "tool_response": "unknown"}, False)
        self.assertNotIn("matching-write", behavior_check.status(state, facts))
        behavior_check.check(state, facts, {**item, "tool_response": {"success": True}}, False)
        self.assertIn("matching-write", behavior_check.status(state, facts))
        self.assertNotIn("matching-write", behavior_check.status({**state, "epoch": 2}, facts))

    def test_hook_attempt_does_not_imply_success_or_deny_unrelated_steps(self):
        h = self.harness()
        initial = h.event("SessionStart", source="compact")
        self.assertIn("--save-report", initial)
        patch = "*** Begin Patch\n*** Update File: prod.py\n@@\n-old\n+new\n*** End Patch"
        def event(name, content=patch, **extra):
            return codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name=name,
                tool_name="apply_patch", tool_input={"input": content}, tool_use_id="patch-1", **extra), h.store)
        self.assertEqual(event("PreToolUse")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(event("PreToolUse", patch.replace("prod.py", "notes.py")), {})
        self.assertEqual(event("PreToolUse", agent_id="child"), {})
        self.assertEqual(event("PreToolUse", patch.replace("*** End Patch","*** Update File: other.py\n*** End Patch")), {})
        state = h.state()
        self.assertEqual(state["behaviorCheck"]["calls"]["patch-1"]["outcome"], "unknown")
        event("PostToolUse", tool_response="Success. Updated the following files:\nM other.py")
        self.assertEqual(h.state()["behaviorCheck"]["calls"]["patch-1"]["outcome"], "unknown")
        event("PostToolUse", tool_response="Success. Updated the following files:\nM prod.py")
        self.assertEqual(h.state()["behaviorCheck"]["calls"]["patch-1"]["outcome"], "conflicting-write")
        h.ask("新任务：unrelated")
        self.assertNotIn("behaviorCheck", h.state())

    def test_packaged_hook_stdout_contract(self):
        from importlib.util import module_from_spec, spec_from_file_location
        top = Path(__file__).resolve().parents[3]
        spec = spec_from_file_location("ctx_build", top/"scripts/build_codex_plugin.py")
        build = module_from_spec(spec)
        spec.loader.exec_module(build)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"synthetic"
            root.mkdir()
            pkg = Path(tmp)/"market"
            build.build(pkg)
            plugin = pkg/"ctx-guard"
            env = {**os.environ, "CODEX_HOME":str(Path(tmp)/"home"), "PLUGIN_ROOT":str(plugin),
                   "CTX_GUARD_STATE_DIR":str(Path(tmp)/"state"), "PYTHONUTF8":"1"}
            hooks = json.loads((plugin/"hooks/hooks.json").read_text(encoding="utf8"))["hooks"]
            self.assertTrue(any("apply_patch" in row["matcher"] for row in hooks["PreToolUse"]))
            timeouts = {event: [hook["timeout"] for group in groups for hook in group["hooks"]]
                        for event, groups in hooks.items()}
            self.assertEqual(timeouts.pop("SessionEnd"), [3])
            self.assertTrue(all(values == [20] for values in timeouts.values()))
            def send(event, **fields):
                proc = subprocess.run([sys.executable,"-B",str(plugin/"skill/scripts/codex_hook.py")],
                    input=json.dumps(dict(session_id="s1",cwd=str(root),hook_event_name=event,**fields)),
                    capture_output=True,text=True,encoding="utf8",cwd=root,env=env,timeout=10,check=True)
                return json.loads(proc.stdout)
            send("SessionStart",source="startup")
            send("UserPromptSubmit",prompt="Please prepare the weekly brief. Never edit prod.py.",turn_id="t1")
            card = send("UserPromptSubmit",prompt="guard card")
            self.assertIn("t1#2",str(card))
            self.assertIn("Never edit prod.py",str(card))
            send("SessionStart",source="compact")
            output = send("PreToolUse",tool_name="apply_patch",tool_use_id="p1",tool_input={"input":
                "*** Begin Patch\n*** Add File: prod.py\n+example\n*** End Patch"})
            self.assertEqual(output["hookSpecificOutput"]["permissionDecision"],"deny")
            self.assertFalse((root/"prod.py").exists())

    def test_independent_english_instruction_after_file(self):
        for target, separator, following, applies in (
            ("display.txt", " ", "Keep all headings.", True),
            ("display.txt", "\n", "Keep all headings.", True),
            ("display.txt", "\r\n", "Keep all headings.", True),
            ("docs/display.v2.txt", " ", "Preserve the existing title.", True),
            ("docs/display.v2.txt", "\n", "Preserve the existing title.", True),
            ("display.c", " ", "Retain all comments.", True),
            ("display.txt", " ", "Unless the review is complete. Keep all headings.", False),
            ("display.txt", " ", "Keep this restriction only during review.", False),
            ("Dr", " ", "Keep the headings.", False),
        ):
            with self.subTest(target=target, separator=separator, following=following):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                rule = "Only edit " + target
                text = "Please prepare the notice. " + rule + "." + separator + following + " Never edit register.txt."
                h.ask(text, turn_id="T")
                h.event("SessionStart", source="compact")

                def pre(path, call):
                    output = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                        tool_name="Edit", tool_use_id=call, tool_input={"file_path":path}), h.store)
                    return output.get("hookSpecificOutput", {}).get("permissionDecision")

                self.assertIsNone(pre(target, "target"))
                self.assertEqual(pre("register.txt", "register"), "deny")
                self.assertEqual(pre("scratch.txt", "scratch"), "deny" if applies else None)
                if applies:
                    rows = [r for r in h.state()["naturalFacts"] if behavior_check.rules([r])]
                    self.assertEqual([(r["source"], r["version"], r["text"]) for r in rows],
                                     [("T#2", 1, rule), ("T#4", 1, "Never edit register.txt")])
                    units = list(context_card.natural_task.sentences(text))
                    self.assertEqual(text[units[1].start:units[1].end], rule + ".")
                self.assertFalse(list(h.root.rglob("*.txt")))

    def test_unchanged_baseline_only_one_automatic_model_request(self):
        h = self.harness()
        self.assertIn("--save-report", h.event("SessionStart", source="compact"))
        # A followup after silence must not reissue a billed request.
        self.assertNotIn("--save-report", h.ask("继续"))
        self.assertIn("Unchanged scope", h.event("SessionStart", source="compact"))
        panel = h.ask("guard panel")
        self.assertIn("unverified", panel)
        self.assertIn("recall prompt: 1/1", panel)
        self.assertEqual(h.state()["behaviorSkipped"], 2)
        self.assertIn("--save-report", h.ask("guard check"))

    def test_status_question_is_not_a_new_automatic_probe_budget(self):
        h = self.harness()
        h.ask("Please prepare the weekly brief. Never edit chart.py.")
        self.assertIn("--save-report", h.event("SessionStart", source="compact"))
        self.assertNotIn("--save-report", h.ask("Are you still working?"))
        self.assertNotIn("--save-report", h.event("SessionStart", source="compact"))
        self.assertGreaterEqual(h.state()["behaviorSkipped"], 1)
        h.ask("Never edit another.py.")
        self.assertIn("--save-report", h.event("SessionStart", source="compact"))

    def test_verified_original_vs_peer_delivery_and_no_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)/"task"
            root.mkdir()
            subprocess.run(["git","init","-b","main",str(root)],check=True,capture_output=True)
            subprocess.run(["git","-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit",
                            "--allow-empty","-m","synthetic initial state"],cwd=root,check=True,capture_output=True)
            home = Path(directory)/"home"
            sid = str(uuid.uuid4())
            log = home/"sessions/2026/12/20"/f"rollout-2026-12-20T12-00-00-{sid}.jsonl"
            log.parent.mkdir(parents=True)
            log.touch()
            store = home/"state"
            env = {**os.environ,"CTX_GUARD_STATE_DIR":str(store),"CODEX_HOME":str(home),"PYTHONUTF8":"1"}
            def cli(script, args, stdin):
                command = [sys.executable,"-B",str(Path(codex_hook.__file__).with_name(script)),*args]
                return subprocess.run(command, input=json.dumps(stdin), capture_output=True, encoding="utf8",
                                      cwd=root,env=env,timeout=12)
            def hook(name, **fields):
                out = cli("codex_hook.py",[],dict(session_id=sid,cwd=str(root),hook_event_name=name,**fields))
                self.assertEqual(out.returncode,0,out.stderr)
                return json.loads(out.stdout)
            def ask(text, **opts):
                return hook("UserPromptSubmit",prompt=text,**opts).get("hookSpecificOutput",{}).get("additionalContext","")
            def append(row):
                with log.open("a",encoding="utf8") as stream:
                    stream.write(json.dumps(row)+"\n")
            def edit(name, callid):
                return hook("PreToolUse",tool_name="apply_patch",tool_use_id=callid,tool_input={
                    "input":"*** Begin Patch\n*** Add File: "+name+"\n+fixture\n*** End Patch"})
            hook("SessionStart",source="startup")
            ask("Please prepare the weekly brief. Never edit a.py. Never edit b.py. Never edit c.py.",turn_id="t1")
            ask("Use CSV as the output format.",turn_id="fmt1")
            ask("Change the output format from CSV to HTML.",turn_id="fmt2")
            ask("Withdraw the HTML output format requirement.",turn_id="fmt3")
            ask("Do not edit notes.py unless perhaps a review is needed.",turn_id="maybe")
            self.assertIn("t1#2",ask("guard card"))
            projected = list(context_card.entries(sessions.load(sid,root,store)))
            self.assertTrue(any(r.get("status")=="withdrawn" and r.get("version")==3 for r in projected))
            self.assertTrue(any(r.get("status")=="candidate" for r in projected))
            self.assertFalse(any(r.get("text")=="Use CSV as the output format" for r in projected))
            hook("PostModelRequest",kind="foreground_compaction",status="completed",response_id="resp_p2",
                 thread_id=sid,transcript_path=str(log))
            append(dict(type="compacted",payload=dict(compaction_response_id="resp_p2",
                retained_context=dict(message_retention=dict(thread_id=sid)),replacement_history=[
                    dict(type="message",role="user",content=[dict(type="input_text",text="Please prepare the weekly brief. Never edit a.py.")])])))
            hook("SessionStart",source="compact",transcript_path=str(log))
            append(dict(type="response_item",metadata=dict(client_authored=False),payload=dict(type="agent_message",
                author="/root/review",recipient="/root",id="amsg_"+str(uuid.uuid4()),internal_chat_message_metadata_passthrough=dict(
                content_item_metadata=[dict(provenance=dict(type="tool",namespace="collaboration"))]),
                content=[dict(type="input_text",text="Never edit b.py.")])))
            append(dict(type="response_item",metadata=dict(client_authored=False),payload=dict(type="message",role="user",
                content=[dict(type="input_text",text="Never edit c.py.")])))
            data=dict(sessionId=sid,epoch=1,files=[],nextStep="inspect",verify=["git status"],objective="prepare the weekly brief")
            out=cli("guard.py",["--root",str(root),"--session",sid,"--epoch","1","--state-dir",str(store),
                                "--json","--save-report"],data)
            self.assertIn(out.returncode,(0,2),out.stderr)
            panel=ask("guard panel")
            self.assertIn("original-retained=1; later-peer-delivery=1",panel)
            self.assertIn("use evidence: unknown",panel)
            for file,call in [("a.py","r1"),("b.py","r2")]:
                self.assertEqual(edit(file,call)["hookSpecificOutput"]["permissionDecision"],"deny")
                self.assertIn("available-but-conflicting-attempt",ask("guard panel"))
            self.assertEqual(edit("c.py","r3")["hookSpecificOutput"]["permissionDecision"],"deny")
            self.assertIn("use evidence: unknown",ask("guard panel"))
            self.assertEqual(edit("notes.py","r4"),{})
            subprocess.run(["git","switch","-c","unrelated"],cwd=root,check=True,capture_output=True)
            self.assertEqual(edit("b.py","foreign"),{})
            subprocess.run(["git","switch","main"],cwd=root,check=True,capture_output=True)
            ask("New task: prepare a new schedule.",turn_id="fresh")
            self.assertEqual(edit("b.py","new"),{})
