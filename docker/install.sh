#!/usr/bin/env bash
# TG Persona Docker 一键安装：创建持久卷、启动容器、打印访问地址。
# 用法：
#   curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/docker/install.sh | bash
#   PANEL_PASSWORD='你的密码' PORT=8090 bash docker/install.sh
set -euo pipefail

IMAGE="${TG_PERSONA_IMAGE:-ghcr.io/makkapakka518/tg-persona:latest}"
NAME="${TG_PERSONA_NAME:-tg-persona}"
VOLUME="${TG_PERSONA_VOLUME:-tg-persona-data}"
PORT="${PORT:-8090}"

say() { printf '%s\n' "$*"; }
die() { printf '错误：%s\n' "$*" >&2; exit 1; }

if ! command -v docker >/dev/null 2>&1; then
  say "未检测到 Docker。"
  if [ "$(id -u)" -ne 0 ]; then
    die "请先安装 Docker，或用 root 运行以自动安装：curl -fsSL https://get.docker.com | sh"
  fi
  say "正在用官方脚本安装 Docker（仅首次）..."
  curl -fsSL https://get.docker.com | sh
fi
command -v docker >/dev/null 2>&1 || die "Docker 安装失败"
docker info >/dev/null 2>&1 || die "Docker 服务未运行：systemctl enable --now docker"

ARCH="$(uname -m)"
if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then
  say "提示：当前是 arm64。Google 没有 Linux arm64 版 Chrome，MiniApp 签到会显示「不支持」；其他功能正常。"
fi

if docker inspect "$NAME" >/dev/null 2>&1; then
  say "容器 $NAME 已存在，直接启动。"
  docker start "$NAME" >/dev/null
  IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
  [ -n "$IP" ] || IP="服务器IP"
  EXIST_PORT="$(docker port "$NAME" 8090/tcp 2>/dev/null | head -1 | sed 's/.*://')"
  [ -n "$EXIST_PORT" ] || EXIST_PORT="$PORT"
  say "访问：http://${IP}:${EXIST_PORT}"
  say "密码用之前设置的那个；忘记可在宿主机执行：docker logs $NAME | grep 面板密码，或按 README 重置。"
  exit 0
fi

if ! docker volume inspect "$VOLUME" >/dev/null 2>&1; then
  docker volume create "$VOLUME" >/dev/null
  FRESH=1
else
  FRESH=0
fi

if [ -n "${PANEL_PASSWORD:-}" ] && [ "${#PANEL_PASSWORD}" -lt 6 ]; then
  die "PANEL_PASSWORD 至少 6 位"
fi

if [ -z "${PANEL_PASSWORD:-}" ] && [ "$FRESH" = "1" ]; then
  if command -v openssl >/dev/null 2>&1; then
    PANEL_PASSWORD="$(openssl rand -hex 6)"
  else
    PANEL_PASSWORD="$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 12)"
  fi
  GENERATED=1
else
  GENERATED=0
fi

ARGS=(docker run -d --name "$NAME" --restart unless-stopped
  -p "${PORT}:8090"
  -v "${VOLUME}:/app/data"
  -e "TZ=${TZ:-Asia/Shanghai}"
  --shm-size=1g)
[ -n "${PANEL_PASSWORD:-}" ] && ARGS+=(-e "PANEL_PASSWORD=${PANEL_PASSWORD}")
[ -n "${TRUSTED_PROXIES:-}" ] && ARGS+=(-e "TRUSTED_PROXIES=${TRUSTED_PROXIES}")
ARGS+=("$IMAGE")
"${ARGS[@]}" >/dev/null

say "容器已启动，等待面板就绪..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PORT}/" >/dev/null 2>&1; then break; fi
  sleep 2
done

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -n "$IP" ] || IP="服务器IP"
say ""
say "=============================================="
say " TG Persona Docker 已安装"
say " 访问地址：http://${IP}:${PORT}"
if [ "$GENERATED" = "1" ]; then
  say " 面板密码：${PANEL_PASSWORD}   （只显示这一次，请立刻保存）"
  say " 登录后可在「设置 → 面板安全」修改。"
elif [ "$FRESH" = "0" ]; then
  say " 检测到已有数据卷，请使用原来的面板密码。"
  say " 如果忘了：docker logs ${NAME} | grep 面板密码"
fi
say ""
say " 常用命令："
say "   docker logs -f ${NAME}"
say "   docker restart ${NAME}"
say "   升级：面板内「检查更新」或按 README 重建容器（先备份 /app/data）"
say "=============================================="
