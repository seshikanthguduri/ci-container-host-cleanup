# Image for the cleanup CronJob: Python plus a kubectl binary.
# Pin versions in real use; these are illustrative.
FROM python:3.12-slim

ARG KUBECTL_VERSION=v1.31.0
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && curl -fsSLo /usr/local/bin/kubectl \
      "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
 && chmod +x /usr/local/bin/kubectl \
 && apt-get purge -y curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY cleanup/ ./cleanup/

USER 65534
ENTRYPOINT ["python", "-m", "cleanup.run_cleanup"]
