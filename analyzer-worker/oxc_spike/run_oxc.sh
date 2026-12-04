#!/bin/sh
# Oxc facts spike (throwaway). Run from api/ after building the image:
#   docker build -t oxc-spike-worker -f analyzer-worker/Dockerfile .
# Writes Oxc facts for each sample and its broken copy into
# Python-Service/app/tests/fixtures/oxc_spike/out/, with the worker's isolation:
# no network, read-only filesystem, read-only source, 1 GB memory, 2 CPUs.
set -eu
FIX="$PWD/Python-Service/app/tests/fixtures/oxc_spike"
mkdir -p "$FIX/out"
for sample in ${SAMPLES:-angular react vue}; do
  for src in "$FIX/$sample" "$FIX/broken/$sample"; do
    [ -d "$src" ] || continue
    name="$sample"
    [ "$src" = "$FIX/broken/$sample" ] && name="broken-$sample"
    docker run --rm --network none --read-only --memory 1g --cpus 2 -v "$src:/src:ro" \
      --entrypoint node oxc-spike-worker /opt/analyzer-worker/oxc_spike/facts.mjs /src --sample "$sample" --runs 3 \
      > "$FIX/out/$name.json"
    echo "$name: $(wc -c < "$FIX/out/$name.json") bytes"
  done
done
