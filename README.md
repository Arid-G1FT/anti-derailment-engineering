# 防脱轨工程

**对话压缩后，先核对哪些要求还有效。** 在 Codex 和 DeepSeek Harness 里找回用户原话，检查文件版本，换会话时带走一份可核对的交接稿。

[运行本地示例](#运行本地示例)　·　[选择宿主](#选择宿主)　·　[查看评测](evaluation/README.md)　·　[English](README.en.md)

![一次本地交接检查。限制是先别发布，下一步是复查补丁。验证命令为空时亮黄灯。补入 git diff --check 后再次检查，结果为绿灯。](docs/assets/handoff-check.png)

### 为什么亮黄灯？

模型保留了「先别发布」，也写了下一步要复查补丁，却没写如何验证。检查器会指出这个缺口。**绿灯只说明这份报告满足当前检查条件。** 命令仍要自己执行，发布仍需单独授权。

## 运行本地示例

准备 Git 和 Python 3.9+。复制下面的命令，在新检出的干净目录中连续检查两份报告。两份输入只差一条验证命令。无需插件、模型或 API 密钥。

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

## 选择宿主

| 你的目标 | 第一步 | 怎样确认 |
| --- | --- | --- |
| 在 Codex 对话中核对约束 | [安装并核对本地插件](codex-plugin/README.md)，审阅 Hook 后开启新会话 | 输入 `guard status`，确认本次消息 Hook 已响应 |
| 在 DeepSeek Harness 中使用 | [安装到指定 profile](dsh-plugin/README.md) 后彻底重启。自动自检可能计费。只想手动自检可设置 `manualChecksOnly: true` 后重启 | 输入 `/guard status` 查看自检方式 |
| 只在需要时手动检查 | [安装通用技能](README.zh-CN.md)，适用于 Claude Code 或 Codex | 按 [SKILL.md](skill/SKILL.md) 发起自检 |

项目英文名为 **Anti-Derailment Engineering**。Codex 插件仍叫 `ctx-guard`，DeepSeek Harness 使用 `/guard` 命令。从旧版升级前，先查当前安装来源，避免重复安装。[改名与升级说明](docs/publishing.md)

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

## 从对话到交付

| 问题 | 依据 | 实现 |
| --- | --- | --- |
| 还记得用户的限制吗 | 按字节预算保留关键约束，提示省略数量或部分回查编号 | [Codex 任务卡](codex-plugin/skill/scripts/context_card.py) · [DSH 会话恢复](dsh-plugin/lib/session-recovery.js) |
| 真读过当前版本的文件吗 | 把文件版本与返回的行范围一起核对，区分部分读取和读全 | [Codex 读取证据](codex-plugin/skill/scripts/recovery.py) · [DSH 读取证据](dsh-plugin/lib/read-evidence.js) |
| 本次交付有依据吗 | 主动运行[最终核对](docs/final-delivery.md)，用私有任务卡、原件和回执分别检查提交、合并、测试、独立验收与部署 | [交付核对](dsh-plugin/lib/final-delivery.mjs) · [打包入口](scripts/build_codex_plugin.py) |

[架构图、失败场景和源码导览 →](docs/how-it-works.md)

## 评测与限制

**当前为本地公测候选。** Codex 0.2.2、DSH 0.4.21 是插件版本。手动交接时，Codex 导出最多 16 条符合条件的请求首行，DSH 本地草稿可能要求你重新确认目标。两者都不能替代原对话或转移权限。自动跨宿主接续仍在公测范围之外。

- **隐私和成本**　DSH 的 `/guard handoff draft` 在本地生成草稿。`/guard handoff` 会把用户原话和候选稿交给当前模型审核，可能经过云端并计费。分享前检查内容。[调用说明](dsh-plugin/README.md) · [可选同机引用协议](docs/51-consented-local-transfer.md)
- **验证**　[双端组件回归与配对实验](evaluation/README.md)区分脚本正确性、真实模型行为和人实际花费的监督时间。[开发评测记录](docs/how-it-works.md#一次开发评测记录)列出 6 组配对和 20 份交接盲评的结果，可[逐次复算得分](docs/how-it-works.md#逐次评分摘要)。当前没有经过验收的节时比例。
- **下一步**　[#69 手动交接盲验](https://github.com/Arid-G1FT/anti-derailment-engineering/issues/69)关注最后一次更正、撤回要求、接手时需要的追问和监督成本。[变更记录](CHANGELOG.md)

## 反馈与贡献

欢迎用一个最小合成对话说明问题，附上宿主、版本、你期望保留的约束和实际结果。请勿公开会话原文、真实项目路径或密钥。

[提交问题](https://github.com/Arid-G1FT/anti-derailment-engineering/issues/new/choose) · [贡献与测试](CONTRIBUTING.md) · [维护 DSH 兼容性](docs/upgrading-dsh.md) · [MIT 许可证](LICENSE)

[![CI](https://github.com/Arid-G1FT/anti-derailment-engineering/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Arid-G1FT/anti-derailment-engineering/actions/workflows/ci.yml)
[![License MIT](https://img.shields.io/badge/license-MIT-385642)](LICENSE)
