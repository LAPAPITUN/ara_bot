# syntax=docker/dockerfile:1

FROM python:3.12.12-slim-bookworm

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

RUN useradd --system --uid 10001 --no-create-home app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py entrypoint.sh ./
RUN chmod 755 /app/entrypoint.sh \
    && mkdir -p /data \
    && chown app:app /data

USER root
ENTRYPOINT ["/app/entrypoint.sh"]
