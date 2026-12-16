ARG BASE_REGISTRY=public.ecr.aws/docker/library
FROM ${BASE_REGISTRY}/python:3.12-slim
WORKDIR /app
COPY k8s-agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY k8s-agent/agent.py .
RUN groupadd --system --gid 1001 agent && useradd --system --uid 1001 --gid agent --no-create-home agent
USER 1001
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/app/agent.py"]
