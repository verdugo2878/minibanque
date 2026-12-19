# MiniBanque : image du frontend web (niveau 1).
# Construction : docker build -t <compte-dockerhub>/minibanque-web:1.0 .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dépendances d'abord : cette couche reste en cache tant que requirements.txt ne change pas.
COPY app/requirements.txt .
RUN pip install -r requirements.txt

# Code de l'application.
COPY app/ .

# Exécution sans root (exigence de sécurité NF6 du cahier des charges).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin minibanque
USER 10001

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

EXPOSE 8000

# Docker vérifie que le processus répond ; Kubernetes utilisera /health et /ready.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"

CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "2", "--access-logfile", "-", "app:app"]
