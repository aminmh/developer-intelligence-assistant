# syntax=docker/dockerfile:1.7

FROM grafana/k6:0.54.0 AS k6

# The PHP packages below are intentionally sourced from the Debian Bookworm
# Sury repository. Pin the Python base so a moving ``slim`` tag cannot switch
# the OS release underneath those packages.
FROM python:3.12-slim-bookworm

COPY --from=k6 /usr/bin/k6 /usr/local/bin/k6

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_CACHE_DIR=/root/.cache/pip \
    COMPOSER_CACHE_DIR=/root/.cache/composer

# PHP 8.4 CLI (via the Sury PPA on Debian bookworm) + composer for the in-image
# pure-PHP CLI tools (AST chunking + project structure export).
# Without intl, composer hides the reason of a failed download behind `Class "Normalizer" not found`.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && apt-get update \
    && apt-get install -y --no-install-recommends \
         ca-certificates curl gnupg lsb-release tree openssh-client ripgrep \
    && curl -sSLo /usr/share/keyrings/sury.gpg https://packages.sury.org/php/apt.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/sury.gpg] https://packages.sury.org/php/ bookworm main" > /etc/apt/sources.list.d/sury.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
         php8.4-cli php8.4-mbstring php8.4-zip php8.4-curl php8.4-xml php8.4-intl \
         composer git unzip

WORKDIR /app

# PyTorch (for the optional reranker) comes from its CPU-only index: the default
# Linux build adds over 4 GB of NVIDIA libraries that no container here can use.
# It is installed first, so requirements.txt finds it in place; the last command
# fails the build if another package replaces it with the GPU build.
ARG TORCH_VERSION=2.16.0
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --upgrade pip && \
    pip install --index-url https://download.pytorch.org/whl/cpu "torch==${TORCH_VERSION}+cpu"

COPY requirements.txt ./

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt && \
    python -c "import torch; assert torch.version.cuda is None, 'GPU build of PyTorch installed'"

# Bundle the syntax grammars into the image so project parsing and the
# code_outline tool never need a first-use grammar download when offline.
RUN python -c "from tree_sitter_language_pack import download; download(['javascript', 'typescript', 'tsx', 'php', 'python', 'go', 'java', 'kotlin', 'csharp', 'ruby', 'rust', 'scala', 'swift', 'c', 'cpp', 'vue'])"

# Code navigation tools for the agent (agent_tools/navigation.py): ast-grep in
# its own venv like Semgrep, and a pinned, checksum-verified scc release.
RUN --mount=type=cache,target=/root/.cache/pip python -m venv /opt/ast-grep \
    && /opt/ast-grep/bin/pip install ast-grep-cli==0.51.1 \
    && ln -s /opt/ast-grep/bin/ast-grep /usr/local/bin/ast-grep
ARG TARGETARCH
RUN set -eu; \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      arm64) asset=scc_Linux_arm64.tar.gz; sum=6e0d2a1f8d3540ba7df185477dec40bb7340f1b214bfd303147de5cad2bd7b8b ;; \
      amd64) asset=scc_Linux_x86_64.tar.gz; sum=c7328436d3027f4357d3d7853f7dc3ac2bbcb4ca08f1adad91a27c593884079b ;; \
      *) echo "unsupported architecture for scc" >&2; exit 1 ;; \
    esac; \
    curl -fsSLo /tmp/scc.tgz "https://github.com/boyter/scc/releases/download/v4.1.0/${asset}"; \
    echo "${sum}  /tmp/scc.tgz" | sha256sum -c -; \
    tar -xzf /tmp/scc.tgz -C /usr/local/bin scc; \
    rm /tmp/scc.tgz; \
    scc --version

# Keep the static analyzer isolated from the API's Python dependencies. Semgrep
# has its own dependency constraints and must not alter the API's JWT stack.
RUN --mount=type=cache,target=/root/.cache/pip python -m venv /opt/semgrep \
    && /opt/semgrep/bin/pip install semgrep==1.181.0 \
    && ln -s /opt/semgrep/bin/semgrep /usr/local/bin/semgrep

# PHP language-server toolchain (Phpactor + PHPStan) — validates LLM-generated PHP.
# php/lsp/packages/ holds the one package that only gitlab.com has, which refuses some regions.
COPY php/lsp/ /opt/php-lsp/
RUN --mount=type=cache,target=/root/.cache/composer cd /opt/php-lsp && composer install --no-dev --no-interaction --no-progress --optimize-autoloader \
    && mkdir -p /root/.config/phpactor \
    && cat > /root/.config/phpactor/phpactor.json <<'EOF'
{
  "language_server_phpstan.enabled": true,
  "language_server_phpstan.bin": "/opt/php-lsp/vendor/bin/phpstan",
  "language_server_phpstan.config": "/opt/php-lsp/phpstan.neon",
  "language_server.enable_trust_check": false,
  "language_server.diagnostic_sleep_time": 100,
  "language_server.diagnostic_outsource": false,
  "language_server.diagnostics_on_open": true,
  "indexer.enabled_watchers": ["php"]
}
EOF

# Psalm for PHP taint analysis when no analyzer worker is configured (code_quality/taint_analysis.py),
# pinned by its lock file (decision: bundled-security-rules-are-redistributable).
COPY php/psalm/composer.json php/psalm/composer.lock php/psalm/missing-symbols.php /opt/psalm/
RUN --mount=type=cache,target=/root/.cache/composer cd /opt/psalm \
    && composer install --no-dev --no-interaction --no-progress --no-scripts --optimize-autoloader \
    && php vendor/bin/psalm --version
ENV PSALM_ROOT=/opt/psalm

# Betterleaks for secrets in Git history when no analyzer worker runs it (code_quality/history_secrets.py),
# pinned by version and checksum (decision: bundled-security-rules-are-redistributable).
ARG BETTERLEAKS_VERSION=1.9.0
RUN set -eu; \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      arm64) arch=arm64; sum=1d39116e0a58dc94574715e2aa12a2dbd5062f193eee3fec011fef6ba06bd13b ;; \
      amd64) arch=x64; sum=f8b185a39ffcece2a1ca82bf3a4e7435cd81963ffd16b7a9128daf75f35f6de7 ;; \
      *) echo "unsupported architecture for betterleaks" >&2; exit 1 ;; \
    esac; \
    curl -fsSLo /tmp/betterleaks.tgz \
      "https://github.com/betterleaks/betterleaks/releases/download/v${BETTERLEAKS_VERSION}/betterleaks_${BETTERLEAKS_VERSION}_linux_${arch}.tar.gz"; \
    echo "${sum}  /tmp/betterleaks.tgz" | sha256sum -c -; \
    mkdir /tmp/betterleaks; \
    tar -xzf /tmp/betterleaks.tgz -C /tmp/betterleaks; \
    install -m 0755 /tmp/betterleaks/betterleaks /usr/local/bin/betterleaks; \
    install -D -m 0644 /tmp/betterleaks/LICENSE /usr/share/licenses/betterleaks/LICENSE; \
    rm -rf /tmp/betterleaks /tmp/betterleaks.tgz; \
    betterleaks version

# phrost finds PHP references for the symbol graph (app/config/lsps.yml `index.first`), pinned by version and
# checksum; phpactor runs when it fails.
ARG PHROST_VERSION=0.1.6
RUN set -eu; \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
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

# The built-in embedding model (app/index/static_model.py), pinned by revision and checksum: a table of word pieces
# that runs without a GPU or a model server. MIT licence, see THIRD_PARTY_NOTICES.md.
ARG BLINK_CODE_REVISION=7cdb353564dc53be1fb7e039f4bb9ad793cec015
ENV BUILT_IN_MODEL_DIR=/opt/blink-code
RUN set -eu; \
    mkdir -p "$BUILT_IN_MODEL_DIR"; \
    for file in model.safetensors tokenizer.json; do \
      curl -fsSL --retry 5 --retry-all-errors -o "$BUILT_IN_MODEL_DIR/$file" \
        "https://huggingface.co/minishlab/blink-code-16M/resolve/${BLINK_CODE_REVISION}/$file"; \
    done; \
    echo "0ed06d11fb406a1292d0d06841742dc67292879edc25154217e29e546c901248  $BUILT_IN_MODEL_DIR/model.safetensors" | sha256sum -c -; \
    echo "e045b2a8f3fefb32d2a3e3a0b50ef7c9bfa019387513d80cbb17bc4368d964d1  $BUILT_IN_MODEL_DIR/tokenizer.json" | sha256sum -c -

# Node and the ts-facts producer (JS/TS/Vue chunks, metrics and call facts; spec
# @.archcore/code-quality/language-fact-producers.spec.md, rules 13, 16 and 22). The same pinned,
# checksum-verified Node as the analyzer worker, so ts-facts output is identical in both places.
# Dependencies come only from the package's lock file, with install scripts disabled.
ARG NODE_VERSION=24.22.1
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    set -eu; \
    apt-get update && apt-get install -y --no-install-recommends xz-utils; \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      amd64) node_arch=x64; node_sha=6c172a9ab6718f7b801fb5a7bd486af2ee5e32758086a04b84fcce2aa77095e6 ;; \
      arm64) node_arch=arm64; node_sha=dbabf7a1cbf947e6059ffad2c27b80041db97dea1e553b62afdee7f13fca336e ;; \
      *) echo "unsupported architecture for node" >&2; exit 1 ;; \
    esac; \
    curl --fail --location --retry 5 --retry-all-errors --output /tmp/node.tar.xz \
      "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${node_arch}.tar.xz"; \
    echo "${node_sha}  /tmp/node.tar.xz" | sha256sum --check; \
    mkdir -p /opt/node; \
    tar -xJf /tmp/node.tar.xz --strip-components=1 -C /opt/node; \
    ln -s /opt/node/bin/node /usr/local/bin/node; \
    rm /tmp/node.tar.xz; \
    node --version
COPY node/ts-facts/package.json node/ts-facts/package-lock.json /opt/ts-facts/
RUN --mount=type=cache,target=/root/.npm cd /opt/ts-facts \
    && /opt/node/bin/npm ci --ignore-scripts --omit=dev --no-audit --no-fund
COPY node/ts-facts/src/ /opt/ts-facts/src/
ENV TS_FACTS_ROOT=/opt/ts-facts \
    NODE_VERSION=${NODE_VERSION}

# PHP CLI project (nikic/php-parser etc.). Lives outside /app so the dev
# bind-mount of ./Python-Service/app/ -> /app does not shadow it. Compose mounts
# only its bin/ and src/, so vendor/ always comes from this image.
# Our own code comes last, after every download: a change to it must not repeat them.
COPY php/composer.json php/composer.lock /opt/php-cli/
RUN --mount=type=cache,target=/root/.cache/composer cd /opt/php-cli && composer install --no-dev --no-interaction --no-progress --no-autoloader
COPY php/ /opt/php-cli/
RUN cd /opt/php-cli && composer dump-autoload --no-dev --no-interaction --optimize

# Same layout as the Compose bind-mount, so the image also starts without it.
COPY app/ ./

EXPOSE 9002

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "9002", "--loop", "asyncio"]
