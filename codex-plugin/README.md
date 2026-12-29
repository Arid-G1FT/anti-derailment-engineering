# Codex 压缩恢复检查

独立核对项目交付时，可用 `guard.py --final-delivery <私有卡根目录> --session <ID> --root <工作区> --json`。见[证据要求与示例](../docs/final-delivery.md)。

这个适配器通过 Codex 生命周期事件触发回忆检查。原有独立技能的 `--task-dir` 及 DSH 的 `/guard reconcile` 继续核对用户提供的结构化材料，不能用来证明宿主已读取压缩后的回忆。

[插件 0.2.2 公测候选使用说明](../docs/ctx-guard-beta.md) · 用 `guard panel` 查看状态、影响和处理办法。

## 构建和验证

在仓库根目录使用 Python 3.11 和 Git，分别运行两个独立测试进程。

```sh
python -B -m unittest discover -s codex-plugin/skill/tests -p "test_*.py"
python -B -m unittest discover -s skill/tests -p "test_*.py"
python -B scripts/build_codex_plugin.py
```

构建仅打包清单、Hook 配置和所需运行脚本。默认目录为 `dist/codex-marketplace`。重复构建可用 `--output` 指向新的空目录。首次安装先审阅脚本和 Hook，使用本机 Codex CLI：

```sh
codex plugin marketplace add ./dist/codex-marketplace --json
codex plugin add ctx-guard@context-sentinel-local --json
```

已有同名市场时先核实来源，避免重复注册。通用 `install.cmd` / `install.sh` 只安装手动技能。受管技能的目录为 `codex-plugin/skill`，自动检查需要另外安装上面的原生插件。

## 装好后怎样确认

1. **看安装状态。** 在同一个 Codex 环境运行 `codex plugin list --marketplace context-sentinel-local --json`。核对 `ctx-guard` 的来源目录、版本、`installed` 和 `enabled`。列表可能含本机路径，无需公开粘贴。
2. **看安装内容。** 在准备使用的仓库版本运行 `python -B scripts/build_codex_plugin.py --check-installed`。它只读比对当前版本随包分发的文件。默认检查 `~/.codex`，设置了 `CODEX_HOME` 时按该目录检查。相同版本号也可能有不同内容。它不会安装、授信或执行缓存中的脚本，也不检测额外文件。
3. **看本次响应。** 在 Codex 中审阅 Hook 命令和来源，只批准你确认要运行的命令。Windows 需要能执行 `python`，其他系统需要 `python3`。完全重开并新建一个测试会话，输入 `guard status`。看到「本次消息 Hook 已响应」并核对版本，才能确认本次消息触发了检查。历史记录、信任计数和普通文字回复都不能证明本次生效。工具读取和压缩后的检查还需各自的实际事件。

### 初次使用 CLI 时如何逐项审阅

如果看到 `Hooks need review`，选择 `Review hooks`。进入对话后也能用 `/hooks`。这是审阅面板，在面板内看不到聊天输入框。

1. 想先启用会话启动和消息检查，分别选 `SessionStart` 和 `UserPromptSubmit`，按 Enter 打开单项。即使界面显示 `Unnamed hook`，也要核对事件、来源 `ctx-guard@context-sentinel-local` 和命令。先审阅安装包中的 `skill/scripts/codex_hook.py` 及相关脚本。信任后命令可以在沙箱外执行。
2. 只在单项页底部显示 `t trust` 且你认可该命令时，才按 `t`。看到 `[x]` 和 `Trusted` 就已保存，按 Esc 返回。总表的 `t trust all` 会一次信任所有项。不同版本请以当前界面为准。
3. 回到总表确认这两项的 `Active` 都是 1，按 Esc 退出。用 `/new` 新建会话，若询问位置，可选 `Use current Git worktree` 留在当前项目。单独发送 `guard status`，不加斜杠。

「本次消息 Hook 已响应」只证明本次消息触发了检查。要确认启动检查也已运行，请单独核对新会话的 `SessionStart` 事件记录。只启用上述两项时，普通包的信任记录可以是 2/6，Windows 专用包可以是 2/7。空白任务显示「尚未评估」很正常。若要观察工具读写、模型请求或会话结束，请分别审阅对应事件。信任记录的数量不能证明事件实际运行。[Codex Hook 说明](https://developers.openai.com/codex/hooks/)列出了各事件和退出检查的 3 秒上限。

**更新本地市场。** 先保留旧包并确认本地改动。用目标提交构建到新的空目录，核对后更新原注册位置里的市场内容。重新运行 `codex plugin add ctx-guard@context-sentinel-local --json`，再按上面三步核对。单独重开或查看列表可能仍使用旧缓存。若未收到本次响应，检查当前环境、来源、Hook 信任和 Python 命令。

**停用。** 如需卸载这个原生插件，运行 `codex plugin remove ctx-guard@context-sentinel-local --json`。重开并检查该市场的安装列表。卸载插件不代表历史证据、手动技能或保存的信任记录已清除。

## 长消息中的文件限制

Codex 对普通消息去掉首尾空白后按字符计数。达到 512 字符时整条跳过自动采集，已有的限制和授权仍按当前任务范围判断。看到未采集提示时，请在同一任务里用单独的短消息重发完整文件限制，包括适用条件和例外，再用 `guard card` 核对记录。

For automatic collection, Codex counts characters after trimming surrounding whitespace. At 512 characters or more it skips the whole message. Resend each complete file restriction, including its conditions and exceptions, in a short separate message. Check it with `guard card` and keep following the current authorization.

首条消息如有明确的本人和主线程来源，也可在会话启动前提示。提示不建账，首条重放时可能再次显示。会话已有账本后，同回合在近期观测记录中的重放会去重。

A first message explicitly attributed to the user on the main thread can trigger the notice before startup. The notice opens no ledger and may appear again if that turn is replayed. An existing session deduplicates replays while the turn is in its recent observations.

## 撤回一条已记录的文件限制

例如，同一次任务里你要求保留两份文件，后来只想撤回其中一句。操作按**原话来源**区分。同名文件的另一条限制、手动固定项、长期禁令和宿主权限仍各自有效。撤回不会授予编辑权限，也不会改写已经发出的交接单。

1. 回到原项目的主对话，单独发送 `guard withdraw`。先核对可选原句、版本和来源。无法确认目标、来源或句子边界时保留原限制。
2. 仅当帮助中出现预览命令时，在同一对话单独发送 `guard withdraw preview 来源编号`。将最后一段换成上一步列出的完整编号，例如 `B#1`。这一步只发起核对。终端参数、聊天里的同意或旧消息都不能确认。
3. 在本机窗口核对项目、对话、任务、原话和保留项。只有内容一致时才点击「核对这一条 · 使用 Windows Hello」。单纯切换标签不会把操作转到另一个对话，也不保证取消。要取消，请关闭窗口或点「取消」。
4. 核对限时两分钟。中断、收到新消息、任务或版本变化时需重新发起。其他会话的活动也可能取消预览。没有明确结果时，先用 `guard card` 查看当前限制。要重新评估，请发送 `guard check`。如需交接，请重新生成 `guard card export`。

### 升级后仍被旧限制拦截

旧版可能把未采纳提案中的文件限制存进原任务。若账本只保留请求首行，且无法核实该条限制来自本人的哪一句，升级后仍保留预检查。看到「来源待核验」时，请对照原对话核实。其他未绑定来源也可能有这个标记，不能据此判断它是误收的提案。

1. 在原对话确认任务范围并完成首报。将拒绝提示中的 `guard read` 和后面的 16 位条目编号一起单独发送，逐条查看冲突项。编号只用于查询，不能用于撤回。提示最多列三条，可用 `guard card` 核对全部限制。
2. 比对原话、来源和同文的其他限制。缺少原始绑定的旧条目不能在原任务内单独撤回。重新发送同一句话、补写首报或核对其他条目都不能解除它。请暂停受影响的写入，继续其他已授权步骤。
3. 手动交接前重新查看 `guard card export`，保留待核项、独立禁令和长期限制。切换任务会改变整项任务的适用范围，不应用来绕过单条限制。查询、导出和切换任务都不授予写入权限。

### Windows 专用包的核对条件

普通包可查看来源。本人核对需要 Windows 本机专用包、默认状态目录、原项目和支持相应事件的 Codex。请在 `/hooks` 逐项审阅命令与来源，特别是消息提交 `UserPromptSubmit` 和中断 `Interrupt`。专用包有七项事件。信任数不能证明中断已送达。当前适配仍需在实际宿主核对，不要据此移除其他保护。

请先在独立工作树内开始本次任务，审阅 `SessionEnd` 后再决定是否启用。若另一个会话尚未记录结束，沿用同一工作树可能让两个会话都被标为共享。已标记的会话保持只读核对。补做首报或关闭另一个标签都无法解除这项限制。可用 `guard card` 查看原限制，新会话也不能替旧会话撤回。

开发者可在 Windows x64 的 Visual C++ 开发者终端中使用 Windows SDK 和 Node-API 头文件。以下命令从仓库根目录构建两个专用包，输出目录必须尚未创建。

```powershell
python -B scripts/build_windows_review.py --node-include "<包含 node_api.h 的目录>" --output "<新目录>"
```

Codex 市场位于输出目录的 `codex-marketplace`，DeepSeek Harness 包位于 `dsh-plugin`。安装专用包后，在同一环境运行 `python -B scripts/build_codex_plugin.py --check-installed --windows-reference "<新目录>/build/owner-review.node"`，只比对可信构建的文件。不要混用两次构建的核验组件与插件。

手动提交首报时，从宿主或本次 `guard check` 的检查提示取得原会话 `sessionId`。通过 `guard status` 或 `guard show` 查看压缩轮次 `epoch` 和文件限制版本 `fileReviewGeneration`。也可运行 `python -B codex-plugin/skill/scripts/session_state.py status --session "<会话 ID>" --root "<项目目录>"` 核对三者。撤回后把最新的 `fileReviewGeneration` 作为整数写入报告，只有值为 0 时可省略。报告中每条现行文件限制分别填写 `constraints[].text` 和精确的 `source`（例如 `B#1`）。如带 `version`，需与原句的整数版本一致。旧报告不能代替新核对。

## 如何理解结果

- 首报匹配只说明报告列出的路径与账本相符。单独列出其中有压缩保留引用、有压缩后送达引用、首报来源未明的数量。宿主不能证明模型凭什么写出某个路径，主动回忆标为无法核验。首报所列约束同理。
- 按路径去重时，依次采用已证实压缩保留、压缩后送达、首报来源未明、路径重新识别、不可核验。例如首报匹配 4 条，审核消息提到 7 条，其中 3 条也在首报中，未证实压缩保留。随后 Git 列出全部 22 条，分别计入送达 7 条、首报来源未明 1 条、路径重新识别 14 条。后来的读取无法说明首报来源。保留数为零只说明缺少可读证明。引用路径不能证明文件正文仍在上下文中。
- 自动核对仅限宿主指定的当前会话。本次压缩响应、线程和文件身份均吻合时，才从本次压缩事件的可读替换历史中核对用户与助手消息。压缩后至首报前的独立代理消息和完成通知单列为送达。两段各限 512 KiB，缺失或超限的证据不作推断，不解密。
- 引用需用反引号标出相对路径，可带行号。另一个工作树的短引用须在提交树内唯一可定位。哨兵只给匹配的账本条目附来源编号，不保存消息正文。旧报告中有出处的压缩后送达单列，旧版一般上下文引用按不可核验展示，无法拆分的汇总标为旧版来源未区分。
- `guard status` 单列“本轮工具读取”（`liveContentReads`）。同一会话、任务和压缩轮次内，当前账本中工作区内的文件可以直接累计，无需先提交报告。已登记的外部路径仍须匹配有效评估。仅认主会话实际送达的独立读取回执。切换任务、新压缩、会话关闭后重开或工作区转为共享时重计。
- “上次核对”保留原报告的证据边界，不会用报告前或报告过期后的读取补齐。状态中最近工具 Hook 的版本和时间可用于核对自动采集。安装成功、已信任或其他 Hook 响应都无法证明本轮工具事件已送达。
- 正文分两层显示。最近操作区分仅列名、部分读取、完整读取和不可核验。按文件汇总时，各文件只落在单次读全、同版分段读全、部分读取或不可核验中的一类。跨版本读取另行标记。Git 列出 22 个路径，只能说明该次未返回正文。
- 例如一个 5 行文件，三次分别读第 1 行、第 2–3 行和第 4–5 行。如果每次的内容版本和行坐标相同，就记作同版分段读全。重复、重叠和乱序按行号去重，缺一行仍为部分。单次返回所有行才算单次读全，随后同版部分读取不撤销该回执。交接时显示最长片段和至多 7 个其他范围，核对时保留所有必要范围的依据。
- 版本来自当次核对的原始字节指纹。观测到另一个版本就重新累计，切回旧版也要重新开始。观测到写入或成功读取却无法核实版本时，中断累计并标待核验，直到下次明确读取时重新计数。写入时不主动打开改动文件。旧版缺少指纹的回执仅作历史记录。结果只说明已观测的工具返回，无法证明两次观测之间绝无变动。
- PowerShell 示例有 `Get-Content -LiteralPath 'src/a.py' -First 2`、`Get-Content src/a.py | Select-Object -Skip 2 -First 3`（第 3–5 行）、`(Get-Content src/a.py)[2..4]` 和 `Get-Content src/a.py -Tail 2`。也识别 `Select-Object -Index (2..4)`、`-Last` 和单次全文读取。单行文件要用 `@(Get-Content src/a.py)[0]` 按行取值，普通括号会取字符。
- POSIX 示例有 `head -n 2 -- src/a.py`、`sed -n '3,5p' src/a.py`、`tail -n 2 -- src/a.py`、`tail -n +3 src/a.py` 和 `cat -- src/a.py`。只识别静态、连续的单文件选择。定位中间行和末尾行可在内存内扫描本文件的换行边界。截断、失败、空输出和无法对应的文本不能证明范围。
- 限当前账本内的单个本地普通小文件（≤64 KiB，核对片段须为非空白 UTF-8 文本），跳过链接。明确读取后，在本机临时核对同一文件的全部字节以识别版本。只记结论、版本标识、行数、行范围和回执编号，不保存正文，不按清单批量读取。回执只说明当次工具返回的内容，无法证明模型理解、保留或文件至今未变。旧版 `reread` 和手工补核只作路径证据。
- 首报与后续补查分开保存。相同会话、代次、证据版本及报告摘要才能补核。详细格式见 [核对规则](skill/references/policy.md)。
- Codex 有时只把标准输出交给 Hook。对单条 `git diff --name-only`，哨兵用固定的只读 Git 查询核实完整路径序列。对依次显示干净分支状态、提交摘要、父提交差异的组合命令，还会检查提交号和紧随其后的路径段。只支持会话 Git 根或账本绝对路径唯一指向的工作树根。独立复核记为 `git-check:`，不推断原命令退出码。
- 分开登记阶段限制与持续禁令。明确确认阶段切换或替换规则版本时记录用户来源。未标阶段的旧约束继续生效，系统不会自动拆解旧记录。
- 在明确切换任务前，使用 `guard card export` 取得用户可核对、手动复制的交接草稿（当前卡及最多 16 条合格请求首行，不保证完整消息或历史）。接手时按最新用户要求核对，不恢复旧权限、不自动传输；源范围不明则不导出。
- Codex 发出压缩完成事件才触发压缩检查。使用 `guard check` 可手动检查。用 `guard show` 查看运行状态与证据范围。
- 审核采用独立记录。完整一句批准条件可以和另一句同列。含糊的改述仍需核对，遗漏关键禁令、明确违反边界时仍判红。
- 同一 PR 和提交的审核进度变化单列为待核实，不会将自述转为已验收。旧口径结果保留为历史。
- 如果聊天目录与工作树不同，优先报告绝对路径。仅使用明确、唯一的本地工作树核对相对路径。文件匹配不参与健康评分，部分账本无法证明全量清单。
- PowerShell 内置读取命令仅做入口识别。检查器不执行用户列出的计划。
- 规则使用有限的文本和结构化比对，无法判断任意同义句。自动结论未经人工抽验。
