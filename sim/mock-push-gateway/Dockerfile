FROM docker.io/library/python:3.14.6-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

COPY --chown=appuser:appuser app.py /app/app.py

EXPOSE 5000
USER appuser

CMD ["python", "/app/app.py"]
