# 项目约定

## 版本号

- 版本号唯一来源是根目录 `VERSION`；README 和本文件不写具体版本号。
- 每次修改代码（功能、修复、会影响用户行为的文档变更）都必须同步更新 `VERSION`。
- 版本规则：优化/增强升末位 patch，新功能升中位 minor，完整迭代或不兼容变更升首位 major；只修上一版问题、改图标/间距/纯文档不升版本。
- 在 `CHANGELOG.md` 顶部加一条 `## x.y.z · YYYY-MM-DD`，按「新增 / 优化 / 修复」分组，每条一行；不再更新 README 的更新历史。

## 交付流程

1. 运行相关测试：`PYTHONPATH=.:test_suite .venv/bin/python -m unittest discover -s test_suite -p 'test_*.py' -q` 和 `node test_suite/test_frontend.js`。
2. 更新 `VERSION` 与 `CHANGELOG.md`；README 只在版本徽章或结构变化时更新。
3. 提交并推送 `main`，核对本地与 `origin/main` 的 SHA 一致。
4. 明确区分“代码已推送”和“线上服务已升级”。
