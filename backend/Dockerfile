# Built by Railway (Root Directory = /backend). No local Docker needed.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# FFmpeg renders the autopilot's Reels videos; Inter/DejaVu fonts render the post/Story designs
# (both cover Uzbek Latin and Cyrillic); libcairo2 turns the SVG art Claude draws into PNG.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core libcairo2 \
    && (apt-get install -y --no-install-recommends fonts-inter || true) \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY app ./app
RUN pip install .

COPY alembic.ini ./
COPY alembic ./alembic

# Optional: Claude Code CLI, so the agent can use a Claude subscription (LLM_PROVIDER=claude_code).
# Railway exposes service variables to the build: set INSTALL_CLAUDE_CODE=1 to include it.
ARG INSTALL_CLAUDE_CODE=0
RUN if [ "$INSTALL_CLAUDE_CODE" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
      && rm -rf /var/lib/apt/lists/*; fi

RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser
RUN if [ "$INSTALL_CLAUDE_CODE" = "1" ]; then curl -fsSL https://claude.ai/install.sh | bash; fi
ENV PATH="/home/appuser/.local/bin:${PATH}"

EXPOSE 8000
# Railway injects PORT. Worker/scheduler services override this start command in the dashboard.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 20"]
