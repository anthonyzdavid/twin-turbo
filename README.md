# Twin Turbo

Twin Turbo is a Dockerized API wrapper for a local Ollama model. The container runs both Ollama and a FastAPI service, so the LLM is always local to the container.

Default model: `llama3.2:3b`

## Files

- `Dockerfile` builds the API image on top of the Ollama runtime.
- `entrypoint.sh` starts Ollama, pulls the configured model if it is missing, then starts the API.
- `app/` contains the FastAPI wrapper.
- `docker-compose.yml` is for local testing.
- `docker-stack.yml` is for Docker Swarm.

## Local Run

```bash
docker compose up --build
```

The first launch downloads the model into the `twin_turbo_ollama` volume. Later launches reuse it.

## Swarm Deploy

Build the image on the node or push it to a registry first:

```bash
docker build -t twin-turbo:latest .
docker stack deploy -c docker-stack.yml twin-turbo
```

## Baked Model Image Tar

Use this when AWS should receive a self-contained image that already includes the `llama3.2:3b` Ollama model:

```bash
./scripts/export-baked-image.sh
```

That builds `twin-turbo:llama3.2-3b-baked` with the model stored inside the image and writes:

```bash
dist/twin-turbo-llama3.2-3b-baked.tar
```

Load it on another machine:

```bash
docker load --input twin-turbo-llama3.2-3b-baked.tar
docker run --rm -p 8080:8080 twin-turbo:llama3.2-3b-baked
```

On Apple Silicon, the default tar is `linux/arm64`, which is suitable for AWS Graviton instances. For standard x86_64 EC2, build an AMD64 tar instead:

```bash
PLATFORM=linux/amd64 \
IMAGE=twin-turbo:llama3.2-3b-baked-amd64 \
OUT_FILE=dist/twin-turbo-llama3.2-3b-baked-amd64.tar \
./scripts/export-baked-image.sh
```

For Swarm with the baked image, use `docker-stack.baked.yml`. Do not mount a volume at `/root/.ollama` for the baked image, because that would hide the model files included in the image.

For a multi-node Swarm, tag and push the image to a registry, then update `docker-stack.yml`:

```bash
docker tag twin-turbo:latest registry.example.com/twin-turbo:latest
docker push registry.example.com/twin-turbo:latest
docker stack deploy -c docker-stack.yml twin-turbo
```

## API

Health:

```bash
curl http://localhost:8080/health
```

Chat:

```bash
curl -s http://localhost:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [
      {"role": "user", "content": "Write a one sentence haiku about turbochargers."}
    ]
  }'
```

Generate:

```bash
curl -s http://localhost:8080/api/generate \
  -H "Content-Type: application/json" \
  -d '{"prompt": "Explain Docker Swarm in one paragraph."}'
```

Harness loop:

```bash
curl -s http://localhost:8080/api/harness \
  -H "Content-Type: application/json" \
  -d '{
    "iterations": 2,
    "carry_forward": true,
    "steps": [
      {
        "prompt": "Write a short Python function that validates an email string.",
        "system": "You are CodeLlama inside a Twin Turbo cylinder. Return concise code first.",
        "options": {"num_predict": 256}
      },
      {
        "prompt": "Review the previous output and suggest one improvement."
      }
    ]
  }'
```

The harness runs a simple Python loop inside the API container. It executes each step in order, optionally carries the previous response into the next prompt, injects relevant memory unless disabled, and returns per-step timing.

Twin Turbo applies `num_ctx=2048` by default for CodeLlama when Docker or the host has at least about 11 GB of RAM available. Requests can override it with `options.num_ctx` for smaller local smoke tests or larger AWS hosts.

Streaming responses use Ollama newline-delimited JSON:

```bash
curl -N http://localhost:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{
    "stream": true,
    "messages": [
      {"role": "user", "content": "Count from 1 to 5."}
    ]
  }'
```

Memory upsert:

```bash
curl -X PUT http://localhost:8080/api/memory/style \
  -H "Content-Type: application/json" \
  -d '{
    "kind": "preference",
    "content": "Prefer concise answers with direct implementation steps.",
    "tags": ["style", "preference"]
  }'
```

Memory is cached in SQLite at `/data/twin-turbo/memory.sqlite3`. Chat and generate requests use memory by default, but only inject the top relevant records into the prompt. You can disable it per request:

```bash
curl -s http://localhost:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{
    "use_memory": false,
    "messages": [
      {"role": "user", "content": "Ignore cached preferences for this one."}
    ]
  }'
```

## Memory Persistence

SQLite memory is persistent only when `/data` is backed by a Docker volume or host mount.

Local example:

```bash
docker run -d --name twin-turbo-local -p 8080:8080 \
  -v twin_turbo_memory:/data \
  twin-turbo:llama3.2-3b-baked
```

The memory survives container restarts and removals as long as the volume remains:

```bash
docker rm -f twin-turbo-local
docker run -d --name twin-turbo-local -p 8080:8080 \
  -v twin_turbo_memory:/data \
  twin-turbo:llama3.2-3b-baked
```

The memory is erased only if the volume is deleted:

```bash
docker volume rm twin_turbo_memory
```

If two containers mount the same volume, they can see the same SQLite file:

```bash
docker run -d --name twin-turbo-1 -p 8080:8080 \
  -v twin_turbo_memory:/data \
  twin-turbo:llama3.2-3b-baked

docker run -d --name twin-turbo-2 -p 8081:8080 \
  -v twin_turbo_memory:/data \
  twin-turbo:llama3.2-3b-baked
```

That is fine for light reads and occasional writes. It is not the right long-term design for many active replicas because SQLite writes are serialized through a file lock.

## Multi-Container Direction

The next version should split the system into an always-on engine control container, shared Postgres, and scalable Ollama cylinders. In Twin Turbo, a cylinder is one scalable LLM execution container.

```text
client / router
  |
  +--> engine control container API
  |
  +--> twin-turbo-cylinder-1
  +--> twin-turbo-cylinder-2
  +--> twin-turbo-cylinder-3
  +--> twin-turbo-cylinder-4
             |
             v
          Postgres
```

Use SQLite for the current local and single-container path. Move to Postgres when:

- more than one container writes memory
- replicas run on different Swarm nodes
- memory becomes shared operational state
- cylinders need task claims, dependencies, and leases
- reads/writes become frequent enough that SQLite locking is visible

Postgres should store:

- long-lived memories, preferences, and skills
- task definitions and outputs
- task dependency edges
- cylinder claims and leases
- status and heartbeat records
- optional embeddings later, using `pgvector`

## Task Coordination

Multiple LLM containers need coordination so they do not all work on the same thing. Treat work as rows in a shared task table:

```text
tasks
- id
- objective
- status: pending | blocked | ready | running | complete | failed
- input
- result
- claimed_by
- lease_expires_at
- priority
- created_at
- updated_at
```

Dependencies should be represented separately:

```text
task_dependencies
- task_id
- depends_on_task_id
```

Example workflow:

```text
Task A: inspect codebase
Task B: design API changes        depends on A
Task C: update database schema    depends on B
Task D: update endpoint code      depends on B and C
Task E: run integration tests     depends on C and D
```

Cylinders should only claim `ready` tasks whose dependencies are complete. Tasks that depend on unfinished outputs remain `blocked` or `pending`.

Postgres can safely hand out work with row locks:

```sql
BEGIN;

SELECT id
FROM tasks
WHERE status = 'ready'
  AND lease_expires_at IS NULL
ORDER BY priority DESC, created_at ASC
FOR UPDATE SKIP LOCKED
LIMIT 1;

UPDATE tasks
SET status = 'running',
    claimed_by = 'cylinder-1',
    lease_expires_at = now() + interval '5 minutes',
    updated_at = now()
WHERE id = '<selected-task-id>';

COMMIT;
```

`FOR UPDATE SKIP LOCKED` is what lets many containers ask for work at the same time without claiming the same task.

## Dependency-Aware Scaling

Some cylinders should wait because their task depends on another task's output. If a cylinder would wait for only a few seconds, keep it alive. If it will wait for minutes, scaling down saves resources.

For this image, startup is not free even though the model is baked in. A new cylinder still has to:

- start Ollama
- start the API
- load the model into memory on first inference
- warm CPU or GPU execution paths

A simple scaling policy:

```text
if ready_tasks == 0:
  scale cylinders to 0 or 1
elif ready_tasks <= 2:
  scale cylinders to 1 or 2
else:
  scale cylinders to min(ready_tasks, max_cylinders)
```

In Swarm:

```bash
docker service scale twin-turbo_twin-turbo=4
docker service scale twin-turbo_twin-turbo=1
```

Recommended shape:

```text
engine control container: always on
postgres: always on
cylinders: scale up and down based on ready task count
```

The engine control container watches task dependencies, marks tasks ready, renews or expires leases, and scales cylinders based on useful parallel work.

## Configuration

Set these environment variables in Compose or Swarm:

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_MODEL` | `llama3.2:3b` | Model pulled and used by default. |
| `OLLAMA_HOST` | `127.0.0.1:11434` | Ollama bind address inside the container. |
| `API_PORT` | `8080` | Public API port inside the container. |
| `OLLAMA_READ_TIMEOUT` | `300` | Non-streaming Ollama read timeout in seconds. |
| `OLLAMA_NUM_CTX_DEFAULT` | `2048` | Default Ollama context length applied by the API when a request does not set `options.num_ctx`. |
| `MEMORY_DB_PATH` | `/data/twin-turbo/memory.sqlite3` | SQLite memory cache path. |
| `MEMORY_MAX_CONTEXT_CHARS` | `4000` | Maximum cached memory text injected into a request. |

## Notes For Swarm

- Keep `replicas: 1` for SQLite-backed memory unless writes are rare and all replicas share the same storage safely.
- For multiple active replicas, use Postgres for shared memory and task coordination.
- The named volume stores model weights for the non-baked image. In a multi-node Swarm, constrain placement if you want the service to stay on the node that has the model volume.
- The baked image should not mount `/root/.ollama`, because that hides the model files included in the image.
- If you have NVIDIA GPUs available, add the appropriate host runtime/device configuration for your Swarm environment.
