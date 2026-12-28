ARG PLAYWRIGHT_VERSION=1.66.1
FROM mcr.microsoft.com/playwright/python:v${PLAYWRIGHT_VERSION}-noble
ARG PLAYWRIGHT_VERSION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HOME=/home/appuser

WORKDIR /app

# Create a non-root system user (avoids colliding with Ubuntu's default UID 1000 user)
RUN groupadd --system appuser \
    && useradd --system --gid appuser --create-home --home-dir /home/appuser --shell /bin/bash appuser

COPY pyproject.toml LICENSE ./
COPY backend ./backend
COPY frontend ./frontend
COPY main.py ./

RUN python3 -m pip install --upgrade pip \
    && python3 -m pip install . "playwright==${PLAYWRIGHT_VERSION}" \
    && mkdir -p /app/data/checkpoints /app/output /home/appuser/.crawl4ai \
    && chown -R appuser:appuser /app /home/appuser \
    && chmod -R a+rX /ms-playwright

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python3 -c "import os, urllib.request; port = os.getenv('PORT') or '8000'; urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=5)" || exit 1

CMD ["python3", "main.py", "--mode", "server", "--host", "0.0.0.0"]
