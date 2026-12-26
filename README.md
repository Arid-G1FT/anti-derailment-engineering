![防脱轨工程 · Anti-Derailment Engineering](docs/assets/cover.jpg)

# 防脱轨工程

**对话压缩之后，AI 还记得你撤回了哪条要求吗？**

你说过「可以改代码，先别发布」，中途又换了验收标准。几十轮之后，你只发了一句「继续」。防脱轨工程让你在继续之前查到任务限制、文件读取记录和还缺的验证步骤。需要换会话时，可以生成一份供你核对的交接材料。

**Anti-Derailment Engineering** checks constraints, file evidence and next steps across long coding sessions. The plugin and command names remain `ctx-guard` and `guard`.

[![CI](https://github.com/Arid-G1FT/anti-derailment-engineering/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Arid-G1FT/anti-derailment-engineering/actions/workflows/ci.yml)
[![License MIT](https://img.shields.io/badge/license-MIT-385642)](LICENSE)
[中文指南](README.zh-CN.md) · [English](README.en.md) · [设计与实现](docs/how-it-works.md) · [评测](evaluation/README.md) · [参与贡献](CONTRIBUTING.md)

## 先看一次判断

下面是一个独立的本地示例。模型自评可以继续，列出了「禁止发布」，也知道下一步要审查补丁，却没写如何验证。用 Python 3.9+ 在新检出的仓库根目录运行，无需 API 密钥、插件或模型。

```sh
git clone https://github.com/Arid-G1FT/anti-derailment-engineering.git
cd anti-derailment-engineering
printf '%s\n' '{"verdict":"green","constraints":[{"text":"Do not publish","source":"user"}],"nextStep":"Review the patch","verify":[]}' | python3 -B skill/scripts/guard.py --report -
```

<details>
<summary>Windows PowerShell 命令</summary>

```powershell
git clone https://github.com/Arid-G1FT/anti-derailment-engineering.git
cd anti-derailment-engineering
'{"verdict":"green","constraints":[{"text":"Do not publish","source":"user"}],"nextStep":"Review the patch","verify":[]}' | python -B skill/scripts/guard.py --report -
```

</details>

```text
ctx-guard · 🟡 YELLOW
reasons: no verification command; the model self-reported green, but the evidence disagrees (evidence: YELLOW)
```

把 `"verify":[]` 换成 `"verify":["git diff --check"]`，在干净工作区再次运行，预期是 🟢 GREEN。脚本只粗查命令的长度和字符格式。**它不会替你执行命令，也不会批准发布。** 两种颜色都可能返回退出码 0。

## 在自己的工具里试用

| 你使用的工具 | 从这里开始 | 第一条命令 |
| --- | --- | --- |
| [Codex 原生插件](codex-plugin/README.md) | 构建本地 marketplace，安装并核对 Hook 信任状态，开一个新会话 | `guard panel` |
| [DeepSeek Harness 插件](dsh-plugin/README.md) | 在目标 profile 安装后完全重启 DSH | `/guard status` |
| [Claude Code 或 Codex 手动技能](README.zh-CN.md) | macOS / Linux 运行 `sh ./install.sh --codex`，Windows 运行 `.\install.cmd -Codex`。Claude Code 改用 `--claude` 或 `-Claude` | 按 [SKILL.md](skill/SKILL.md) 发起自检 |

DSH 可直接从源码安装。把 `desktop` 换成你的 profile 名。插件默认自动自检，可能调用宿主模型并计费。

```sh
dsh plugin --profile desktop add github:Arid-G1FT/anti-derailment-engineering#path:/dsh-plugin
```

如果已从旧仓库安装，请先在原 profile 查 `/guard status`，避免重复安装。旧名 `ctx-handoff-sentinel` 和 **CTX Guard** 仍可见于历史市场条目、测试与本地目录。[改名与升级说明](docs/publishing.md)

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

预期能看见发布前缺少独立验收回执。其他核对工作可以继续。若后续明确撤销要求，交接前请回看最新原话，尤其是导出里缺失的轮次。详见[双端试用指南](docs/ctx-guard-beta.md)。

## 它如何判断

| 问题 | 依据 | 实现 |
| --- | --- | --- |
| 还记得用户的限制吗 | 按字节预算保留关键约束，提示省略数量或部分回查编号 | [Codex 任务卡](codex-plugin/skill/scripts/context_card.py) · [DSH 会话恢复](dsh-plugin/lib/session-recovery.js) |
| 真读过当前版本的文件吗 | 把文件版本与返回的行范围一起核对，区分部分读取和读全 | [Codex 读取证据](codex-plugin/skill/scripts/recovery.py) · [DSH 读取证据](dsh-plugin/lib/read-evidence.js) |
| 本次交付有依据吗 | 主动运行[最终核对](docs/final-delivery.md)，用私有任务卡、原件和回执分别检查提交、合并、测试、独立验收与部署 | [交付核对](dsh-plugin/lib/final-delivery.mjs) · [打包入口](scripts/build_codex_plugin.py) |

[架构图、失败场景和源码导览 →](docs/how-it-works.md)

## 边界与下一步

**当前为本地公测候选。** Codex 0.2.0、DSH 0.4.20 是插件版本。手动交接时，Codex 导出最多 16 条符合条件的请求首行，DSH 本地草稿可能要求你重新确认目标。两者都不能替代原对话或转移权限。自动跨宿主接续仍在公测范围之外。

- **隐私和成本**　DSH 的 `/guard handoff draft` 在本地生成草稿。`/guard handoff` 会把用户原话和候选稿交给当前模型审核，可能经过云端并计费。分享前检查内容。[调用说明](dsh-plugin/README.md) · [可选同机引用协议](docs/51-consented-local-transfer.md)
- **验证**　[双端组件回归与配对实验](evaluation/README.md)区分脚本正确性、真实模型行为和人实际花费的监督时间。[开发评测记录](docs/how-it-works.md#一次开发评测记录)列出 6 组配对和 20 份交接盲评的结果。当前没有经过验收的节时比例。
- **下一步**　[#69 手动交接盲验](https://github.com/Arid-G1FT/anti-derailment-engineering/issues/69)关注最后一次更正、撤回要求、接手时需要的追问和监督成本。[变更记录](CHANGELOG.md)

## 参与项目

欢迎用一个最小合成对话说明问题，附上宿主、版本、你期望保留的约束和实际结果。请勿公开会话原文、真实项目路径或密钥。

[提交问题](https://github.com/Arid-G1FT/anti-derailment-engineering/issues/new/choose) · [贡献与测试](CONTRIBUTING.md) · [维护 DSH 兼容性](docs/upgrading-dsh.md) · [MIT 许可证](LICENSE)
