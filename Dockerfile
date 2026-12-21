FROM python:3.11-slim
WORKDIR /opt/shop

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SHOP_DB=/data/shop/shop.db \
    API_LOG=/data/shop/requests.jsonl \
    OLLAMA_URL=http://host.docker.internal:11434

COPY requirements-api.txt .
RUN python -m pip install --no-cache-dir -r requirements-api.txt
RUN mkdir -p /data/shop && chown -R 10001:10001 /data

COPY app/ app/
COPY pipeline/ pipeline/
COPY shop/shop.sql shop/
COPY eval/cases.jsonl eval/
COPY artifacts/ artifacts/
COPY requirements.txt .
USER 10001:10001
RUN python -m pipeline.check_release

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
