#!/usr/bin/env bash
set -euo pipefail

# Docker 版：/app/data 必须是持久卷。若用户漏了 -v，容器重建/更新会把
# 账号 session、config.db 全部丢在临时层里；这里直接拒绝启动并给出修复方法，
# 避免出现“更新后所有 TG 账号都未登录”的静默数据丢失。
mounted=0
while read -r _device mount_point _rest; do
  if [ "$mount_point" = "/app/data" ]; then
    mounted=1
    break
  fi
done < /proc/mounts
if [ "$mounted" != "1" ]; then
  echo "错误：/app/data 没有挂载持久卷，账号会话会在容器重建后丢失。" >&2
  echo "请用 docker run -v tg-persona-data:/app/data ... 或 docker compose（默认已挂载）。" >&2
  echo "仅临时测试可设置 TG_ALLOW_EPHEMERAL_DATA=1 跳过此检查。" >&2
  if [ "${TG_ALLOW_EPHEMERAL_DATA:-0}" != "1" ]; then
    exit 1
  fi
fi

# 首次启动把镜像里的基础 venv 复制进去；之后用户在面板安装的 Python
# 依赖都会留在这个卷里。
mkdir -p /app/data /app/data/tools
if [ ! -x /app/data/venv/bin/python ]; then
  rm -rf /app/data/venv
  cp -a /opt/venv /app/data/venv
fi
ln -sfn /app/data/venv /app/venv

# 复制出来的 console script 仍指向 /opt/venv，直接跑 venv/bin/pip 会装进镜像层，
# 重建容器就丢。统一改成持久 venv 的解释器，面板和手工 pip 都落在数据卷。
for f in /app/data/venv/bin/*; do
  [ -f "$f" ] || continue
  head -1 "$f" 2>/dev/null | grep -q '^#!/opt/venv/bin/python' || continue
  sed -i '1s|^#!/opt/venv/bin/python|#!/app/venv/bin/python|' "$f"
done

# friends.md 原来在仓库根目录，Docker 版放进持久卷，避免重建后丢失。
if [ ! -e /app/data/friends.md ]; then
  if [ -f /app/friends.md ]; then
    cp -a /app/friends.md /app/data/friends.md
  else
    : > /app/data/friends.md
  fi
fi

exec "$@"
