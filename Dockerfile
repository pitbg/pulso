FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && adduser --disabled-password --gecos "" pulso

COPY --chown=pulso:pulso . .
RUN mkdir -p /app/staticfiles && chown pulso:pulso /app/staticfiles

USER pulso
EXPOSE 8000
CMD ["gunicorn", "pulso.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--timeout", "75"]
