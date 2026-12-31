# 贡献说明

普通 PR 不要修改版本号、根 `CHANGELOG.md` 或已有碎片。改动 `src/sra_adapter/`、`frontend/src/` 的业务代码时，按 [changelog.d/README.md](changelog.d/README.md) 新增一个碎片；确实不影响用户的改动可申请 `skip-changelog`。发版 PR 由维护者加 `release` 标签并收录目标分支已有碎片；不要改动发布流水线。

使用 AI 协助时，按 [PR 模板](.github/pull_request_template.md#ai-使用情况) 填写实际模型、版本和推理强度；没用 AI 可删该节。
