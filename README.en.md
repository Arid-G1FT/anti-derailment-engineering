# Anti-Derailment Engineering

**After a long coding session, check which instructions still apply.** Look up the user's words, verify file versions and prepare a handoff you can inspect in Codex or DeepSeek Harness.

[Run the example](#run-the-example) · [Choose a host](#choose-a-host) · [Evaluation](evaluation/README.md) · [中文首页](README.md)

![The model retains “Do not publish” but omits a verification command. The check returns YELLOW, then GREEN after adding git diff --check.](docs/assets/handoff-check-en.png)

## Run the example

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

## Choose a host

Start with [Codex](codex-plugin/README.md) for native hooks or [DeepSeek Harness](dsh-plugin/README.md) for the `/guard` panel. DSH automatic checks can incur model charges. The Codex plugin ID remains `ctx-guard`. See [architecture](docs/how-it-works.md) and [upgrade notes](docs/publishing.md).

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

## Why

Long contexts do not fail loudly. They fail by quietly losing the constraint from
turn 3, the reason a plan was rejected, or which file was already edited — and
then the model starts re-litigating settled decisions. The failure is invisible
until you look for it, so the check has to be behavioral, not statistical.

Equally important: **do not over-correct**. A healthy conversation must not be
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
