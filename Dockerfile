FROM ollama/ollama:0.9.2

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_MODEL=llama3.2:3b \
    OLLAMA_NUM_CTX_DEFAULT=2048 \
    API_HOST=0.0.0.0 \
    API_PORT=8080 \
    MEMORY_DB_PATH=/data/twin-turbo/memory.sqlite3

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        python3 \
        python3-pip \
        python3-venv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/twin-turbo

COPY requirements.txt .
RUN python3 -m venv /opt/twin-turbo-venv \
    && /opt/twin-turbo-venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/twin-turbo-venv/bin/pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY entrypoint.sh /usr/local/bin/twin-turbo-entrypoint
RUN chmod +x /usr/local/bin/twin-turbo-entrypoint

VOLUME ["/root/.ollama", "/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${API_PORT}/health || exit 1

ENTRYPOINT ["/usr/local/bin/twin-turbo-entrypoint"]
