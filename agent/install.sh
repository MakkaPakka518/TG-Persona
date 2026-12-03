#!/usr/bin/env bash
# TG Persona 宿主 Agent 安装脚本
# systemd 部署由根目录 install.sh 自动调用；Docker 部署请在宿主机单独执行：
#   curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/agent/install.sh | bash
set -euo pipefail

C_GREEN='\033[0;32m'; C_YELLOW='\033[1;33m'; C_RED='\033[0;31m'; C_NC='\033[0m'
ok()  { echo -e "${C_GREEN}[OK]${C_NC} $1"; }
warn(){ echo -e "${C_YELLOW}[!]${C_NC} $1"; }
err() { echo -e "${C_RED}[X]${C_NC} $1"; exit 1; }
step(){ printf '##TGP_STEP|%s|%s|%s\n' "$1" "$2" "$3"; }

step precheck 3 "检查 root、systemd 和 Python"
[ "$(id -u)" -eq 0 ] || err "请用 root 运行"
command -v systemctl >/dev/null 2>&1 || err "未检测到 systemd"
command -v python3 >/dev/null 2>&1 || err "未检测到 python3"
step prepare 10 "创建 Agent 目录"

AGENT_DIR="${TG_AGENT_DIR:-/opt/tg-persona-agent}"
DATA_DIR="${TG_AGENT_DATA_DIR:-/var/lib/tg-persona-agent}"
PANEL_DATA="${TG_PANEL_DATA_DIR:-/opt/tg-persona/data}"
SERVICE_FILE="/etc/systemd/system/tg-persona-agent.service"
REPO_RAW="${TG_PERSONA_RAW:-https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main}"

mkdir -p "$AGENT_DIR" "$DATA_DIR/trash"
chmod 700 "$DATA_DIR" "$DATA_DIR/trash"

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/../host_agent.py" ]; then
  cp "$SRC_DIR/../host_agent.py" "$AGENT_DIR/host_agent.py"
  cp "$SRC_DIR/../requirements-agent.txt" "$AGENT_DIR/requirements-agent.txt"
else
  warn "未找到本地源码，从 GitHub 下载 Agent"
  curl -fsSL "$REPO_RAW/host_agent.py" -o "$AGENT_DIR/host_agent.py"
  curl -fsSL "$REPO_RAW/requirements-agent.txt" -o "$AGENT_DIR/requirements-agent.txt"
fi
step source 25 "Agent 程序已就位"

if [ ! -x "$AGENT_DIR/venv/bin/python" ]; then
  warn "创建 Agent Python 环境"
  python3 -m venv "$AGENT_DIR/venv"
fi
step deps 42 "安装 Agent Python 依赖"
echo "首次安装依赖通常需要 20–60 秒；页面可以关闭，安装会在后台继续。"
"$AGENT_DIR/venv/bin/pip" install -q --upgrade pip
"$AGENT_DIR/venv/bin/pip" install -q -r "$AGENT_DIR/requirements-agent.txt"
step deps 70 "Agent 依赖安装完成"
ok "Agent 依赖安装完成"

step service 78 "写入 systemd 服务"

PROTECTED="/opt/tg-persona-agent:/run/tg-persona-agent:/var/lib/tg-persona-agent"
PROTECTED="$PROTECTED:${PANEL_DATA}/tg:${PANEL_DATA}/config.db:${PANEL_DATA}/panel_password.txt:${PANEL_DATA}/backups"
PROTECTED="$PROTECTED:/var/lib/docker/volumes/tg-persona-data/_data/tg"
PROTECTED="$PROTECTED:/var/lib/docker/volumes/tg-persona-data/_data/config.db"
PROTECTED="$PROTECTED:/var/lib/docker/volumes/tg-persona-data/_data/panel_password.txt"
PROTECTED="$PROTECTED:/var/lib/docker/volumes/tg-persona-data/_data/backups"

cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=TG Persona Host Agent
After=network.target

[Service]
Type=simple
WorkingDirectory=$AGENT_DIR
Environment=TG_AGENT_SOCKET=/run/tg-persona-agent/agent.sock
Environment=TG_AGENT_TOKEN_FILE=/run/tg-persona-agent/token
Environment=TG_AGENT_ROOT=/
Environment=TG_AGENT_TRASH=$DATA_DIR/trash
Environment="TG_AGENT_PROTECTED=$PROTECTED"
Environment=TG_AGENT_READONLY=/proc:/sys:/dev
RuntimeDirectory=tg-persona-agent
RuntimeDirectoryMode=0750
UMask=0007
ExecStart=$AGENT_DIR/venv/bin/python -m uvicorn host_agent:app --uds /run/tg-persona-agent/agent.sock
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable -q tg-persona-agent
step start 90 "启动宿主 Agent"
systemctl restart tg-persona-agent
sleep 1
if systemctl is-active -q tg-persona-agent; then
  step done 100 "宿主 Agent 已启动"
  ok "宿主 Agent 已启动：/run/tg-persona-agent/agent.sock"
else
  err "宿主 Agent 启动失败，请查看：journalctl -u tg-persona-agent -n 50"
fi
