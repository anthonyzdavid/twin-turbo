#!/usr/bin/env bash
set -euo pipefail

MODEL="${OLLAMA_MODEL:-llama3.2:3b}"
OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
API_HOST="${API_HOST:-0.0.0.0}"
API_PORT="${API_PORT:-8080}"

export OLLAMA_HOST

echo "Starting Ollama on ${OLLAMA_HOST}..."
ollama serve &
OLLAMA_PID="$!"

cleanup() {
  echo "Shutting down..."
  kill "${OLLAMA_PID}" "${API_PID:-}" 2>/dev/null || true
}
trap 'cleanup; exit 143' INT TERM

echo "Waiting for Ollama..."
for _ in $(seq 1 120); do
  if curl -fsS "http://${OLLAMA_HOST}/api/tags" >/dev/null; then
    break
  fi
  sleep 1
done

if ! curl -fsS "http://${OLLAMA_HOST}/api/tags" >/dev/null; then
  echo "Ollama did not become ready in time." >&2
  exit 1
fi

if ! ollama list | awk 'NR > 1 {print $1}' | grep -Fxq "${MODEL}"; then
  echo "Pulling model ${MODEL}..."
  ollama pull "${MODEL}"
else
  echo "Model ${MODEL} already exists."
fi

echo "Starting Twin Turbo API on ${API_HOST}:${API_PORT}..."
/opt/twin-turbo-venv/bin/uvicorn app.main:app --host "${API_HOST}" --port "${API_PORT}" &
API_PID="$!"

wait -n "${OLLAMA_PID}" "${API_PID}"
EXIT_CODE="$?"
cleanup
wait "${OLLAMA_PID}" "${API_PID}" 2>/dev/null || true
exit "${EXIT_CODE}"
