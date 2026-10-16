# Design: Claude History Synthesis Pipeline

Architecture, data model, and pipeline mechanics. Traces to `requirements.md` REQ-### ids throughout. See `tasks.md` (next, after this is approved) for build order.

## 1. Architecture

Three independently-runnable CLI stages sharing one SQLite ledger (state/idempotency) and one append-only JSONL log (content). No stage requires another to run first in the same process (REQ-21).

```
3 sources (REQ-1): conversations.json ×2 + design_chats/*.json
        │ parse, content-hash, upsert into ledger
        ▼
   Ledger (SQLite, data/state.db)
        │ select conversations where status IN (pending, error)
        │ OR stored content_hash != freshly computed hash (REQ-8/9)
        ▼
STAGE 1 — extract (Qwen, concurrent, REQ-22a)
  N workers pull conversations from a queue; per conversation:
    1. render to position-indexed transcript
    2. single structured-output call to vLLM:
       candidates → reconcile against rest of conversation →
       final insights + exclusions (REQ-4/5)
    3. validate (schema, quote substring-match, citation exists) (REQ-7)
  → append_row() under a lock (REQ-22a)
        │
        ▼
extraction_log.jsonl (insight rows + exclusion rows, REQ-5)
        │ stratified sample
        ▼
STAGE 2 — audit (Claude Code, bounded reads, REQ-11/12)
  reads ONLY cited spans of conversations.json for sampled items
  records verdict; batch outcome vs threshold (REQ-13)
        │ audited-pass insights only
        ▼
STAGE 3 — file (Claude Code, log-only, REQ-12/14)
  group by topic → dedup check (REQ-15) → propose destination
  per insight (REQ-16) → present for review → on approval:
  write vault files + insight-template (REQ-17), render conversation
  HTML with anchors (REQ-18), update INDEX.md/STATUS.md (REQ-20)
        ▼
ledger rows → filed
```

## 2. Data model

### 2.1 Ledger — SQLite (`data/state.db`)

Chosen over JSON for the ledger specifically: needs indexed lookups by uuid, transactional state updates safe against interrupted/concurrent runs (REQ-9, REQ-22a), and simple `WHERE status = 'pending'` queries. 706 rows is trivial scale — this is a correctness argument, not a performance one.

```sql
conversation_state (
  conversation_uuid   TEXT PRIMARY KEY,
  conversation_name   TEXT,
  source_type         TEXT,     -- 'claude_ai' | 'claude_ai_design_chat' (REQ-2)
  source_file         TEXT,     -- which of the 3 REQ-1 files/dirs this came from
  content_hash        TEXT,     -- sha256; drives REQ-8/9
  message_count       INTEGER,
  project_uuid         TEXT,     -- NULL except design_chats source (REQ-1)
  project_name          TEXT,
  created_at             TEXT,    -- conversation's own created_at
  updated_at              TEXT,
  status                   TEXT,   -- pending|extracting|extracted|audited_pass|
                                    -- audited_fail|filed|skipped|error (REQ-10)
  extraction_run_id        TEXT,
  error_detail              TEXT,
  first_processed_at         TEXT,
  last_processed_at           TEXT
)

extraction_runs (
  run_id TEXT PRIMARY KEY, started_at, finished_at,
  model_id, prompt_version, concurrency,           -- REQ-22/22a
  conversations_attempted, conversations_succeeded
)

audit_samples (
  audit_id TEXT PRIMARY KEY, run_id, insight_id_or_exclusion_id,
  conversation_uuid, verdict,        -- pass|fail (REQ-11)
  failure_reason, audited_at
)

filing_log (
  insight_id, vault_path, action,   -- created|appended|merged|skipped (REQ-15)
  filed_at, notes
)
```

`content_hash` = sha256 of `(message_uuid, content_index, text)` tuples concatenated in order. A changed hash on re-export resets `status` to `pending`; prior `extraction_log.jsonl` rows for that uuid are kept (never deleted) for audit trail, superseded by a new `extraction_run_id`.

### 2.2 Extraction log — JSONL (`data/extraction_log.jsonl`, append-only)

JSONL, not SQLite, because Stage 3 reads it wholesale (REQ-12) and it needs to be diffable/greppable/resumable-by-streaming, not relationally queried. Two row kinds, `kind` discriminator:

**Insight row** (REQ-4, REQ-7, REQ-16):
```jsonc
{
  "kind": "insight",
  "insight_id": "ins_<uuid4>",
  "run_id": "...",
  "conversation_uuid": "...", "conversation_name": "...",
  "source_type": "claude_ai",                    // REQ-2
  "project": null,                                 // {uuid,name} only for design_chats source (REQ-1)
  "statement": "the durable thing worth keeping, in Qwen's own words",
  "quote": "verbatim substring from the source, <=300 chars",  // REQ-7 AC: exact substring, validated
  "confidence": "high" | "medium",
  "citations": [{
    "message_uuid": "...", "content_index": 0, "sender": "assistant",
    "start_timestamp": "...", "stop_timestamp": "..."
  }],
  "reconciled": true,           // Qwen confirmed no later contradiction (REQ-4)
  "proposed_destination": "Claude/howto/vllm-tuning.md",  // REQ-16, Qwen's first guess;
                                                             // Stage 3 may revise before user review
  "extracted_at": "..."
}
```

**Exclusion row** (REQ-5 — structured equivalent of FOR REVIEW.md's "Deliberately excluded" table):
```jsonc
{
  "kind": "exclusion",
  "exclusion_id": "exc_<uuid4>", "run_id": "...",
  "conversation_uuid": "...", "conversation_name": "...",
  "claim": "the original claim text",
  "claim_citation": {...},
  "reason": "superseded" | "corrected" | "disproved-by-user" | "assistant-self-corrected",
  "superseding_citation": {...},
  "superseding_summary": "what it was replaced with",
  "extracted_at": "..."
}
```

Validation failures (REQ-7 ACs) go to a third side-log, `data/validation_failures.jsonl` — never silently dropped, never treated as real insights.

### 2.3 Citation format (REQ-7, REQ-18)

Structured string (always present, no dependency): `claude-ai:<conversation_uuid>#<message_uuid>:<content_index> (<timestamp>)`.

Paired in the vault note with a link into a locally rendered conversation copy: `file://.../rendered/<conversation_uuid>.html#<message_uuid>-<content_index>`.

## 3. Stage 1 — Extraction (Qwen)

**Unit of work = one full conversation**, not a fixed chunk. Confirmed by direct measurement: largest conversation across both `conversations.json` files is 319 messages; total corpus is ~2.34M tokens across 706 conversations, averaging ~16 messages/conversation. Even the largest single conversation is comfortably inside Qwen's 262144-token context — no map-reduce chunking needed for v1. (A documented fallback — window + reconciliation pass — stays as a future option if an outlier conversation is ever found that doesn't fit, but isn't built for v1.)

**Transcript rendering**: each conversation becomes a position-indexed plain-text block so Qwen copies citations verbatim rather than inventing them:
```
[MSG 0 | human | uuid=288f7702... | 2024-11-06T09:39:21Z]
<content_index=0> Is a home battery worth it for someone with solar...

[MSG 1 | assistant | uuid=d67f01ec... | 2024-11-06T09:39:21Z]
<content_index=0> Short answer: usually not, unless...
```

**Prompt** (structured JSON output via vLLM's `response_format: json_schema`):
1. Insight definition per REQ-4 — open editorial framing, not a checklist: "anything the user would genuinely want to remember or come back to — a fact, a decision and its reasoning, a corrected misconception, a mental model, a connection between things, an interesting or creative idea, a concept." No fixed category list, no "would an expert already know this" gate.
2. Reconciliation instruction (REQ-4/5), explicit: scan the rest of *this* conversation for anything that later corrects/contradicts/supersedes a candidate; if found, exclude it and emit an exclusion row citing the superseding message; if the correction itself is the final position, emit only the corrected version as the insight with `reconciled: true`.
3. Output schema matching §2.2 minus run-level fields (added by pipeline code post-call, never trusted from the model).
4. Grounding constraint: `quote` must be an exact substring of the transcript passed in.

**Post-call validation** (code, not model-trusted): JSON schema check, quote substring-match, citation existence check. Failures → `validation_failures.jsonl` + conversation flagged for retry, never marked `extracted`.

**Concurrency (REQ-22a)**: reusing the proven pattern from this user's own `poster-train/pipeline/generate_descriptions.py` and `poster-gen-qwen/tools/retag_posters.py` — both already call this same vLLM server concurrently in production. Design choice: **refill-slot `ThreadPoolExecutor`** (`generate_descriptions.py`'s pattern — submit `--concurrency` futures up front, `wait(..., return_when=FIRST_COMPLETED)`, refill as each completes) over `retag_posters.py`'s simpler submit-all-at-once, because 706 conversations submitted at once would create excessive pending-request backlog against vLLM; refill keeps the in-flight count bounded to exactly `--concurrency`.
- Default `--concurrency`: informed by the server's current effective concurrency at `--gpu-memory-utilization 0.65` (13.77x for full-context requests, measured directly) — start conservative at **8** (mirrors `generate_descriptions.py`'s own default) since most conversations are much shorter than 262144 tokens, leaving headroom; user can raise via `--concurrency` if `chat-insights status`/observed throughput shows spare capacity.
- Failure handling: **bounded retry with backoff** (mirrors `generate_descriptions.py`, not `retag_posters.py`'s log-and-skip) — a schema-validation or request failure retries the same conversation up to 3 times before flagging `error`, since a spurious malformed-JSON response shouldn't permanently skip a conversation the way a poster-generation fallback-to-old-tags reasonably can.
- Thread safety: a `threading.Lock` around `extraction_log.jsonl` appends and ledger status updates (mirrors both reference implementations' lock-around-output-write pattern) — concurrent workers never interleave a JSONL line or race a SQLite write.
- Requests via plain `requests.post()` to `http://localhost:8000/v1/chat/completions` (REQ-22), not the OpenAI SDK — matches both reference implementations, avoids an extra dependency.

## 4. Stage 2 — Audit (Claude Code)

Stratified sample per run: weighted toward low-`confidence` insights and conversations that also produced exclusions (highest-risk "starts one place, ends another" cases, REQ-4/5), plus a random control group. Sample size: `min(N, ceil(5% of insights))`, floor 15–20 for small batches — configurable.

Per sampled item: Claude reads only the cited message(s) directly from the source file by uuid (REQ-12) — bounded, not full-conversation, except when judging "was this really superseded" needs a little surrounding context (still bounded, not the whole corpus).

Batch verdict thresholds (REQ-13, configurable, not hardcoded): ≥90% pass → accept batch as `audited_pass`; 70–90% → accept passing conversations, targeted re-extraction only of conversations with a failed sampled item; <70% → escalate to user rather than silently retrying (likely a systemic prompt issue).

`Claude History Insights - FOR REVIEW.md` (REQ-23) is used here specifically: for conversations it already covers, compare Qwen's extraction against that file's findings as an additional calibration check, on top of the stratified sample — not as ledger seed data.

## 5. Stage 3 — Vault filing (Claude Code)

Reads `extraction_log.jsonl` rows where the conversation is `audited_pass` only (REQ-12/14) — never reopens source conversation files except during the render step (§6, which reads only the specific conversation being rendered, driven by the log, not a raw scan).

1. Group insights by topical similarity (Claude's own judgment, since it's already reading the log) into candidate destination notes.
2. Dedup check (REQ-15): search existing vault notes (title + heading text) for overlap; propose append/merge instead of a new note where found.
3. Each insight already carries a `proposed_destination` from Stage 1 (REQ-16); Stage 3 may revise it based on the dedup check and grouping.
4. Present the full batch (destinations + content + citations) to the user; `--dry-run` shows this without writing (REQ-14).
5. On explicit approval: write vault files using `templates/insight-template.md` (REQ-17) for new notes, or append into an existing how-to/practice note where that fits better; every note gets the `insight` tag (REQ-19) plus any other applicable tags from the existing vocabulary.
6. Update `index/INDEX.md` (one row per new/updated note) and the existing "Claude vault population" line in `STATUS.md`, not a new entry (REQ-20).
7. Mark ledger rows `filed`, record `filing_log` entries.

## 6. Conversation HTML renderer (REQ-18)

A small, separate render step: for each conversation that has at least one filed insight, render a static HTML file to `data/rendered/<conversation_uuid>.html` with one `<div id="{message_uuid}-{content_index}">` per content item, sender-labeled, timestamped. Runs as part of Stage 3 (or a `chat-insights render <uuid>` subcommand for on-demand re-render), not Stage 1 — only conversations that actually produce filed insights need rendering, not all 706 (avoids doing wasted rendering work for the majority of conversations that yield zero insights, per REQ-6).

## 7. Vault-side additions

**New tag** `insight` added to the tag table in both `Claude/README.md` and `Claude/CLAUDE.md` (REQ-19), described as "synthesized from chat history."

**New template** `templates/insight-template.md` (REQ-17), styled like the existing 5:
```yaml
---
title: "{{title}}"
date: {{date}}
tags: [insight, ...]
status: active
source: chat-history-synthesis
---

# {{title}}

> Added: {{date}} | Synthesized from Claude chat history

## Insight

*The durable, final-position statement.*

## Context

*Why this came up / what problem it solves.*

## Sources

- [[conversation name]] (date) — claude-ai:<uuid>#<msg_uuid>:<idx> (<timestamp>) — [rendered copy](file://.../rendered/<uuid>.html#<msg_uuid>-<idx>)
```

## 8. Code structure

```
file-chat-insights/
├── specs/{requirements,design,tasks}.md
├── src/chat_insights/
│   ├── cli.py                    # extract / audit / file / status / render subcommands
│   ├── config.py                 # source file list (REQ-3a), vLLM endpoint+model (REQ-22),
│   │                              # concurrency default, audit thresholds — all overridable
│   ├── sources/
│   │   ├── claude_ai.py          # conversations.json ×2 parsing (REQ-1)
│   │   └── claude_ai_design.py   # design_chats/*.json parsing (REQ-1, project field)
│   ├── ledger.py                 # SQLite schema + CRUD (§2.1)
│   ├── extraction/
│   │   ├── prompt.py             # REQ-4 insight definition + reconciliation instructions, versioned
│   │   ├── schema.py             # pydantic models for insight/exclusion rows (§2.2)
│   │   ├── client.py             # requests-based vLLM client, retry+backoff (§3)
│   │   └── runner.py             # refill-slot ThreadPoolExecutor orchestration (§3, REQ-22a)
│   ├── audit/
│   │   ├── sampler.py            # stratified sampling (§4)
│   │   └── runner.py
│   ├── filing/
│   │   ├── grouping.py, dedup.py, vault_writer.py, render.py (§6), runner.py
│   └── log_io.py                 # JSONL append/read with lock (§2.2, REQ-22a)
├── data/                          # gitignored: state.db, extraction_log.jsonl,
│                                   # validation_failures.jsonl, rendered/
├── templates/insight-template.md
└── tests/ (synthetic fixtures only, never real conversation data)
```

**CLI**: `chat-insights status`, `extract [--limit N] [--force] [--concurrency N]`, `audit [--sample-size N]`, `audit record <id> pass|fail --reason ...`, `file [--dry-run]`, `render <uuid>`, `ledger show <uuid>`.

## 9. Verification

Per the plan's verification section: synthetic-fixture unit tests (hash stability, schema validation, quote-match rejection, ledger transitions, concurrent-write safety under the lock); a real `extract --limit 5` dry run compared by hand against FOR REVIEW.md's known findings for the same conversations; `audit` over that batch; `file --dry-run` before any real write; full run ending with `status` showing all 706 conversations in `filed` or `skipped`, zero in `error`.

## 10. As built (October 2026)

The sections above are the original plan. This records how the pipeline actually works now, where it differs. Where the two disagree, this section is current.

### Sources
- Claude: `conversations.json` exports and `design_chats/*.json` (`sources/claude_ai.py`). Artifact content, artifact updates and `create_file` text are included in the transcript; SVG artifacts contribute only their title.
- **ChatGPT** (`sources/chatgpt.py`): every `conversations-NNN.json` under `data/chatgpt/` (override with `CHAT_INSIGHTS_CHATGPT_DIR`). It follows the thread the user saw (from `current_node` back to the root), keeps user/assistant `text` and `multimodal_text`, and drops reasoning/thoughts. Images become `[image]`. `source_type = "chatgpt"`; citation prefix `chatgpt:`.

### Stage 1 — extraction
- Model: `vllm-qwen36` container (Qwen3.6-35B-A3B-FP8) on **port 8001**. Start and watch it as described in `watch-vllm-logs.md`. It needs about 73 GB of free GPU memory, so stop any llama-servers first.
- Prompt `v7` aims for personal value. Each insight has a **kind**:
  - `answer`: answers a question the user asked; carries `question`.
  - `idea` and `project`: explorations and decisions.
  - `technical_note` and `general_knowledge`: filed as one-liners.
  - Every row also has `why_it_matters`.
- **Unconstrained JSON**: the schema is written into the prompt and the output is validated with pydantic, with retries. xgrammar `response_format` gave empty or degenerate output, which was verified with A/B runs.
- `quote` is a pointer: one short sentence, verbatim after normalisation (whitespace, markdown, quote characters, PDF hyphenation), at least 4 words (`MIN_QUOTE_WORDS`). If the quote fails, there are up to 2 plain-text **quote-repair** calls, the second with feedback on what failed. Repaired rows are flagged `quote_repaired`.
- `extract --force` archives the old logs and resets the ledger for reprocessing.

### Stage 2 — audit (bounded review)
- Claude reviews **every** insight, not a sample, from the statement, the quote and the cited passage only. It **never reads whole conversations**, because that would defeat the point of using the local model.
- Verdicts are recorded per insight. Then `audit finish --run-id R --drop-failed` advances every conversation and holds back only the failed items, which filing skips.
- Common reasons for failing an item: wrong or invented commands, flags and APIs; outdated claims; facts that are wrong for this hardware (GB10 is Blackwell sm_121 with a single GPU); duplicates; one-offs (lyrics, letters, fare checks); content-free items.
- Batch results so far: Claude batches about 7% failed; ChatGPT batch 143 of 761 failed (19%).

### Stage 3 — filing
- `file prepare` lists candidates. `file decide <id> <action>` records decisions, append-only, in `data/filing_decisions.jsonl`; for bulk work, Claude writes them with `record_decision`. `file execute --dry-run` shows the plan, and `file execute` writes after the user approves.
- Actions:
  - `create`: a note in `--destination`.
  - `archive`: the insight is kept as a one-liner on `Chat Insights - Archive.md` (vault root) instead of getting its own note. Use it for generic how-tos, one-off script bug fixes, and vague or dated answers.
  - `skip_duplicate` and `merge_into_existing`.
- **One-liners**, appended with an `<!-- ins_id -->` marker so they are never added twice:
  - `technical_note` goes to `AI-ML/Technical Insights.md`.
  - `general_knowledge` goes to `Haidi-Brain/7 ME General Knowledge/General Knowledge.md`.
- Notes are grouped one per (destination, conversation), use the legacy frontmatter (title/updated/created), and are titled from the question. A slug collision gets a `-<uuid6>` suffix.
- **`Chat Insights` subfolders**: folders with many insight notes keep them in `<folder>/Chat Insights/`. `execute_filing` files into that subfolder whenever it exists. In October 2026, 573 notes in 21 folders with 10 or more insight notes were moved there; `filing_log`, `Claude/index/INDEX.md` and the Filed Pages list were updated to match.
- After each write: one INDEX row per new note in `Claude/index/INDEX.md`, the STATUS line updated, and **`Chat Insights - Filed Pages.md`** (vault root) regenerated from `filing_log`. Nothing new goes into `Claude/` apart from the INDEX and STATUS updates.

### Batch workflow (what to do next time)
1. Put new exports in `data/` (ChatGPT under `data/chatgpt/`).
2. `docker start vllm-qwen36`, then `chat-insights extract`.
3. Claude reviews every insight (bounded) and records verdicts, then runs `audit finish --drop-failed` for each run.
4. `file prepare`. Claude assigns destinations (existing folders where possible) and splits keep from `archive`.
5. `file execute --dry-run`, show the user, and run `file execute` only after approval.
6. `docker stop vllm-qwen36`.

### State (end of the October 2026 session)
- Ledger: 882 conversations `filed`, 259 `audited_pass` (nothing left pending for them; earlier batches whose remaining items were failed or already filed).
- 662 distinct vault paths in `filing_log`.
- No automated tests exist yet (§9 is still a plan); changes were verified with dry runs and by checking that every filed path exists.
