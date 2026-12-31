# Graphify for `just graph-gaps`, a maintainer's tool. It is never part of the product's images.
FROM python:3.12-slim
ARG VERSION
RUN pip install --no-cache-dir --disable-pip-version-check "graphifyy==${VERSION}"
ENTRYPOINT ["graphify"]
