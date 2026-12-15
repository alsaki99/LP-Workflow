# Cadence image. Two build stages so no compilers or caches reach the final image,
# plus a `test` target used by scripts/ci_docker.sh.
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY requirements.txt .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

FROM python:3.12-slim AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CADENCE_ENV=production \
    CADENCE_CONFIG_DIR=/app/config \
    CADENCE_DATA_DIR=/app/data \
    CADENCE_OUTBOX_DIR=/app/outbox \
    CADENCE_DATABASE_URL=sqlite:////app/data/cadence.db
RUN useradd --create-home --uid 10001 cadence \
    && mkdir -p /app/data /app/outbox \
    && chown -R cadence:cadence /app
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --chown=cadence:cadence pyproject.toml README.md alembic.ini ./
COPY --chown=cadence:cadence cadence ./cadence
COPY --chown=cadence:cadence migrations ./migrations
COPY --chown=cadence:cadence config ./config
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
# No SSO provider exists yet, so CADENCE_ENV=production refuses to start. See docs/RUNBOOK.md.
ENTRYPOINT ["python", "-m", "cadence.cli"]
CMD ["--help"]

FROM runtime AS test
USER 0
COPY requirements-dev.txt requirements.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY --chown=cadence:cadence .gitignore .env.example ./
COPY --chown=cadence:cadence tests ./tests
COPY --chown=cadence:cadence seed ./seed
COPY --chown=cadence:cadence pilot/config ./pilot/config
COPY --chown=cadence:cadence Makefile ./Makefile
USER 10001
ENV CADENCE_ENV=dev CADENCE_AUTH_MODE=none
ENTRYPOINT ["python", "-m", "pytest"]
CMD ["-q"]
