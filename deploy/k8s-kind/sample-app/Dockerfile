FROM python:3.12-alpine
ARG APP_VERSION=v1
ENV APP_VERSION=${APP_VERSION}
COPY server.py /server.py
USER 10001
EXPOSE 8080
CMD ["python", "/server.py"]
