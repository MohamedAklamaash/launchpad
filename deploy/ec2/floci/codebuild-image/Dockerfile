# Emulator-lane build image for the in-account CodeBuild project (CODEBUILD_BUILD_IMAGE).
# Floci runs CodeBuild builds in containers and honours privilegedMode, but gives the build
# no Docker socket and no AWS endpoint. This image adds what CodeBuild's standard image has
# (dockerd, the AWS CLI, bash) and points both at Floci. Never used against real AWS.
FROM docker:27-dind
RUN apk add --no-cache aws-cli bash socat
ENV AWS_ENDPOINT_URL=http://floci:4566
# Floci's path-style ECR URIs are localhost:4566/<account>/<region>/<repo>. Inside the build
# container localhost is the container itself, so the dockerd wrapper forwards :4566 to Floci;
# a localhost registry is plain HTTP by Docker's default insecure-registry rule.
RUN mv /usr/local/bin/dockerd /usr/local/bin/dockerd.real
COPY dockerd-floci /usr/local/bin/dockerd
RUN chmod 755 /usr/local/bin/dockerd
