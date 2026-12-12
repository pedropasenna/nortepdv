FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PDV_ENV=production \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static
COPY scripts ./scripts

RUN useradd --create-home --shell /bin/bash nortepdv \
    && mkdir -p /app/data/xml /app/data/danfe /app/data/backups /app/data/certs \
    && chown -R nortepdv:nortepdv /app \
    && chmod +x /app/scripts/docker_entrypoint.py

VOLUME ["/app/data"]

EXPOSE 8000

ENTRYPOINT ["python", "/app/scripts/docker_entrypoint.py"]
