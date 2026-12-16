# ECR Public mirror of the official image: no Docker Hub pull rate limit during builds.
FROM public.ecr.aws/docker/library/python:3.12-alpine
WORKDIR /app
COPY app.py .
RUN adduser -D -u 10001 app
USER app
ENV PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "app.py"]
