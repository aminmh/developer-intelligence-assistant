# syntax=docker/dockerfile:1.7

# phpactor for LSP indexing (lsp/indexer.py), built with Composer in its own stage so the
# worker image itself carries no Composer. The PHP packages match the worker stage below.
FROM python:3.12-slim-trixie AS php-lsp
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates php-cli php-intl php-mbstring php-xml composer unzip
COPY Python-Service/php/lsp/composer.json Python-Service/php/lsp/composer.lock /opt/php-lsp/
COPY Python-Service/php/lsp/packages/ /opt/php-lsp/packages/
RUN --mount=type=cache,target=/root/.cache/composer cd /opt/php-lsp \
    && composer install --no-dev --no-interaction --no-progress --no-scripts --optimize-autoloader \
    && php vendor/bin/phpactor --version

# Psalm for PHP taint analysis (code_quality/taint_analysis.py), pinned by its lock file
# (decision: bundled-security-rules-are-redistributable). Same Composer-only stage pattern.
FROM php-lsp AS php-psalm
COPY Python-Service/php/psalm/composer.json Python-Service/php/psalm/composer.lock /opt/psalm/
RUN --mount=type=cache,target=/root/.cache/composer cd /opt/psalm \
    && composer install --no-dev --no-interaction --no-progress --no-scripts --optimize-autoloader \
    && php vendor/bin/psalm --version

FROM python:3.12-slim-trixie

ARG TARGETARCH
ARG SONAR_SCANNER_VERSION=8.1.0.6389
ARG NODE_VERSION=24.22.1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    HOME=/tmp \
    TMPDIR=/tmp \
    SETTINGS_DB_PATH=/tmp/analyzer-settings.db \
    TELEMETRY_SNAPSHOT_ROOT=/tmp/analyzer-snapshots \
    LOG_DIR=/tmp/analyzer-logs

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg openjdk-21-jre-headless unzip xz-utils

# Keep Sonar's JavaScript analyzer on an immutable executable path. The worker's
# /tmp mount is intentionally noexec, so scanner-provisioned Node cannot run there.
RUN set -eux; \
    case "${TARGETARCH}" in \
      amd64) node_arch=x64; node_sha=6c172a9ab6718f7b801fb5a7bd486af2ee5e32758086a04b84fcce2aa77095e6 ;; \
      arm64) node_arch=arm64; node_sha=dbabf7a1cbf947e6059ffad2c27b80041db97dea1e553b62afdee7f13fca336e ;; \
      *) echo "Unsupported worker architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl --fail --location --retry 3 --output /tmp/node.tar.xz \
      "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${node_arch}.tar.xz"; \
    echo "${node_sha}  /tmp/node.tar.xz" | sha256sum --check; \
    mkdir -p /opt/node; \
    tar -xJf /tmp/node.tar.xz --strip-components=1 -C /opt/node; \
    ln -s /opt/node/bin/node /usr/local/bin/node; \
    node --version; \
    rm /tmp/node.tar.xz

WORKDIR /app
COPY Python-Service/requirements-analyzer-worker.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Verify the official SonarSource detached signature before installing the CLI.
RUN set -eux; \
    mkdir -p /opt/sonar-scanner; \
    cd /tmp; \
    gpg --batch --keyserver hkps://keyserver.ubuntu.com --recv-keys 679F1EE92B19609DE816FDE81DB198F93525EC1A; \
    curl --fail --location --retry 3 --output sonar-scanner.zip \
      "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/sonar-scanner-cli-${SONAR_SCANNER_VERSION}.zip"; \
    curl --fail --location --retry 3 --output sonar-scanner.zip.asc \
      "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/sonar-scanner-cli-${SONAR_SCANNER_VERSION}.zip.asc"; \
    gpg --batch --verify sonar-scanner.zip.asc sonar-scanner.zip; \
    unzip -q sonar-scanner.zip -d /opt/sonar-scanner; \
    ln -s /opt/sonar-scanner/sonar-scanner-${SONAR_SCANNER_VERSION}/bin/sonar-scanner /usr/local/bin/sonar-scanner; \
    rm -rf /tmp/sonar-scanner.zip /tmp/sonar-scanner.zip.asc /root/.gnupg

# SCIP indexers for precise references (no project builds or dependency installs).
# scip-typescript and scip-python come from npm at exact versions with install
# scripts disabled; the scip CLI (protobuf -> JSON) is checksum-verified.
ARG SCIP_VERSION=0.10.0
ARG SCIP_TYPESCRIPT_VERSION=0.5.2
ARG SCIP_PYTHON_VERSION=0.6.8
ENV PATH=/opt/node/bin:${PATH}
RUN --mount=type=cache,target=/root/.npm set -eux; \
    case "${TARGETARCH}" in \
      amd64) scip_sha=eeb28ebbff443c01609fb1691809958f3f0c7a8651af689a5bc8560061cd8ab0 ;; \
      arm64) scip_sha=6ab677dc2c4bf2955975d0530766152e45daaa988f9404068d8adecacd0bb24c ;; \
      *) echo "Unsupported worker architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl --fail --location --retry 3 --output /tmp/scip.tar.gz \
      "https://github.com/scip-code/scip/releases/download/v${SCIP_VERSION}/scip-linux-${TARGETARCH}.tar.gz"; \
    echo "${scip_sha}  /tmp/scip.tar.gz" | sha256sum --check; \
    mkdir -p /tmp/scip; \
    tar -xzf /tmp/scip.tar.gz -C /tmp/scip; \
    install -m 0755 "$(find /tmp/scip -type f -name scip -print -quit)" /usr/local/bin/scip; \
    rm -rf /tmp/scip /tmp/scip.tar.gz; \
    npm install --global --ignore-scripts --no-audit --no-fund \
      "@sourcegraph/scip-typescript@${SCIP_TYPESCRIPT_VERSION}" "@sourcegraph/scip-python@${SCIP_PYTHON_VERSION}"; \
    scip --version; \
    scip-typescript --version; \
    scip-python --version

# The ts-facts producer (spec @.archcore/code-quality/language-fact-producers.spec.md, rules 14-16):
# the API image installs the same package from the same lock file, so both produce identical output.
COPY Python-Service/node/ts-facts/package.json Python-Service/node/ts-facts/package-lock.json /opt/ts-facts/
RUN --mount=type=cache,target=/root/.npm cd /opt/ts-facts \
    && npm ci --ignore-scripts --omit=dev --no-audit --no-fund
COPY Python-Service/node/ts-facts/src/ /opt/ts-facts/src/
ENV TS_FACTS_ROOT=/opt/ts-facts \
    NODE_VERSION=${NODE_VERSION}

# PHP CLI for Rector and the Psalm taint analysis. Distribution
# packages only; no Composer, so no project dependency is ever installed.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends php-cli php-mbstring php-xml \
    && php --version

# Betterleaks for secrets in Git history (code_quality/history_secrets.py): Git reads the history
# from a bundle the API sends; the scanner runs with no network and validation off.
ARG BETTERLEAKS_VERSION=1.9.0
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends git; \
    case "${TARGETARCH}" in \
      amd64) arch=x64; sum=f8b185a39ffcece2a1ca82bf3a4e7435cd81963ffd16b7a9128daf75f35f6de7 ;; \
      arm64) arch=arm64; sum=1d39116e0a58dc94574715e2aa12a2dbd5062f193eee3fec011fef6ba06bd13b ;; \
      *) echo "Unsupported worker architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl --fail --location --retry 3 --output /tmp/betterleaks.tgz \
      "https://github.com/betterleaks/betterleaks/releases/download/v${BETTERLEAKS_VERSION}/betterleaks_${BETTERLEAKS_VERSION}_linux_${arch}.tar.gz"; \
    echo "${sum}  /tmp/betterleaks.tgz" | sha256sum --check; \
    mkdir /tmp/betterleaks; \
    tar -xzf /tmp/betterleaks.tgz -C /tmp/betterleaks; \
    install -m 0755 /tmp/betterleaks/betterleaks /usr/local/bin/betterleaks; \
    install -D -m 0644 /tmp/betterleaks/LICENSE /usr/share/licenses/betterleaks/LICENSE; \
    rm -rf /tmp/betterleaks /tmp/betterleaks.tgz; \
    git --version; \
    betterleaks version

# phrost finds PHP references for the symbol graph (app/config/lsps.yml `index.first`), pinned by version and
# checksum; phpactor runs when it fails.
ARG PHROST_VERSION=0.1.6
RUN set -eu; \
    case "${TARGETARCH}" in \
      arm64) target=aarch64-unknown-linux-gnu; sum=084507a155c0299e3ed790691101db06a0c4f4769bea600689526697b213e53d ;; \
      amd64) target=x86_64-unknown-linux-gnu; sum=c1e6074dc807525cdfd6ee4c6f169162a9f0eab1520f526ba381ad922bb3910a ;; \
      *) echo "unsupported architecture for phrost" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o /tmp/phrost.tgz \
      "https://github.com/koroblabs/phrost/releases/download/v${PHROST_VERSION}/phrost-${target}.tar.gz"; \
    echo "${sum}  /tmp/phrost.tgz" | sha256sum -c -; \
    mkdir /tmp/phrost; \
    tar -xzf /tmp/phrost.tgz -C /tmp/phrost --strip-components=1 --no-same-owner; \
    install -m 0755 /tmp/phrost/phrost /usr/local/bin/phrost; \
    mkdir -p /usr/share/licenses/phrost; \
    cp -r /tmp/phrost/LICENSE-MIT /tmp/phrost/LICENSE-APACHE /tmp/phrost/NOTICE /tmp/phrost/THIRD-PARTY-LICENSES.md \
      /tmp/phrost/licenses /usr/share/licenses/phrost/; \
    rm -rf /tmp/phrost /tmp/phrost.tgz; \
    phrost --version

COPY --from=php-lsp /opt/php-lsp /opt/php-lsp
COPY --from=php-psalm /opt/psalm /opt/psalm
COPY Python-Service/php/psalm/missing-symbols.php /opt/psalm/missing-symbols.php
ENV PSALM_ROOT=/opt/psalm

# App code last, so code changes rebuild only these layers, not the downloads above.
COPY Python-Service/app/analyzer_worker/__init__.py /app/analyzer_worker/__init__.py
COPY Python-Service/app/analyzer_worker/settings.py /app/analyzer_worker/settings.py
COPY Python-Service/app/code_quality/__init__.py /app/code_quality/__init__.py
COPY Python-Service/app/code_quality/external_analyzers.py /app/code_quality/external_analyzers.py
COPY Python-Service/app/code_quality/scip_index.py /app/code_quality/scip_index.py
COPY Python-Service/app/code_quality/taint_analysis.py /app/code_quality/taint_analysis.py
COPY Python-Service/app/code_quality/history_secrets.py /app/code_quality/history_secrets.py
COPY Python-Service/app/infra/__init__.py /app/infra/__init__.py
COPY Python-Service/app/infra/bug_reporting.py /app/infra/bug_reporting.py
COPY Python-Service/app/infra/settings.py /app/infra/settings.py
COPY Python-Service/app/infra/source_archive.py /app/infra/source_archive.py
COPY Python-Service/app/infra/git_history.py /app/infra/git_history.py
COPY Python-Service/app/infra/secret_scanner.py /app/infra/secret_scanner.py
COPY Python-Service/app/infra/php_cli.py /app/infra/php_cli.py
COPY Python-Service/app/infra/ts_facts.py /app/infra/ts_facts.py
COPY Python-Service/app/producers/ /app/producers/
COPY Python-Service/app/infra/settings_store.py /app/infra/settings_store.py
COPY Python-Service/app/infra/log_paths.py /app/infra/log_paths.py
COPY Python-Service/app/infra/exception_logger.py /app/infra/exception_logger.py
COPY Python-Service/app/lsp/ /app/lsp/
COPY Python-Service/app/config/lsps.yml /app/config/lsps.yml
COPY analyzer-worker/worker.py /opt/analyzer-worker/worker.py
COPY analyzer-worker/relay.py /opt/analyzer-worker/relay.py

RUN useradd --system --uid 10001 --create-home --home-dir /tmp/analyzer analyzer \
    && mkdir -p /tmp/analyzer-work \
    && chown -R 10001:10001 /tmp/analyzer-work

USER 10001:10001
EXPOSE 9443
CMD ["python", "/opt/analyzer-worker/worker.py"]
