![防脱轨工程：让 AI 守住你确定的目标。右侧示意用户原话「这轮只改设计工程书，README 以后再改」，以及下一步的三种走向：确有缺口继续推进、约定已满足按约收尾、新增验收项须用户决定。底部是一次真实检查输出 ctx-guard YELLOW no verification command。](docs/assets/anti-derailment-hero.png)

# 防脱轨工程

**让 AI 守住你确定的目标，知道下一步该做什么、何时收尾。** 在 Codex 和 DeepSeek Harness 里找回用户原话、核对文件版本，换会话时带走一张可核对的任务卡。

[运行本地示例](#运行本地示例)　·　[选择宿主](#选择宿主)　·　[现在能做到哪里](#现在能做到哪里)　·　[查看评测](evaluation/README.md)　·　[English](README.en.md)

## 为什么需要它

长对话、上下文压缩、换执行者之后，AI 往往还记得每一句话，下一步却选错了。下面几类偏差都来自本项目和 CEO Agent 的真实研发过程。

| 场景 | 实际发生了什么 | 应该在哪一步纠正 |
| --- | --- | --- |
| 交付对象变了 | 用户在讨论「以后 README 该怎么写」，AI 当场改了使用文档 | 先确认本轮要交的是哪份文档 |
| 阶段走早了 | 用户还在研究参考作品、讨论设计，AI 已经开始做可操作的界面 | 生成计划前核对当前阶段，进入制作需要用户同意 |
| 验收终点后移 | 每发现一个新反例，就把它加成新的交付条件，终点越来越远 | 先判断是否影响已承诺的结果，改变验收标准由用户决定 |

防脱轨的分工很简单：**用户定方向，AI 在约定范围内自主完成。** 小事以明确要求为准，复杂项目以用户确认的规划书为准。AI 可以指出错误、提出反例、说服用户，但用户采纳之前维持原决定。防脱轨不接管需求访谈、项目排期或员工管理，只帮团队按已确认的约定推进，并在达到约定后停下来。

> [!NOTE]
> 上表说明的是设计目标。现有插件还没有在这些场景中提前拦住偏差的实测记录。已经验证过的能力见[现在能做到哪里](#现在能做到哪里)。

## 运行本地示例

![一次本地交接检查。限制是先别发布，下一步是复查补丁。验证命令为空时亮黄灯。补入 git diff --check 后再次检查，结果为绿灯。](docs/assets/handoff-check.png)

模型保留了「先别发布」，也写了下一步要复查补丁，却没写如何验证。检查器会指出这个缺口。**绿灯只说明这份报告满足当前检查条件。** 命令仍要自己执行，发布仍需单独授权。

准备 Git 和 Python 3.9+。在新检出的干净目录中连续检查两份报告，两份输入只差一条验证命令。无需插件、模型或 API 密钥。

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

**预期输出节选**

```text
ctx-guard · 🟡 YELLOW
reasons: no verification command; the model self-reported green, but the evidence disagrees (evidence: YELLOW)

ctx-guard · 🟢 GREEN
```

两次都可能返回退出码 0。脚本读取你传入的报告和 Git 工作区，粗查命令格式。要从真实会话捕获限制和文件读取记录，请选择下面的原生插件。

## 小事直接说，大事先定规划书

| 任务 | 你怎么说 | 防脱轨怎么做 |
| --- | --- | --- |
| 普通小改动 | 「把提示中的『出错』改成『未找到任务卡』，只改这一行。」 | 沿用当前对话，不要求先建卡或补写任务书。简单检查尽量不额外调用模型 |
| 周期长、规模大的项目 | 「整个项目分阶段推进。这轮先把产品设计谈清楚，使用指南以后改。」 | 先和 AI 谈清目标、关键细节、任务范围、能力边界和验收标准，整理成一份你确认过的规划书。后续开发和交接时用它核对有没有跑偏 |

> [!IMPORTANT]
> 当前版本仍需把本轮关键约定带入对话，并核对任务卡。只把规划书放进项目目录，不能保证插件已经读到或执行了全文。

## 选择宿主

| 你的目标 | 第一步 | 怎样确认 |
| --- | --- | --- |
| 在 Codex 对话中核对约束 | [安装并核对本地插件](codex-plugin/README.md)，审阅 Hook 后开启新会话 | 输入 `guard status`，确认本次消息 Hook 已响应 |
| 在 DeepSeek Harness 中使用 | [安装到指定 profile](dsh-plugin/README.md) 后彻底重启。自动自检可能计费。只想手动自检可设置 `manualChecksOnly: true` 后重启 | 输入 `/guard status` 查看自检方式 |
| 只在需要时手动检查 | [安装通用技能](README.zh-CN.md)，适用于 Claude Code 或 Codex | 按 [SKILL.md](skill/SKILL.md) 发起自检 |

项目英文名为 **Anti-Derailment Engineering**。Codex 插件仍叫 `ctx-guard`，DeepSeek Harness 使用 `/guard` 命令。从旧版升级前，先查当前安装来源，避免重复安装。[改名与升级说明](docs/publishing.md)

### 红黄绿是什么意思

| 状态 | 含义 | 你会看到什么 |
| --- | --- | --- |
| 🟢 已核对 | 本次所查的计划与有效约定一致 | 安静显示，不用等你点确认 |
| 🟡 有待核对 | 缺少关键依据，或存在会改变结果的歧义 | 能自己查清就不打扰；需要你选择时，只问当前分歧 |
| 🔴 有明确冲突 | 计划或动作触碰了已确认的边界 | 说明冲突依据和受影响的步骤。只有收到拒绝回执才说「已拦截」 |

未检查、结果过期或检查不可用时不亮绿灯。DSH 已有常驻哨兵条（点 × 隐藏后用 `/guard show` 恢复）；Codex 目前用 `guard panel` 或 `guard card` 在对话中查询，状态栏尚未接入。

## 让它记住一条限制

在有活动分支的测试项目里，把下面三行作为**一条消息**发送给已装好原生插件的宿主。

```text
目标：核对演示版
禁止发布
需要[发布]：独立验收回执
```

| 你想确认的事 | Codex | DSH |
| --- | --- | --- |
| 哪一步缺证据 | `guard panel` | `/guard panel` |
| 当时到底怎么说的 | `guard find 发布` | `/guard find 发布` |
| 换会话前留底 | `guard card export` | `/guard handoff draft` |

预期能看见发布前缺少独立验收回执，其他核对工作可以继续。若后续明确撤销要求，交接前请回看最新原话，尤其是导出里缺失的轮次。详见[双端试用指南](docs/ctx-guard-beta.md)。

## 从对话到交付

| 问题 | 依据 | 实现 |
| --- | --- | --- |
| 还记得用户的限制吗 | 按字节预算保留关键约束，提示省略数量或部分回查编号 | [Codex 任务卡](codex-plugin/skill/scripts/context_card.py) · [DSH 会话恢复](dsh-plugin/lib/session-recovery.js) |
| 真读过当前版本的文件吗 | 把文件版本与返回的行范围一起核对，区分部分读取和读全 | [Codex 读取证据](codex-plugin/skill/scripts/recovery.py) · [DSH 读取证据](dsh-plugin/lib/read-evidence.js) |
| 本次交付有依据吗 | 主动运行[最终核对](docs/final-delivery.md)，用私有任务卡、原件和回执分别检查提交、合并、测试、独立验收与部署 | [交付核对](dsh-plugin/lib/final-delivery.mjs) · [打包入口](scripts/build_codex_plugin.py) |

[架构图、失败场景和源码导览 →](docs/how-it-works.md)

## 现在能做到哪里

**当前为本地公测候选**，插件版本为 Codex 0.2.2、DSH 0.4.22。首版围绕**手动整卡交接**：在原会话核对任务卡，再交给另一个宿主的新会话接续。Codex 导出最多 16 条符合条件的请求首行，DSH 本地草稿可能要求你重新确认目标。两者都不能替代原对话或转移权限。自动跨宿主接续不在公测范围内。

| 已经观察到的结果 | 还不能据此承诺什么 |
| --- | --- |
| 改口与撤回有历史对照，撤回只影响指定来源，旁边的另一条禁令仍保留 | 一句「可以」究竟是认可想法还是改变任务，仍需结合当前阶段判断 |
| 两个宿主都能在部分原生文件操作前，拒绝违反明确限制的尝试 | 文件操作能否执行，与这一轮是否应该改这份文档，是两个问题 |
| 交付核对能分别检查提交、合并、测试、独立验收和部署，识别同名换版与旧回执 | 核对交付证据不能代替判断用户本来要什么，也不能代替用户授权 |
| 历史双向演练中，两次新题都能凭整卡和一句接手指令完成正确下一步（更早的整卡结果仍记 11/16） | 手动接续不能推断自动同步。读到交接卡不代表继承原任务的执行权 |
| 最近六单修复的实包回放为 42/43，未过的一项是 DSH 遇到旧任务说明时暂停交接，原话仍可查、禁令仍有效 | 原判保留，不为凑满分强行继续交接 |

**额外用量。** 一次历史受控实验（DSH + deepseek-flash，每组两道题、开关插件均全对）：

| 每场主动压缩 | 关闭插件 | 开启插件 | 相对变化 |
| --- | ---: | ---: | ---: |
| 0 次 | 230,818 | 229,436 | -0.6% |
| 5 次 | 359,161 | 459,592 | +28.0% |
| 10 次 | 477,484 | 715,889 | +49.9% |

10 次组的额外用量几乎都在后台自检的子会话（239,227 Token，18 次回复），主会话反而少 822。统计包含缓存读取，不能换算成账单涨幅；Codex 当时仅手动附卡，两端当前的实际开销仍待核。

- **隐私和成本**　DSH 的 `/guard handoff draft` 在本地生成草稿。`/guard handoff` 会把用户原话和候选稿交给当前模型审核，可能经过云端并计费。分享前检查内容。[调用说明](dsh-plugin/README.md) · [可选同机引用协议](docs/51-consented-local-transfer.md)
- **验证**　[双端组件回归与配对实验](evaluation/README.md)区分脚本正确性、真实模型行为和人实际花费的监督时间。[开发评测记录](docs/how-it-works.md#一次开发评测记录)可[逐次复算得分](docs/how-it-works.md#逐次评分摘要)。当前没有经过验收的节时比例。
- **下一步**　[#69 手动交接盲验](https://github.com/Arid-G1FT/anti-derailment-engineering/issues/69)关注最后一次更正、撤回要求、接手时需要的追问和监督成本。[变更记录](CHANGELOG.md)

## 接下来的设计方向

以下来自第 03 版产品设计工程书，**尚未实现**，也不加入首版公测清单。

- **识别无效推进**　准备加测、补功能或再修一次之前，先问「这一步能改变哪一个交付决定」。确有缺口就继续，没有新证据就提出纠偏，约定已满足就按约收尾。
- **主 Agent 统筹，共享独审**　用户只改一次决定，主 Agent 负责更新受影响的分工。项目先共用一名未参与实现的审核者，实质变化才追加独审，不层层加人。
- **一套判断，多个宿主**　任务卡、有效约定和判断尽量共用，只把事件、权限与展示留给宿主。目标是换宿主时保留八到九成能力；按原十项估算，目前约 7/10 不依赖特定宿主。
- **先省重复，再加能力**　优先去掉无变化的重复核对和注入。若只增加了提醒和等待、没有提前纠正实际偏差，就不增加常驻模型。

## 反馈与贡献

欢迎用一个最小合成对话说明问题，附上宿主、版本、你期望保留的约束和实际结果。请勿公开会话原文、真实项目路径或密钥。

[提交问题](https://github.com/Arid-G1FT/anti-derailment-engineering/issues/new/choose) · [贡献与测试](CONTRIBUTING.md) · [维护 DSH 兼容性](docs/upgrading-dsh.md) · [MIT 许可证](LICENSE)

[![CI](https://github.com/Arid-G1FT/anti-derailment-engineering/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Arid-G1FT/anti-derailment-engineering/actions/workflows/ci.yml)
[![License MIT](https://img.shields.io/badge/license-MIT-385642)](LICENSE)
