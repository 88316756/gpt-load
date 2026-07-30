# 龙虾农场挂机 bot —— 无第三方依赖，仅需 Python 标准库
FROM python:3.12-slim

# 时区设为上海，方便日志时间对齐（可按需修改）
ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY farm_bot.py /app/farm_bot.py

# 用非 root 用户运行
RUN useradd -m -u 10001 botuser && chown -R botuser:botuser /app
USER botuser

# Cookie 通过环境变量 FZ_COOKIE 注入（见 .env.example）
# 额外运行参数通过 BOT_ARGS 传入，例如: -e BOT_ARGS="--reserve 20000000 -v"
ENV BOT_ARGS=""

ENTRYPOINT ["/bin/sh", "-c", "exec python /app/farm_bot.py $BOT_ARGS"]
