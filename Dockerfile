FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ROOT=/app

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
RUN pip install --no-cache-dir . && mkdir -p data reports

# Secrets (API keys, Slack webhook) come from Secret Manager as env vars at runtime,
# never baked into the image.
ENTRYPOINT ["review-reporter"]
CMD ["run-weekly"]
