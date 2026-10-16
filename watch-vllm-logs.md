# Running and watching vLLM

## Starting the server

Extraction uses the `vllm-qwen36` container (Qwen/Qwen3.6-35B-A3B-FP8) on
**port 8001**, which is `config.py`'s default `vllm_base_url`. Its compose file
is `~/Infrastructure/docker/vllm/compose.qwen36.yml`.

```bash
docker start vllm-qwen36        # ready in ~3 minutes
curl -s localhost:8001/v1/models
docker stop vllm-qwen36         # when finished, to free the GPU
```

(The old `~/vllm/spark-vllm-docker` / `run-recipe.sh` launcher no longer exists.)

Before starting, make sure nothing else is holding the GPU (e.g. `open-webui`
set to always-restart can re-grab it -- see `todo-after-diagnostic.md`).

## Watching vLLM logs live

`docker logs` does NOT work for this container — the launch script's `vllm serve`
process (PID 88 inside the container) has its stdout piped separately from the
container's PID 1 (`sleep infinity`), so `docker logs -f` only ever watches an
unrelated, silent pipe.

Run this instead, in your own terminal, to tail vLLM's actual output live:

```bash
docker exec a1fe3a8e9046 tail -f /proc/88/fd/1
```

If the container is restarted, the ID and PID may change. Get the current
container ID and vllm-serve PID with:

```bash
docker ps --format "{{.ID}} {{.Names}}"
docker exec <container_id> ps aux | grep "vllm serve"
```

Then substitute both into the command above.
