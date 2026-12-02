# 开发与发布

[返回 README](../README.md)

## 目录结构

```
tg-persona/
├── main.py            # FastAPI 后端 + Telethon 监听逻辑(全部核心)
├── updater.py         # 在线更新器(拉取仓库最新文件、备份、装依赖、重启)
├── persona_store.py   # 执行历史、恢复检查点、记忆版本和 AI 指标
├── persona_features.py # 执行与学习中心接口、历史回放和定时摘要
├── VERSION            # 当前版本号(更新检查以此为准)
├── install.sh         # systemd 询问式一键部署脚本(端口 + 面板密码; Docker 用 docker/install.sh)
├── web/index.html     # 可视化面板前端(单文件,无外部依赖)
├── requirements.txt
├── tg-persona.service # systemd 服务(手动部署用,install.sh 会按询问结果自动生成)
├── data/              # 运行时自动创建:config.db / tg.session / 备份目录
└── README.md
```

## 打包发布

GitHub → Actions →「发布公开版」→ Run workflow，选择 `main`：

- **版本号留空**：优先使用根目录 `VERSION`。若这个版本已经有发布标签，则在当前文件/已发布版本的最高值上递增 patch。
- **手动填写**：接受 `1.2.3` 或 `v1.2.3`，不允许已有标签或版本倒退。
- 流程先跑隔离回归，再把最终版本写为 `VERSION` 的 `1.2.3`；若文件发生变化，自动提交回 `main`。
- 从**同一个提交**生成 `v1.2.3` 标签、tar.gz、zip 与 SHA256SUMS，再原子推送 main 和标签，最后创建 Release/上传安装包。
- 发布过程中 main 被别人推进，流程会拒绝过时快照，不强推，也不会留下半成功的远端标签。
- 工作流需要仓库内容写权限；若 main 有分支保护，还需允许工作流的版本同步提交，否则会明确失败。

**在线更新仍拉 main，发布并不会把更新来源改成 Release。** 当前版本以根目录 `VERSION` 为准；首次留空发布将使用该文件的值。

## 版号规则（改代码前先看这条）

版本号唯一来源是根目录 `VERSION`；README 和 AGENTS.md 不写具体版本号。发布时只改 `VERSION`，并在 `CHANGELOG.md` 顶部加一条 `## x.y.z · YYYY-MM-DD`，按「新增 / 优化 / 修复」分组。

升哪一位由改动性质决定：

| 改动性质 | 升哪一位 |
| --- | --- |
| 修复、优化、调参、小功能，或给已有功能加选项 / 模板 | **末位** patch |
| 能写进 README「功能详情」的整块新能力，例如 Docker 部署、桌面工作台 | **中位** minor，末位归零 |
| 数据结构不兼容、需要迁移、整体重构 | **首位** major，中末位归零 |

约定：

- 一次改动只升一位，不要连跳；同时有「小功能 + 优化」按末位算。
- 纯文档、换图标、调间距不升版本号，也不加新条目。
- 只有不兼容或整体重构才动首位；中位尽量少动，避免版本号膨胀。
- 每条只写用户能感知的行为与影响，一行一条；实现细节放提交记录。
- 发布顺序固定：改代码 → 跑测试 → 改 `VERSION` → 在 `CHANGELOG.md` 顶部加条目 → 部署 → 提交推送。
- README 不复制更新历史；只保留版本徽章、快捷导航、`CHANGELOG.md` 和 docs 链接。
