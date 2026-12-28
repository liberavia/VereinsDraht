# ==============================================================================
# VereinsDraht Companion Backend - Container Image
# Non-root Python 3.14 runtime with hash-verified locked dependencies.
# ==============================================================================

FROM docker.io/library/python:3.14.6-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Create dedicated unprivileged user (UID/GID 10001) for rootless runtime safety
RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

# Install hash-pinned production dependencies before copying application code
COPY requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /app/requirements.lock

# Copy application source with non-root ownership
COPY --chown=appuser:appuser app/ /app/app/

EXPOSE 8000

USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
