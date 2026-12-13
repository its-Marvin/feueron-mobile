# Playwright image ships Chromium and its system dependencies.
# Keep the tag in sync with the installed playwright Python package.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FM_HOST=0.0.0.0 FM_PORT=8000

WORKDIR /app
COPY pyproject.toml README.md ./
COPY feueron_mobile ./feueron_mobile
RUN pip install --no-cache-dir . && rm -rf /root/.cache

# Run as the unprivileged user that the Playwright image provides.
USER pwuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)" || exit 1
CMD ["python", "-m", "feueron_mobile"]
