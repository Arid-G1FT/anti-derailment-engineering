# 参与防脱轨工程

最有帮助的反馈是一段别人可以复现的合成对话。例如先要求把二维码放在页脚，再撤回要求，最后问「继续时还要放二维码吗」。写清楚实际交接材料保留了哪几轮。

1. 在 [Issues](https://github.com/Arid-G1FT/anti-derailment-engineering/issues) 搜索相同现象。说明宿主、插件版本、操作系统、触发条件和期望结果。
2. 使用虚构文件名和合成输入。不要上传真实会话、令牌、工作目录、未经脱敏的任务卡或私人回执。如果仓库开启了私密漏洞报告，请从 Security 入口提交安全问题，避免在公开 issue 中粘贴敏感细节。
3. 在单独分支复现。修复逻辑时先加入能暴露错误的用例。说明涉及通用技能、Codex、DSH 还是共享行为。
4. 提交小范围 PR，附复现步骤、运行过的检查及未覆盖环境。文档改动请打开相对链接，核对中文和英文安装步骤。

## 最小本地检查

在仓库根目录使用 Python 3.11 和 Node.js 22。下面的命令使用合成数据。

```sh
python -B -m unittest discover -s skill/tests -p "test_*.py"
python -B tests/compat/read_evidence.py
node --test tests/compat/read-evidence.test.mjs
```

修改原生插件时，按 [CI](.github/workflows/ci.yml) 运行相关插件用例。变更交接规则时同时检查正常继续、任务切换、后来撤回、证据过期与权限缺失。不要通过修改阈值或删除失败样本获得通过。

[效果评测](evaluation/README.md)需要额外的方案和独立数据。模拟通过、实际模型表现、人工监督时间分开汇报。运行付费模型前确认请求范围和预算。

## Contributing in English

Please include a small synthetic reproduction, the host and plugin versions, expected and actual behavior, and the checks you ran. Keep real sessions, credentials and private paths out of public reports. Run the relevant commands above before opening a pull request.

[首页](README.md) · [许可](LICENSE)
