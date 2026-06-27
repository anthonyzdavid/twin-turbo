#!/usr/bin/env bash
set -euo pipefail

MODEL="${OLLAMA_MODEL:-llama3.2:3b}"
IMAGE="${IMAGE:-twin-turbo:llama3.2-3b-baked}"
PLATFORM="${PLATFORM:-}"
OUT_DIR="${OUT_DIR:-dist}"
OUT_FILE="${OUT_FILE:-${OUT_DIR}/twin-turbo-llama3.2-3b-baked.tar}"

mkdir -p "${OUT_DIR}"

if [ -z "${DOCKER_CONFIG:-}" ] && [ "${USE_TEMP_DOCKER_CONFIG:-0}" = "1" ]; then
  TEMP_DOCKER_CONFIG="$(mktemp -d)"
  printf '{}\n' > "${TEMP_DOCKER_CONFIG}/config.json"
  export DOCKER_CONFIG="${TEMP_DOCKER_CONFIG}"
fi

if [ "${SKIP_BUILD:-0}" != "1" ]; then
  if [ -n "${PLATFORM}" ]; then
    DOCKER_BUILDKIT=1 docker build \
      --platform "${PLATFORM}" \
      --file Dockerfile.baked \
      --build-arg "OLLAMA_MODEL=${MODEL}" \
      --tag "${IMAGE}" \
      .
  else
    DOCKER_BUILDKIT=1 docker build \
      --file Dockerfile.baked \
      --build-arg "OLLAMA_MODEL=${MODEL}" \
      --tag "${IMAGE}" \
      .
  fi
fi

docker save "${IMAGE}" --output "${OUT_FILE}"

echo "Wrote ${OUT_FILE}"
du -h "${OUT_FILE}"
