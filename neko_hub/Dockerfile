FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    NEKO_HUB_DATA_DIR=/data

RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py cloud_sync.py db.py mcp_client.py sentry.py weather.py xiaoai_guard.py ./
COPY static ./static

VOLUME ["/data"]

CMD ["python", "app.py"]
