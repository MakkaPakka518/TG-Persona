<p align="center"><img src="assets/logo.svg" width="96" height="96" alt="TG Persona 图标"></p>

# TG Persona · Telegram 人形分身

登录个人 Telegram 账号的自动化分身：AI 水群、关键词自动回复，BOT / 网页 / Cloudflare / 小程序 / 诗词签到，抢注、抢红包、观看保号、群保号和出口 IP，全部在 Web 面板里配置。

<p align="center">
  <a href="https://tgp.loc.cc/"><img src="assets/website-button-v2.png" width="240" alt="访问 TG Persona 官方网站"></a><br>
  <sub>一个页面让你了解 TG Persona</sub>
</p>

![version](https://img.shields.io/badge/version-v2.9.48-blue) ![python](https://img.shields.io/badge/python-3.11-blue) ![docker](https://img.shields.io/badge/docker-supported-blue) ![license](https://img.shields.io/badge/license-AGPL--3.0-blue)

[一键部署](#deploy) · [使用流程](#usage) · [常见问题](#faq) · [许可证](#license) · [更新日志](CHANGELOG.md)

<a id="preview"></a>
## 界面预览

### 总览 · 功能演示

第一屏用一个小终端轮播签到、水群、观看保号和群互动四个场景。

<p align="center"><img src="assets/preview/overview-demo.gif" width="440" alt="手机端总览功能演示：签到 / 水群 / 观看 / 互动"></p>

### 主题组件

设置 →「主题组件」提供像素、专注、手绘三套顶栏皮肤，日夜开关、账号和退出面板成套更换，选择跨设备同步。

![设置 → 主题组件](assets/preview/components.png)

<a id="features"></a>
## 功能详情

完整字段、边界和排错说明见 [功能详情文档](docs/FEATURES.md)。

- **账号与面板**：内置公共 API 或自定义 API；扫码 / 手机号登录，多账号会话独立保存，重启免登录；面板密码 scrypt 哈希、随机会话令牌、PNG 验证码和登录锁定。
- **群与关键词**：搜索并监听群组；关键词支持多词、正则、回复文本 / 表情 / 两者同时，回复内容可随机；每条规则可限定生效群，多条规则可同时命中。
- **签到**：BOT、网页、Cloudflare、MiniApp、诗词群签到；支持随机时间窗、多时间段和统一窗口；表情找按钮、连点、结果判定、失败重试、积分提取、失败补跑和模板分享。
- **抢注与红包**：抢注监控、定时抢注、群按钮开注、群链接 / 群兑换码 / 群白名单抢注、CC 网页抢注；群里出现红包自动领取。
- **自定义工作流与 AI 操作**：手动 / 定时 / 群消息触发，步骤覆盖发送、等待、按钮、回复判断、正则、验证码和 MiniApp；按钮支持脚本 / AI / AI 兜底；任务卡提供只读试运行、AI 排障、全局体检和批量改配置。
- **AI 水群与学习**：多任务、人格、API 轮询、上下文和记忆预算；支持从众水群、水群测试、主人 / 群友学习、记忆查看与引用追踪、号主纠正和群总结、主人发言后暂停、每日 Token 限额。
- **观看保号**：Emby / Jellyfin 多账号（旧任务默认 Emby，可按任务切换协议）；最新入库 / 继续观看 / 指定剧集；弱网、拉进度和结尾动作可随机；指定剧完结提醒、全局观看时间窗、手动搜索观看和独立出口。
- **群保号**：按分钟 / 小时 / 天在指定群发送内容，支持多条随机、占位符和发送后自动删除，也可立即执行一次。
- **通知与出口**：签到、抢注、自定义任务结果可推送到 Bark / Telegram Bot；成功、失败、每日汇总和静默时段分别控制；出口 IP 覆盖 TG、CF 和通知，观看保号与 AI API 可独立设置。
- **数据与外观**：加密整机迁移、时区设置、亮暗主题、日志保留与搜索、会话守护、在线更新、服务器管理和运行面板。

<a id="deploy"></a>
## 一键部署

> **Docker 和 systemd 只能选一种。** 两套外壳共用 8090 端口，同时安装会各跑一份任务，容易重复发消息。需要切换时，先用「设置 → 加密整机迁移」导出 `.tgp`，再在新部署里导入。

### 怎么选

| 机器情况 | 建议 |
| --- | --- |
| 普通 VPS / 独立服务器，有 systemd，没装 Docker | **systemd**，资源占用最少，排错看 `journalctl` 最直接 |
| NAS、Unraid、群晖、容器平台，或已经在用 Docker | **Docker**，数据、依赖和代理内核收在命名卷里 |
| 不想动宿主机的 Python、systemd 和系统目录 | **Docker**，卸载只需删容器和卷 |
| arm64 服务器 | 两种都能跑，MiniApp 签到也支持，按提示补 Chrome 依赖即可 |

两版功能一致，区别只是谁守护进程、数据放哪、怎么升级。拿不准就选 **systemd**。

### Docker 一键安装

需要 Docker 已安装并正常运行；没有 Docker 时脚本会在 root 下尝试自动安装。

```bash
curl -fsSL \
  https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/docker/install.sh \
  | sudo bash
```

也可以先传密码和端口：

```bash
curl -fsSL \
  https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/docker/install.sh \
  | sudo PANEL_PASSWORD='至少六位' PORT=8090 bash
```

脚本会拉取最新 `main` 并在本地构建，创建 `tg-persona-data` 持久卷；首次构建需要几分钟，首次启动的面板密码只打印一次。服务器管理需要宿主机安装一次宿主 Agent：在面板「设置 → 服务器管理」输入面板密码安装，或执行 `curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/agent/install.sh | sudo bash`。

### systemd 一键安装

适合 Debian / Ubuntu 普通 VPS，不需要 Docker。

```bash
git clone https://github.com/MakkaPakka518/TG-Persona.git /opt/tg-persona
cd /opt/tg-persona
sudo ./install.sh
```

脚本会询问监听端口（默认 8090）和面板密码（回车自动生成），随后创建 venv、安装依赖、注册 systemd 服务并启动，最后打印访问地址和密码。

<details>
<summary>手动 systemd 部署</summary>

```bash
sudo apt update && sudo apt install -y python3 python3-venv
cd /opt/tg-persona
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
sudo cp tg-persona.service /etc/systemd/system/
# ExecStart 必须使用 venv/bin/python，并保留 --no-proxy-headers
sudo systemctl daemon-reload
sudo systemctl enable --now tg-persona
sudo systemctl status tg-persona
```

未预置密码时，随机密码只在首次启动日志显示一次；`data/panel_password.txt` 启动后会被删除，密码只以哈希存于数据库。

</details>

<a id="usage"></a>
## 使用流程

1. 打开面板，输入面板密码和图形验证码。
2. 进入「设置 → Telegram 账号」；重要账号建议勾选「使用自定义 API」并填写自己的 API_ID / API_HASH，否则使用内置公共 API。
3. 扫码登录，或填写带国家码的手机号和验证码；开启两步验证时再填 Cloud 密码。
4. 进入「群组」，搜索并加入要监听的群。
5. 进入「规则」添加关键词规则，或进入「自动化」添加签到、抢注、抢红包和自定义任务。
6. 完成。命中关键词会自动回复 / 点表情，自动化任务按计划执行并在「日志」留痕。

<a id="update"></a>
## 在线更新

1. 在「设置 → 系统更新」检查最新版本。更新始终取 `main`，一次更新会把 VERSION 和代码锁定在同一个提交。
2. 有新版本时点「立即更新」；版本号相同也可以确认后强制拉取最新代码。
3. 进度依次为下载、解包校验、备份、依赖、替换、重启和健康检查；只有健康检查通过才显示成功，失败会自动恢复代码和 VERSION。
4. 更新不覆盖会话、数据库、密码和 `.git`；依赖安装可能改变 venv，代码可回滚，依赖环境不保证自动回滚。
5. 更新产生的代码备份满 6 份后自动只保留最新 1 份；更新弹窗、Bark / TG 更新推送可分别在通知设置里关闭。

<details>
<summary>旧版本更新报错</summary>

**提示「独立更新监督器未就绪」（2.4.0–2.4.6）**：先手动替换一次 `updater.py`：

```bash
cd /opt/tg-persona
sudo cp updater.py updater.py.bak
sudo curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/updater.py -o updater.py
sudo systemctl restart tg-persona
```

**健康检查超时**：1.46.2 起默认等待 180 秒，低配机器可设 `TG_PERSONA_HEALTH_TIMEOUT=300`。已经卡在 1.46.1 及更早版本时，先 SSH 手动升级一次：

```bash
cd /opt/tg-persona
sudo git pull --ff-only
sudo ./venv/bin/pip install -r requirements.txt
sudo systemctl restart tg-persona
```

Docker 版可保留数据卷重建容器：

```bash
curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/docker/install.sh | sudo env TG_PERSONA_RECREATE=1 bash
```

</details>

<a id="security"></a>
## 安全

- 默认账号会话在 `data/tg.session`，其他账号在 `data/accounts/<id>/tg.session`，目录权限 700、文件 600。
- 面板密码只以 scrypt 哈希存于 `data/config.db`；随机 token 服务端 30 天过期；连续输错触发 PNG 验证码和锁定。
- 面板默认监听 IPv6 双栈 `::`（同时接收 IPv4 与 IPv6；系统不支持 IPv6 时自动回退 `0.0.0.0`）。不建议直接暴露 8090；至少用防火墙限定 IP，或通过 Nginx 反代加 HTTPS。
- 旧版 systemd 若还是 `ExecStart=... uvicorn main:app --host 0.0.0.0`，升级后面板更新不会改 unit；把 ExecStart 改成 `/opt/tg-persona/venv/bin/python main.py` 并设置 `Environment=PORT=8090`，重启后即启用双栈。Docker 版重建容器后也会使用双栈入口。
- 频繁回复可能触发 Telegram FloodWait，请合理设置冷却；程序会自动等待限流结束。

直接暴露公网时，至少做一件事：

```bash
# 方案 A：只监听本机，用 SSH 隧道访问（最简单）
systemctl edit tg-persona
# 在打开的文件里写入：
# [Service]
# Environment="TG_HOST=127.0.0.1"
systemctl restart tg-persona
# 本地：ssh -L 8090:127.0.0.1:8090 root@你的服务器 → http://127.0.0.1:8090

# 方案 B：nginx 反代 + Let's Encrypt HTTPS
# 方案 C：至少用 ufw 只放行你自己的 IP
```

<details>
<summary>忘记面板密码</summary>

```bash
systemctl stop tg-persona
sqlite3 /opt/tg-persona/data/config.db "delete from settings where key='panel_pw_hash'"
PANEL_PASSWORD=新密码 TG_HOST=127.0.0.1 PORT=8090 /opt/tg-persona/venv/bin/python main.py
systemctl start tg-persona
```

第一条命令会删除密码哈希，第二条启动一次写回新哈希。

</details>

<details>
<summary>反向代理（nginx）</summary>

应用不自动信任代理头（`--no-proxy-headers`），只信任 `TRUSTED_PROXIES` 中明确配置的 IP/CIDR；IPv4、IPv6 和 IPv4-mapped IPv6（如双栈下的 `::ffff:127.0.0.1`）都会按同一规则匹配。

```ini
# systemctl edit tg-persona
[Service]
Environment="TRUSTED_PROXIES=127.0.0.1,::1"
Environment="TG_HOST=127.0.0.1"
ExecStart=
ExecStart=/opt/tg-persona/venv/bin/python main.py
```

```nginx
location / {
    proxy_pass http://127.0.0.1:8090;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

不要设置全网可信 CIDR，也不要允许客户端绕过代理直接访问后端。HTTPS 下会自动设置 Secure Cookie；HTTP 仅用于兼容旧部署，不适合直接暴露公网。

</details>

<a id="faq"></a>
## 常见问题

- **收不到验证码**：确认手机号带国家码，Telegram 要求号码前不要加 `+`。
- **登录后群列表为空**：确认登录的是已经加入群组的账号。
- **改了端口**：设置环境变量 `PORT`（或在安装时指定 `PORT`），然后 `systemctl daemon-reload && systemctl restart tg-persona`。
- **怎么看实时日志**：`sudo journalctl -u tg-persona -f`。
- **部署方式能换吗**：可以，先用「设置 → 加密整机迁移」导出 `.tgp`，再在新部署里导入；不要在原机器同时保留两套。

<a id="license"></a>
### 许可证

本项目采用 **GNU Affero General Public License v3.0（AGPL-3.0）** 发布，Copyright (C) 2026 MakkaPakka518。

- 许可证全文：[LICENSE](LICENSE)
- 源码仓库：[MakkaPakka518/TG-Persona](https://github.com/MakkaPakka518/TG-Persona)

AGPL-3.0 允许商业使用、修改和分发，但部署者修改本项目并作为网络服务对外提供时，必须向这些网络用户提供修改后的完整对应源码。未修改的官方版本可直接部署，保留本仓库源码链接即可；闭源修改版不在授权范围内，第三方依赖仍遵循各自许可证。

本项目只提供代码本身，不提供代挂、代签、商业代运营，也不承诺绕过任何平台风控。请勿用于公益服、他人维护的服务器、共享账号或任何未获授权的环境；使用前请阅读并遵守群组、服务器和平台的服务条款。因违反上述规定导致的封号、数据丢失、服务中止或纠纷，由使用者自行承担。

---

开发与运维文档：[目录结构、打包发布与版号规则](docs/DEVELOPMENT.md) · [任务状态与备份清理](docs/OPERATIONS.md) · [AI 项目知识库](docs/AI_PROJECT_KNOWLEDGE.md)
