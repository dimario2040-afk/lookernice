# SongBot — контейнер для Fly.io / любого Docker-хостинга.
# Контекст сборки — папка songbot/ :   docker build -t songbot songbot/
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SONGBOT_DB_PATH=/data/songbot.db \
    PORT=8080

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt && mkdir -p /data

# Контекст = songbot/, поэтому пакет кладём в /app/songbot.
COPY . /app/songbot

EXPOSE 8080
CMD ["python", "-m", "songbot"]
