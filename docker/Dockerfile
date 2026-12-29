# syntax=docker/dockerfile:1
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    TG_DEPLOY_MODE=docker \
    TG_FRIENDS_PATH=/app/data/friends.md \
    TG_CHROME_DIR=/app/data/tools/chrome \
    TG_RELAY_DIR=/app/data/relay \
    TG_SUPERVISOR_PROGRAM=tg-persona

# supervisor 负责容器内的进程守护和面板更新后的重启。
# tesseract 是主程序已有的 OCR 兜底；预装 Noto CJK，确保容器内 Chrome 截图与网页签到日志可正确显示中文。Chrome/Xvfb/Python 可选包仍由用户在面板安装。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl supervisor tzdata dpkg \
        tesseract-ocr tesseract-ocr-chi-sim fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-base.txt /opt/requirements-base.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /opt/requirements-base.txt

COPY . /app
COPY docker/supervisord.conf /etc/supervisor/supervisord.conf
RUN chmod +x /app/docker/entrypoint.sh \
    && mkdir -p /app/data

# 不声明 VOLUME：Dockerfile 的 VOLUME 会让漏写 -v 的 docker run 自动创建一个
# 匿名卷，看起来能启动，但下次重建就换新卷，账号 session 全丢。入口脚本会
# 强制校验 /app/data 是显式挂载的持久卷。
EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8090/ >/dev/null || exit 1

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/supervisord.conf", "-n"]
