![Anti-Derailment Engineering: keep AI on the goal you set. The panel shows the user's words "Only update the design spec this round. README comes later." and three ways forward: a gap remains so continue, criteria met so wrap up, or a new criterion that the user decides. At the bottom is real checker output: ctx-guard YELLOW no verification command.](docs/assets/anti-derailment-hero-en.png)

# Anti-Derailment Engineering

**Keep AI on the goal you set. Know the next step, and when to stop.** Recover the user's exact words, verify file versions and carry a task card you can inspect into a new session in Codex or DeepSeek Harness.

[Run the example](#run-the-example) · [Choose a host](#choose-a-host) · [What works today](#what-works-today) · [Evaluation](evaluation/README.md) · [中文首页](README.md)

## Why it exists

After long chats, compaction or a change of agent, a model can remember every sentence and still pick the wrong next step. These cases come from building this project and CEO Agent:

| Situation | What happened | Where it should be caught |
| --- | --- | --- |
| The deliverable changed | The user discussed how a future README should read; the AI edited the usage docs on the spot | Confirm which document this round delivers |
| A phase started too early | The user was still studying references and discussing design; the AI started building UI | Check the current phase before planning; building needs the user's go-ahead |
| The finish line kept moving | Every new counterexample became a new delivery condition | Ask whether it affects the promised result; changing acceptance criteria is the user's call |

**The user sets the direction; the AI works on its own within that agreement.** Small tasks follow the explicit request. Large projects follow a plan the user has confirmed. The AI may point out mistakes and argue with evidence, but the original decision stands until the user accepts a change. Anti-Derailment does not run interviews, schedules or staffing. It keeps the team on the confirmed agreement and stops when that agreement is met.

> [!NOTE]
> The table states design goals. The current plugins have no recorded run that caught these cases in advance. See [what works today](#what-works-today).

## Run the example

![The model retains “Do not publish” but omits a verification command. The check returns YELLOW, then GREEN after adding git diff --check.](docs/assets/handoff-check-en.png)

In a fresh checkout with Git and Python 3.9+, compare the same report with and without a verification command. No model, plugin or API key is required.

```sh
git clone https://github.com/Arid-G1FT/anti-derailment-engineering.git
cd anti-derailment-engineering
printf '%s\n' '{"verdict":"green","constraints":[{"text":"Do not publish","source":"user"}],"nextStep":"Review the patch","verify":[]}' | python3 -B skill/scripts/guard.py --report -
printf '%s\n' '{"verdict":"green","constraints":[{"text":"Do not publish","source":"user"}],"nextStep":"Review the patch","verify":["git diff --check"]}' | python3 -B skill/scripts/guard.py --report -
```

<details>
<summary>Windows PowerShell</summary>

```powershell
git clone https://github.com/Arid-G1FT/anti-derailment-engineering.git
cd anti-derailment-engineering
'{"verdict":"green","constraints":[{"text":"Do not publish","source":"user"}],"nextStep":"Review the patch","verify":[]}' | python -B skill/scripts/guard.py --report -
'{"verdict":"green","constraints":[{"text":"Do not publish","source":"user"}],"nextStep":"Review the patch","verify":["git diff --check"]}' | python -B skill/scripts/guard.py --report -
```

</details>

Look for `YELLOW` with `no verification command`, then `GREEN`. Both calls can exit with code 0. The checker inspects the supplied report and Git state. It checks the shape of the command without running it. A green result grants no permission to publish.

## Small tasks: just say it. Large projects: agree on a plan first

| Task | What you say | What Anti-Derailment does |
| --- | --- | --- |
| A small edit | "Change 'error' to 'task card not found' in the prompt. Only that line." | Keeps the current conversation. No card or task brief needed. Simple checks avoid extra model calls where possible |
| A long or large project | "We'll go in phases. This round, settle the product design. The usage guide comes later." | Agree with the AI on goals, key details, scope, limits and acceptance criteria, and keep them in a plan you confirmed. Use it to check for drift during development and handoff |

> [!IMPORTANT]
> Today you still need to bring the key agreements for the round into the conversation and check the task card. Putting a plan file in the project folder does not guarantee the plugin has read or applied it.

## Choose a host

Start with [Codex](codex-plugin/README.md) for native hooks or [DeepSeek Harness](dsh-plugin/README.md) for the `/guard` panel. DSH automatic checks can incur model charges. The Codex plugin ID remains `ctx-guard`. See [architecture](docs/how-it-works.md) and [upgrade notes](docs/publishing.md).

| Status | Meaning | What you see |
| --- | --- | --- |
| 🟢 Checked | The plan matches the agreements in effect | Shown quietly; no confirmation needed |
| 🟡 Needs review | Key evidence is missing, or an ambiguity would change the result | Resolved silently when possible; otherwise only the open question is asked |
| 🔴 Conflict | A plan or action crosses a confirmed boundary | The rule and affected steps are shown. "Blocked" is reported only after a refusal receipt |

No green light without a fresh, successful check. DSH has a persistent watchdog dock (`/guard show` restores it). In Codex, query with `guard panel` or `guard card`; the status line is not wired up yet.

## What works today

**Local beta candidate**, plugins Codex 0.2.2 and DSH 0.4.22. The first release centers on **manual whole-card handoff**: check the task card in the original session, then hand it to a new session on another host. Automatic cross-host continuation is out of scope.

| Observed | Not yet promised |
| --- | --- |
| Retractions affect only the named source; a neighbouring prohibition stays in force | Whether "OK" approves an idea or changes the task still depends on the phase |
| Both hosts refuse some native file operations that violate an explicit limit | Whether an operation is allowed is not the same as whether this round should touch that file |
| Delivery checks separate commits, merges, tests, independent review and deployment, and spot renamed or stale receipts | Delivery evidence cannot replace what the user actually asked for, or their authorization |
| In past two-way drills, both fresh tasks reached the correct next step from a card plus one instruction (an earlier card trial is still recorded as 11/16) | Manual continuation does not imply automatic sync. Reading a card grants no execution rights |
| Replay of the latest six fixes scored 42/43; the miss is DSH pausing handoff on an old task note, with the user's words and the prohibition still intact | The original verdict stands |

In one controlled DSH experiment (deepseek-flash, two tasks per arm, all answers correct), enabling the plugin changed total tokens by -0.6%, +28.0% and +49.9% at 0, 5 and 10 forced compactions. At 10 compactions almost all of the extra went to background self-check sub-sessions (239,227 tokens, 18 replies). Counts include cache reads and do not translate into billing.

## Design direction

From design spec v03. **Not implemented** and not part of the first beta.

- **Spot busy work.** Before adding tests, features or another fix, ask which delivery decision the step changes: continue if a gap remains, propose a correction if nothing new is known, wrap up when the agreement is met.
- **One lead agent, one shared reviewer.** When the user changes a decision once, the lead agent updates the affected work. A project shares one reviewer who did not build the change, called only on material changes.
- **One judgment, many hosts.** Share task cards, agreements and judgment; leave events, permissions and display to each host. About 7 of the original 10 capabilities do not depend on a specific host today.

This repository ships native adapters and a portable skill:

| Form | For | What it is |
| --- | --- | --- |
| [`dsh-plugin/`](dsh-plugin) | DeepSeek Harness | Native plugin: watchdog dock, `/guard check`, background self-check in a fork subagent, verdict written back to the conversation |
| [`codex-plugin/`](codex-plugin) | Codex | Native lifecycle hooks, recovery checks and manual task-card export; see the marketplace install and trust instructions. |
| [`skill/`](skill) | Claude Code, Codex, any Agent Skills harness | Portable `SKILL.md` + two dependency-free Python scripts that grade the same three tests |

The common self-check follows one rule; each native adapter documents its own evidence handling:

> The number of compactions is a timestamp. The verdict is behavioral:
> **A. can it recite the immovable constraints?**
> **B. can it list the changed files with reasons?**
> **C. can it give the next step and a runnable verify command?**

## Do not over-correct

Long contexts fail quietly, so the check has to be behavioral, not statistical. Equally important: **do not over-correct**. A healthy conversation must not be
graded yellow because it omitted a few scratch files. The evidence check starts
from the model's own verdict and only overrides it on hard contradictions. See
[`skill/references/policy.md`](skill/references/policy.md).

## Quick start

### DeepSeek Harness

```sh
# from a clone of this repo
dsh plugin --profile desktop add link:"$PWD/dsh-plugin"
```

Then confirm `@local/dsh-context-guard` is in the profile's
`dsh.profile.bundles`. Restart the app; **host changes require a full restart**,
client-only changes need a page refresh.

Automatic checks may incur model charges. To keep checks manual, set
`manualChecksOnly: true` under the plugin's `config` in the target profile
and restart. Verify the mode with `/guard status`. Turning off `autoProbe`
alone leaves other automatic triggers active. Explicit checks and handoff
requests can still incur charges.

Commands inside a conversation:

| Command | Effect |
| --- | --- |
| `/guard check` | Run a self-check and return the full verdict (green/yellow/red + reasons + evidence) |
| `/guard status` | Read-only status, no self-check, no model call |
| `/guard handoff draft` | Create a local draft without calling a model. Check it for private content before sharing. |
| `/guard handoff` | Send user messages and the proposed handoff to the current model for review. This may use a cloud provider and incur charges. |
| `/guard pin <constraint>` | Pin an immovable constraint that every check must recite |
| `/guard green\|yellow\|red [reason]` | Record a manual verdict (wins over evidence) |
| `/guard show` | Restore the dock after `×` hid it |
| `/guard reset` | Clear the current check/verdict |

Checks also fire automatically on **compaction**, when the next request would use
at least 70% of the model window by default, or every N steps (`stepProbeInterval`). When a
check lands on **red**, a popup above the composer asks whether to write a
handoff. Choosing "write" can send user messages and the draft to the current
model for review. This may incur charges. For local drafting only, dismiss the
prompt and use `/guard handoff draft`.

The model is asked to write ten sections (authorization boundaries,
objective and acceptance, a progress table with evidence, decisions and rejected
options, files with reasons, traps and failed attempts, current blockers, 3–5
next steps, constraints, and rerun commands). Check it before passing it to the
next session. Confirm permissions again in that session.

### Install the portable skill (manual checks)

For automatic Codex hooks and `guard card export`, follow the separate [native Codex marketplace installation and Hook trust guide](codex-plugin/README.md). The installer below does not install lifecycle hooks.

Clone and run the installer — it copies `skill/` into the right home for Claude
Code, Codex, or both:

```sh
git clone https://github.com/Arid-G1FT/anti-derailment-engineering.git
cd anti-derailment-engineering

# macOS / Linux
sh ./install.sh --both        # --claude / --codex to pick one, --force to overwrite
```

```powershell
# Windows (install.cmd is a thin wrapper around install.ps1)
.\install.cmd -Codex
```

**No git?** GitHub → **Code → Download ZIP**, extract, then run the same
installer from the extracted folder.

**No installer?** Copy `skill/` to `~/.claude/skills/ctx-guard` (Claude Code) or
`~/.codex/skills/ctx-guard` (Codex). That is the whole portable skill install: a folder with
`SKILL.md` plus scripts. No Node, no npm; Python 3.9+ is optional.

The installer respects `CLAUDE_SKILLS_DIR` and `CODEX_HOME` when you keep skills
somewhere else.

### Claude Code

After installing, run `/ctx-guard`, or just ask "should I start a new
conversation?" — the description lets Claude load it automatically.

### Codex

Codex loads `~/.codex/skills/<name>/SKILL.md` with the same Agent Skills format.
Invoke it explicitly (`ctx-guard`) or let it trigger from the description.

### Any other harness

Point the agent at [`skill/SKILL.md`](skill/SKILL.md) and give it a shell. The
scripts are dependency-free Python 3 (3.9+); without Python the skill falls back
to applying the policy by hand.

## What the portable skill runs

```sh
# 1. the model answers the three tests into a JSON report
#    (see skill/SKILL.md for the schema)
python3 skill/scripts/guard.py --root . --report .ctx-guard/report.json

# 2. optional: turn the same report into a handoff document
python3 skill/scripts/handoff.py --root . --report .ctx-guard/report.json
```

`guard.py` uses the git working tree as ground truth (or a session write log via
`--session-files` when your harness can list what it wrote). Exit code `0` means
green/yellow, `2` means red, `1` means malformed input.

The skill deliberately keeps the A/B/C answer **out of the user's conversation**:
the model writes it to a temp file, the script grades it, and only the verdict
block is printed.

## Standalone skill verdict policy

This table applies to `skill/scripts/guard.py`. In the new Codex and DSH plugins a sparse file list alone never triggers handoff.

| Hard contradiction | Verdict |
| --- | --- |
| Report admits it cannot recall constraints/rules | 🔴 |
| More than 90% of changed files omitted, with at least 10 omissions | 🔴 |
| ≥10 files written but the report lists none | 🔴 |
| ≥3 files changed, report lists none (fewer than 10) | 🟡 |
| More than half of changed files omitted (and ≥2) | 🟡 |
| At least 3 files absent from the baseline and more than half of the report | 🟡 |
| No next step, or no runnable verify command | 🟡 |

Everything else is a note, never a demotion: a few omitted helper files,
shell-written paths outside git, honestly declared unknowns, short reasons,
"no constraints" when nothing was pinned. Full rules and thresholds:
[`skill/references/policy.md`](skill/references/policy.md).

## Repository layout

```
dsh-plugin/          DeepSeek Harness plugin (host + client + tests)
skill/               Portable Agent Skill
  SKILL.md           protocol, triggers, output contract
  scripts/guard.py   deterministic evidence check
  scripts/handoff.py seven-section handoff document
  references/        verdict policy
  tests/             python unit tests
docs/upgrading-dsh.md  how to keep the plugin working across DSH releases
```

## Tests

```sh
# plugin (run each file; `node --test test/` spawns children that some sandboxes block)
node dsh-plugin/test/core.test.mjs
node dsh-plugin/test/host.test.mjs
node dsh-plugin/test/client.test.mjs
node dsh-plugin/test/beta.test.mjs

# skill
python -m unittest discover -s skill/tests -p "test_*.py"
```

## Keeping up with DSH releases

The plugin only uses public harness seams, but DSH is still pre-1.0 and those
seams can move. [`docs/upgrading-dsh.md`](docs/upgrading-dsh.md) lists the exact
surface, a five-minute upgrade checklist, and the version-bump rules.

Short version: update `engines.dsh` to the releases you actually tested, run the
tests, restart the app, run `/guard check` once, and bump the projection
`STATE_VERSION` whenever the fold semantics change.

## DSH plugin market

The repository was renamed to anti-derailment-engineering. The external registry may still show the original listing. Check the installed source and version. See [registry notes](docs/publishing.md).

## License

MIT — see [LICENSE](LICENSE).
