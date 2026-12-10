ARG BASE_REGISTRY=public.ecr.aws/docker/library
FROM ${BASE_REGISTRY}/python:3.11-slim AS base
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    wget unzip libpq-dev gcc \
    && rm -rf /var/lib/apt/lists/*

# Install Terraform
RUN wget -q https://releases.hashicorp.com/terraform/1.7.0/terraform_1.7.0_linux_amd64.zip && \
    echo "2bac080244845ebd434baf5e8557bd06d53b3c8bc01b7e496b390a56cb40ac5c  terraform_1.7.0_linux_amd64.zip" | sha256sum -c - && \
    unzip terraform_1.7.0_linux_amd64.zip && \
    mv terraform /usr/local/bin/ && \
    rm terraform_1.7.0_linux_amd64.zip

COPY deployment-services/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS final
RUN groupadd --system --gid 1001 app && \
    useradd --system --uid 1001 --gid app --create-home --home-dir /home/app app
RUN mkdir -p /logs/infrastructure-service && chown app:app /logs/infrastructure-service
RUN mkdir -p /home/app/.cache/launchpad/tf-plugin-cache && chown -R app:app /home/app/.cache
ENV HOME=/home/app
COPY deployment-services/shared ./shared
COPY deployment-services/infrastructure-service/api ./api
COPY deployment-services/infrastructure-service/core ./core
COPY deployment-services/infrastructure-service/infra ./infra
COPY deployment-services/infrastructure-service/manage.py \
     deployment-services/infrastructure-service/__init__.py \
     ./

ENV PYTHONPATH=/app
USER app
EXPOSE 8003
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn -c shared/gunicorn_conf.py --bind 0.0.0.0:8003 core.wsgi:application"]
