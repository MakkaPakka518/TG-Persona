#!/usr/bin/env bash
set -euo pipefail

# Docker 版：/app/data 是持久卷；首次启动把镜像里的基础 venv 复制进去，
# 之后用户在面板安装的 Python 依赖都会留在这个卷里。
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
