FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CM_HOST=0.0.0.0 \
    CM_PORT=8000 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY app.py ./
COPY core ./core
COPY static ./static
COPY samples ./samples

RUN useradd -m -u 1000 cm \
    && mkdir -p /app/data /app/logs /app/output /app/crawlers \
    && chown -R cm:cm /app

USER cm

VOLUME ["/app/data", "/app/logs", "/app/output", "/app/crawlers"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/system', timeout=3)" || exit 1

CMD ["python", "app.py"]
