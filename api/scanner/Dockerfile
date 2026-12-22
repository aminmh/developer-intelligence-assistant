# Scanner container for the live part of an assessment (live-target-evidence spec clauses 23-25, 31a-31k).
# Optional: built and started only with `docker compose --profile scanner`. Its network has no exit but the
# egress proxy (Dockerfile.egress), and it holds no credentials.
#
# Base images are pinned by digest. Look the digest up once and pass it as a build argument, for example
#   docker buildx imagetools inspect ghcr.io/zaproxy/zaproxy:2.16.1 --format '{{json .Manifest.Digest}}'
# then set LIVE_SCANNER_ZAP_DIGEST=sha256:... in api/.env. The build fails while the digest is empty.
ARG ZAP_DIGEST
FROM ghcr.io/zaproxy/zaproxy:2.16.1@${ZAP_DIGEST}

ARG SCHEMATHESIS_VERSION=4.0.3
ARG LIGHTHOUSE_VERSION=12.6.1
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium nodejs npm python3-pip \
 && pip3 install --no-cache-dir --break-system-packages "schemathesis==${SCHEMATHESIS_VERSION}" \
 && npm install --global --omit=dev "lighthouse@${LIGHTHOUSE_VERSION}" \
 && apt-get purge -y npm && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* /root/.npm
COPY record_versions.py /opt/scanner/record_versions.py
RUN python3 /opt/scanner/record_versions.py
COPY service.py audit.mjs /opt/scanner/
RUN mkdir -p /work && chown zap:zap /work
USER zap
ENV LIVE_SCANNER_WORK=/work CHROME_PATH=/usr/bin/chromium
EXPOSE 8090
# The base image checks for a running ZAP proxy, which this container never has; check the job service instead.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl --silent --output /dev/null --fail http://localhost:8090/versions || exit 1
CMD ["python3", "/opt/scanner/service.py"]
