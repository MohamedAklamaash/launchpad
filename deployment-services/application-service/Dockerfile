ARG BASE_REGISTRY=public.ecr.aws/docker/library
FROM ${BASE_REGISTRY}/python:3.11-slim AS base
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc \
    && rm -rf /var/lib/apt/lists/*

COPY deployment-services/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS final
RUN groupadd --system --gid 1001 app && \
    useradd --system --uid 1001 --gid app --create-home --home-dir /home/app app
RUN mkdir -p /logs/application-service && chown app:app /logs/application-service
COPY deployment-services/shared ./shared
COPY deployment-services/application-service/api ./api
COPY deployment-services/application-service/core ./core
COPY deployment-services/application-service/aws ./aws
COPY deployment-services/application-service/manage.py ./manage.py

ENV PYTHONPATH=/app
USER app
EXPOSE 8002
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn -c shared/gunicorn_conf.py --bind 0.0.0.0:8002 core.wsgi:application"]
