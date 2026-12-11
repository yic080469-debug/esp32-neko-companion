FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY auth_rbac.py .
COPY ai_agent.py .
COPY static ./static

ENV NEKO_CLOUD_HOST=127.0.0.1
ENV NEKO_CLOUD_PORT=8096
ENV NEKO_CLOUD_DATA_DIR=/data

CMD ["python", "app.py"]
