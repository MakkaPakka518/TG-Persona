# 项目约定

## AI 知识库（强制）

- `docs/AI_PROJECT_KNOWLEDGE.md` 是项目内置给 AI 的唯一事实来源，AI 生成任务草稿、排障和解释行为时必须读取它。
- 任何会改变任务字段、默认值、任务类型、步骤 schema、执行/调度/重试逻辑、错误文案、AI 提示词或排障结论的代码/行为变更，必须在同一个提交里同步更新该知识库。
- 只改实现不更新知识库视为未完成：交付前检查知识库是否仍与代码一致；不确定是否影响 AI 行为时，按影响处理。
- 纯样式、图标、间距等不影响 AI 行为的改动可以不更新，但不得借此绕过前两条。

## 版本号

- 版本号唯一来源是根目录 `VERSION`；README 和本文件不写具体版本号。
- 每次修改代码（功能、修复、会影响用户行为的文档变更）都必须同步更新 `VERSION`。
- 完整版号规则、末位例子和发布顺序见 `docs/DEVELOPMENT.md`；本文件不复述。
- **硬约束：未经用户明确同意，只能升末位，不得升中位或首位。确需升级时先停下来征求同意；同意后在 `CHANGELOG.md` 当前条目加 `<!-- minor-approved -->`，否则 `test_suite/test_version_policy.py` 会失败。**
- 在 `CHANGELOG.md` 顶部加一条 `## x.y.z · YYYY-MM-DD`，按「新增 / 优化 / 修复」分组，每条一行；不再更新 README 的更新历史。

## 交付流程

1. 运行相关测试：`PYTHONPATH=.:test_suite .venv/bin/python -m unittest discover -s test_suite -p 'test_*.py' -q` 和 `node test_suite/test_frontend.js`。
2. 核对并同步 `docs/AI_PROJECT_KNOWLEDGE.md`：本轮是否改变了任务字段、步骤、默认值、调度/重试、错误文案或 AI 行为。
3. 更新 `VERSION` 与 `CHANGELOG.md`；README 只在版本徽章或结构变化时更新。
4. 提交并推送 `main`，核对本地与 `origin/main` 的 SHA 一致。
5. 明确区分“代码已推送”和“线上服务已升级”。
