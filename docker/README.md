# TG Persona · Docker 部署

> 服务器管理需要在宿主机安装一次宿主 Agent（容器不提权）：`curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/agent/install.sh | sudo bash`。默认数据卷为 `tg-persona-data`；自定义卷名时加 `TG_PANEL_DATA_DIR=/var/lib/docker/volumes/<卷名>/_data`。systemd 安装会自动完成，Docker 用户需要手动执行一次。

Docker 版和 systemd 版共用同一套代码，区别只在进程守护、数据目录和更新入口。镜像支持 `linux/amd64` 与 `linux/arm64`。

> **只选一种部署方式。** 已经用 systemd 装过的机器不要再装 Docker 版；两套同时跑会抢端口或重复执行签到、水群。怎么选见主 README 的[「30 秒选型」](../README.md#deploy)。

## 一键安装

```bash
curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/docker/install.sh | sudo bash
```

自定义密码和端口：

```bash
curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/docker/install.sh \
  | sudo PANEL_PASSWORD='至少六位' PORT=8090 bash
```

> root 用户去掉 `sudo`。已经用 systemd 部署过的，不要执行本节。

脚本会下载最新 `main` 源码并在目标机本地 `docker build`，创建 `tg-persona-data` 持久卷后启动容器。首次构建需要几分钟，不依赖 GHCR 镜像，也不消耗 GitHub Actions。首次启动生成的面板密码只打印一次。

## docker compose

```bash
cd docker
PANEL_PASSWORD='至少六位' docker compose up -d
```

默认在本地构建 `tg-persona:local`，不依赖预打包镜像：

```bash
cd docker
PANEL_PASSWORD='至少六位' docker compose up -d --build
```

如果已经有自建镜像，可以设置 `TG_PERSONA_IMAGE` 覆盖；Compose 仍会优先使用本地 build，需要拉取远程镜像时用 `docker compose up -d --no-build`。

## 数据与升级

- 所有账号会话、`config.db`、备份、代理内核、面板安装的 Python 依赖都在 `tg-persona-data:/app/data`，重建容器不丢。
- 容器启动时会检查 `/app/data` 是否挂载；漏了 `-v` 会直接拒绝启动并提示修复。不要用 `--rm` 运行正式实例。
- 2.1.5 起镜像不再声明匿名 `VOLUME`，所以漏写 `-v` 的 `docker run` 不会再“看起来正常启动、下次重建换新卷”。如果旧版曾用匿名卷，先 `docker inspect 旧容器` 找到 `/app/data` 对应的卷名，再用 `-v 旧卷名:/app/data` 启动新容器迁移。
- 用安装脚本重建容器时，先备份数据卷，再运行 `TG_PERSONA_RECREATE=1` 的同一条 `install.sh` 命令；脚本会保留原端口和数据卷，重新拉取 main 并构建镜像。
- 面板「设置 → 检查更新」在 Docker 里会通过 supervisord 重启应用，不会退出容器。低配机器默认最多等 180 秒（`TG_PERSONA_HEALTH_TIMEOUT` 可调 30–900 秒）。停机阶段最多等 90 秒让所有 Telethon 会话断开，避免新旧进程同时占用同一份 session。
- 90 秒停机写在镜像的 `/etc/supervisor/supervisord.conf` 里。已有容器只做面板内更新时，supervisord 仍使用启动时加载的旧配置；升级到 2.4.0 后重建一次容器（数据卷不变）即可让新停机时间生效。面板更新不再只依赖 `supervisorctl restart`，会直接给旧应用 SIGTERM 并等它完成会话断开，避免旧配置下被提前 SIGKILL。
- 2.1.6 起「设置 → 系统更新」有 Docker 环境自检：可以一键把 supervisord 配置写入 `/etc`（后台执行，离开面板也会继续）；当前 supervisord 的内存参数不能热改，重建一次容器后才会使用新的 90 秒停机。如果检测到匿名卷，会给出宿主机迁移命令。容器内不会读取 Docker socket，匿名卷仍需在宿主机执行迁移。
- 更新前会自动把每个账号的 `tg.session` 快照到 `data/session-backups/`，启动时只恢复缺失的会话文件，不覆盖现有登录。若 `/app/data` 是匿名卷，重建容器会连同快照一起换掉，所以必须使用命名卷。
- 设置 →「账号与 AI」→「问问AI」可查“为什么更新后掉登录”，并导出诊断包；诊断包不包含 session 本体、数据库、API Key、面板密码或手机号。
- 如果一定要 `docker compose pull` 重建容器，先备份数据卷；重建后需要重新点面板里的依赖安装（Chrome 解压在 `/app/data/tools/chrome`，会保留；apt 安装的 Xvfb/字体/Chrome 系统库会回到镜像初始状态）。
- 不要把 SQLite 数据卷放到 SMB/NFS，使用 Docker named volume。

## 可选依赖

镜像只带面板运行必需的基础依赖。以下由用户在面板自行安装，装完留在数据卷里：

- 设置 → CF 验证环境：Playwright、Chrome、Xvfb、中文字体。
- 设置 → 依赖/账号页：ddddocr 等可选 Python 包。

`arm64` 和 `amd64` 都支持 MiniApp 签到：面板会按架构安装官方 Chrome（arm64 用 `google-chrome-stable_current_arm64.deb`），Playwright 的 `libatomic1` 也会一起补。

## 端口与反向代理

容器内固定监听 `8090`，默认 IPv6 双栈（同时接受 IPv4 / IPv6，内核不支持 IPv6 时自动回退 IPv4），宿主机端口由 `PORT` 控制。反向代理时把 `TRUSTED_PROXIES` 设为代理地址（支持 IPv6 和 CIDR），并确保代理覆盖 `X-Forwarded-For` / `X-Forwarded-Proto`。
