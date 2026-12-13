FROM python:3.14-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/code \
    ORCHESTRATE_DATASET_DIR=/app/dataset \
    ORCHESTRATE_OUTPUT_PATH=/app/output.csv \
    ORCHESTRATE_EVALUATION_DIR=/app/evaluation \
    ORCHESTRATE_JSON_LOGS=true \
    ORCHESTRATE_LLM_CACHE_DIR=/tmp/orchestrate-llm-cache

WORKDIR /app

COPY code/requirements-api.txt /app/requirements-api.txt
RUN pip install --no-cache-dir -r /app/requirements-api.txt

COPY code /app/code
COPY dataset /app/dataset

RUN useradd --create-home --uid 10001 app \
    && chown -R app:app /app

USER app

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).read()"]

CMD ["uvicorn", "orchestrate.interfaces.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
