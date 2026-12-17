# chat-insights

Turns a pile of exported AI chat conversations into notes in an Obsidian vault. A local model reads every conversation and pulls out the things worth keeping; Claude checks a sample of what it found against the source; nothing is written to the vault until a person has seen and approved it.

It handles Claude.ai exports (`conversations.json`, plus design chats) and ChatGPT exports (`conversations-NNN.json`).

## Local model for reading, Claude for checking

There were about 1,100 conversations, which is too many to read by hand and too many (and too personal) to send to a cloud model. So the volume work runs locally: Qwen3.6-35B-A3B in vLLM reads each whole conversation and none of it leaves the machine. The local model summarises well, but it cannot tell whether the answer it is summarising was right. The checking is done by Claude, which only ever sees the extracted insight, its quote and the cited passage, never the whole conversation.

## Pipeline

Three stages, each a separate command. They share a SQLite ledger (`data/state.db`) and an append-only JSONL log (`data/extraction_log.jsonl`), and any stage can be stopped and re-run.

1. **Extract (local).** Each conversation is rendered as a numbered transcript and sent to the model in one structured-output call. It returns insights, each tagged as an `answer`, `idea`, `project`, `technical_note` or `general_knowledge`, with a "why it matters" line, a citation to the exact message and a verbatim quote. Claims that are corrected later in the same conversation become *exclusions*, with a pointer to the correction; only the corrected version can be filed. Every insight is validated: the quote must be an exact substring of the cited message, and the citation must exist.
2. **Audit (Claude or a person).** A stratified sample of insights and exclusions is shown with only the cited source text. Each gets a pass or fail. With 8 or more verdicts, the batch is accepted at a 90% pass rate or above, retried from 70%, and escalated to a person below that. With fewer, only the conversations whose items failed are retried.
3. **File (with approval).** Each audited insight is shown with possible duplicates and possible matching notes already in the vault, as candidates to check, not decisions. A destination and a reason are recorded for each one, then `file execute --dry-run` shows every file that would be written. Only a run without `--dry-run` writes to the vault.

The ledger stores a content hash per conversation, so a second run only processes new or changed conversations.

## Requirements

- Python 3.10+ and [uv](https://docs.astral.sh/uv/)
- An OpenAI-compatible endpoint serving a model with structured output. Developed against `Qwen/Qwen3.6-35B-A3B-FP8` on vLLM, on an NVIDIA DGX Spark.

## Usage

```bash
uv sync
uv run chat-insights status                          # count of conversations in each state
uv run chat-insights extract --limit 20              # stage 1; --concurrency N, --force
uv run chat-insights audit prepare --sample-size 30  # stage 2: print a sample to review
uv run chat-insights audit record <audit_id> pass --run-id <run> --item-id <id>
uv run chat-insights audit finish --run-id <run>
uv run chat-insights file prepare                    # stage 3: insights that still need a destination
uv run chat-insights file decide <insight_id> create --destination "Notes/howto" --reasoning "..."
uv run chat-insights file execute --dry-run          # show what would be written
uv run chat-insights file execute                    # write it
```

## Configuration

Set with environment variables (defaults are in `src/chat_insights/config.py`):

| Variable | What it sets |
|---|---|
| `CHAT_INSIGHTS_CONVERSATIONS_JSON` | Comma-separated paths to Claude.ai `conversations.json` files |
| `CHAT_INSIGHTS_DESIGN_CHATS_DIR` | Folder of Claude.ai design-chat JSON files |
| `CHAT_INSIGHTS_CHATGPT_DIR` | Folder searched for ChatGPT `conversations-NNN.json` files |
| `CHAT_INSIGHTS_DATA_DIR` | Ledger, logs and rendered HTML (default `data/`) |
| `CHAT_INSIGHTS_VLLM_URL`, `CHAT_INSIGHTS_MODEL_ID` | The model endpoint and name |
| `CHAT_INSIGHTS_CONCURRENCY`, `CHAT_INSIGHTS_MAX_TOKENS` | Parallel requests (default 8) and the per-call token cap (default 8000; the model is a reasoning model and needs a cap) |

The vault location is set by `VAULT_ROOT` in `src/chat_insights/filing/runner.py`.

## Design documents

- `specs/requirements.md`: requirements and acceptance criteria (REQ-1 onwards)
- `specs/design.md`: architecture and data model
- `specs/tasks.md`: build order
- `templates/insight-template.md`: the note format written to the vault
