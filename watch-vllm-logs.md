# Running and watching vLLM

## Starting the server

This project's `vllm_base_url` (`config.py`, default `http://localhost:8000/v1`)
is served by the eugr community container at `~/vllm/spark-vllm-docker`, not
llama.cpp. Launch it with:

```bash
cd ~/vllm/spark-vllm-docker && ./run-recipe.sh qwen3.6-35b-a3b-fp8 --solo --setup
```

`--dry-run` instead of `--setup` previews the resolved `vllm serve` command
without running it. Recipe config: `recipes/qwen3.6-35b-a3b-fp8.yaml` (port
8000, `Qwen/Qwen3.6-35B-A3B-FP8`, `-tp 1` in solo mode).

Before starting, make sure nothing else is holding the GPU (e.g. `open-webui`
set to always-restart can re-grab it — see `todo-after-diagnostic.md`).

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
