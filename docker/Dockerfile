# feueron mobile: FastAPI + headless Chromium (Playwright), see docker-compose.yml
# Built from the repository root: docker build -f docker/Dockerfile .
# (docker/Dockerfile.dockerignore says what stays out of the build context)
# The Playwright image ships Chromium and its system libraries. Pinned by digest
# (Dependabot proposes updates); its version must match playwright in
# requirements-docker.in, or the installed package won't find its browser.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble@sha256:3bf4f79ee1a783259b966e0b6f5ec2275c50090afdcb08b12bb4cc03d53396d0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Every dependency pinned with its hashes (docker/requirements-docker.txt, made by
# pip-compile, see DEVELOPMENT.md): a build installs exactly what was reviewed.
COPY docker/requirements-docker.txt ./docker/
RUN pip install --break-system-packages --require-hashes --no-deps -r docker/requirements-docker.txt
# The app itself runs from /app (python -m finds the package in the working directory).
COPY feueron_mobile ./feueron_mobile

# run unprivileged (the user the Playwright image provides). Chromium writes its
# profile and crash data below HOME, which is the /tmp tmpfs in docker-compose.yml.
USER pwuser
ENV HOME=/tmp \
    FM_HOST=0.0.0.0 \
    FM_PORT=8000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]

# one process only: sessions and their browser contexts live in memory
CMD ["python", "-m", "feueron_mobile"]
