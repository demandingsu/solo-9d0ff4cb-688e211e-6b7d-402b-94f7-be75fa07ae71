FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CARD_DB_PATH=/data/cards.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000

# 容器内直接用 Flask 内置服务器（实训规模）；生产可换 gunicorn
CMD ["python", "-m", "flask", "--app", "app.app", "run", "--host", "0.0.0.0", "--port", "8000"]
