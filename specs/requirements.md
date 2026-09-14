# Requirements: Claude History Synthesis Pipeline

User stories and acceptance criteria only — no implementation detail. See `../` plan file and (once approved) `design.md` for architecture.

## Scope & sources

**REQ-1**: The system MUST parse **three** Claude.ai export sources as the v1 data source:
- `/home/haidij/Personal/Claude/conversations.json` — 448 conversations, 2024-11-01 to 2026-04-13 (older export).
- `/home/haidij/Personal/Claude/exports/extracted/conversations-000/conversations.json` — 257 conversations, 2026-04-12 to 2026-09-13 (newer export, generated today per its manifest).
- `/home/haidij/Personal/Claude/exports/extracted/design_chats-000/design_chats/*.json` — 1 conversation (a "Cards" voucher-design chat), different schema (`title`, `project: {uuid, name}`, `messages[].content.content`), notable because **it is the only conversation data that carries an explicit Project link** (`project.uuid`, `project.name`).
- Confirmed by direct comparison: the two `conversations.json` files have **zero overlapping conversation uuids** and contiguous, non-duplicate date ranges — they are complementary, not redundant. Treating either alone as "the" source silently loses roughly five months of history.
- AC: The combined ledger contains all 706 conversations (448 + 257 + 1) with no duplicates.
- AC: Every conversation is read without error, or a per-conversation parse failure is logged and does not abort the run.
- AC: If a future export introduces a genuine duplicate `uuid` across sources, the pipeline detects and dedupes it (keep the one with the later `updated_at`) rather than processing it twice.
- AC: The design_chats conversation's `project` field is preserved through extraction into the insight log (as an optional `project` citation field), even though no other source provides it.

**REQ-1a — Project attribution is out of scope beyond REQ-1's design_chats case.** Investigated directly: regular `conversations.json` entries (the other 705) carry no project reference field at all (verified: identical 7-key schema — `uuid`, `name`, `summary`, `created_at`, `updated_at`, `account`, `chat_messages` — across every conversation in both files, no project field present in any). The user has 8 named Projects (Poster generation, Yno, London Botanica, Cashola, Personal Productivity, Creativity, Friends, neoManager) whose conversations cannot be attributed by this export format. No heuristic (name/date matching) is attempted — false attribution is worse than no attribution. This is a permanent limitation of Anthropic's export, not a gap the pipeline can close.
- AC: No code attempts to infer project membership for conversations lacking an explicit `project` field.

**REQ-2**: Local Claude Code `.jsonl` session transcripts are OUT OF SCOPE for v1 execution, but no v1 data structure may block adding them later.
- AC: Ledger and extraction-log schemas include a `source_type` field, currently `"claude_ai"` or `"claude_ai_design_chat"`.
- AC: No code path assumes `source_type` can only be those two values (e.g. no hardcoded conditionals that would need rewriting, not just extending, to add a third source).

**REQ-3**: The raw zip files under `exports/` (`conversations-000.zip`, `design_chats-000.zip`, `feedback-000.zip`, `light_metadata-000.zip`, `memories-000.zip`, `projects-000.zip`) and the non-conversation extracted categories (`feedback`, `light_metadata`, `memories`, `projects`) are out of scope for v1 — only the three sources named in REQ-1 are parsed as chat history. (`projects/*.json` holds Project metadata and uploaded docs only, no conversation content — confirmed by direct inspection.)
- AC: Pipeline code never reads `feedback`, `light_metadata`, `memories`, or `projects` data.
- AC: Pipeline code never unzips or reads the `.zip` files directly — it reads the already-extracted files named in REQ-1.

**REQ-3a**: Because exports will recur (the user re-exports periodically, as evidenced by two manifests already present, one from this morning and one from this evening), the source list MUST be config-driven (a list of file paths), not hardcoded to exactly two files, so a third future export file can be added without a code change.
- AC: Adding a new `conversations.json` path to config and re-running `extract` picks up its conversations without modifying pipeline code.

## Extraction quality

**REQ-4 — What counts as an insight.** Deliberately open, not a rigid checklist — an insight is **anything from the conversation the user would genuinely want to remember or come back to**: a useful fact, a decision and its reasoning, a corrected misconception, a mental model, a connection between two things or ideas, an interesting or creative idea, a concept — any of these. This is editorial judgment, not category-matching; Qwen is not restricted to a fixed list of insight "types." The only hard constraint is final-position: whatever is extracted must be what the conversation actually landed on, not a claim later contradicted or dropped within the same conversation (that goes to the exclusion log instead, per REQ-5).
- AC: The extraction prompt does not gate candidates on a fixed category list or a "would an expert already know this" bar — both were considered and explicitly rejected as too narrow.
- AC: Given a conversation where an early claim is corrected later, the extraction output contains the corrected claim as an insight and the early claim as an exclusion, not both as insights.
- AC: The FOR REVIEW.md file's 10 sections (config facts, benchmarks, architecture decisions, corrected misconceptions, gotchas/bug patterns, cross-domain tradeoffs, management advice) are usable as worked examples of the *range* of things that qualify, without being read as an exhaustive category list.

**REQ-5**: Any candidate claim contradicted, corrected, or superseded later in the same conversation MUST be recorded in an exclusion log entry with: original claim text, citation to where it was stated, citation to the superseding message, and a reason.
- AC: No claim is silently dropped — every candidate that doesn't become an insight either becomes an exclusion row or is excluded for a documented non-contradiction reason (e.g. "not something the user would want to recall").

**REQ-6**: Extraction is a curation pass, not transcription. Most conversations may yield zero insights.
- AC: A conversation with no durable content (e.g. a one-off factual question with no follow-up, routine task mechanics with no reusable idea) produces an empty insight list without error.

**REQ-7**: Every insight MUST carry a source citation sufficient to reconstruct its exact position: conversation `uuid`, conversation `name`, message `uuid`, content-item index, sender, `start_timestamp`, `stop_timestamp`, and a verbatim supporting quote (≤300 chars).
- AC: The quote is an exact substring of the cited message's text (validated programmatically; insights that fail this check are rejected, not filed).
- AC: The cited `message_uuid` + `content_index` combination exists in the source conversation (validated programmatically).

## State & resumability

**REQ-8**: The system MUST maintain a durable per-conversation ledger keyed by conversation `uuid` + a content hash.
- AC: Re-exporting/editing a conversation changes its content hash and the ledger detects this (conversation returns to a reprocessable state) rather than silently treating it as already done.

**REQ-9**: Re-running the pipeline MUST skip conversations already processed at their current content hash, and process only new/changed conversations on subsequent runs.
- AC: Running `extract` twice in a row with no source changes performs zero additional model calls on the second run.
- AC: Interrupting a run partway through and re-running resumes from the first unprocessed conversation, not from the start.

**REQ-10**: The ledger MUST track at minimum these conversation-level states: `pending`, `extracted`, `audited_pass`, `audited_fail`, `filed`, `skipped`, `error`.
- AC: `chat-insights status` reports an accurate count of conversations in each state at any point in the pipeline.

## Audit

**REQ-11**: Claude Code MUST spot-audit a sample of extracted insights and exclusions by reading the actual cited source position and confirming: the insight is faithfully stated, it is genuinely the final/non-superseded position, and correctly-excluded contradictions were caught.
- AC: Every audit run produces a persisted verdict (pass/fail + reason) per sampled item.

**REQ-12**: Claude Code MUST NOT read full raw conversations at pipeline scale — only the extraction log during normal filing, and only specifically cited spans during an audit sample.
- AC: The `file` command's implementation never opens `conversations.json`.

**REQ-13**: Audit results MUST determine a batch-level outcome against a documented, configurable pass-rate threshold: accept, targeted re-extraction of failing conversations only, or escalation to the user.
- AC: A batch below the escalation threshold halts automatic processing and surfaces a message to the user rather than retrying silently or proceeding to filing.

## Vault filing

**REQ-14**: Vault writes MUST be performed only by Claude Code (never Qwen directly), MUST follow the vault's existing conventions (frontmatter, `[[wikilinks]]`, `## Sources`, INDEX.md row-per-note, STATUS.md updates), and MUST NOT execute until the user has reviewed and approved the batch of proposed destinations.
- AC: The `file` command has a `--dry-run` mode that shows every proposed vault write (path, content, action) without writing anything.
- AC: A real (non-dry-run) file pass only proceeds after explicit user approval of that batch.

**REQ-15**: Before filing, existing vault notes MUST be checked for duplication/near-duplication; matching content is appended/merged rather than filed as a redundant new note.
- AC: Given an insight topically overlapping an existing note (e.g. another `vLLM tuning` fact when `Claude/howto/...` on the topic already exists), the filing plan proposes an append/merge action, not a new-file action.

**REQ-16**: Each insight's proposed vault destination (`Claude/...` or a cross-vault topic folder) is generated per-insight by the filing stage and presented for review — not fixed by a single hardcoded rule.
- AC: The extraction/filing log schema includes a `proposed_destination` field, populated before user review.

**REQ-17**: A new vault template for "insight" notes MUST exist, consistent in style with the vault's existing 5 templates.
- AC: `templates/insight-template.md` exists with `title`, `date`, `tags` (including `insight`), `status`, `source` frontmatter fields and a `## Sources` section.

**REQ-18**: Every filed insight's vault note MUST link back to its source: the structured citation string AND a link into a locally rendered, per-message-anchored HTML copy of the source conversation.
- AC: Opening a filed note's source link in a browser lands on (or immediately adjacent to) the cited message.

**REQ-19**: The vault's fixed tag vocabulary MUST be extended with a new `insight` tag, documented in both `Claude/README.md` and `Claude/CLAUDE.md`, and applied to every note this pipeline creates.
- AC: Both files list `insight` in their tag table with a description matching "synthesized from chat history."

**REQ-20**: `index/INDEX.md` gets one row per new/updated note; `STATUS.md`'s existing "Claude vault population" line is updated to reflect pipeline progress, rather than a new untracked project line being added.
- AC: After a filing pass, INDEX.md's row count increases by exactly the number of net-new notes created (append/merge actions update existing rows' summaries instead, not add new rows).

## Repeatability / engineering

**REQ-21**: The pipeline MUST be runnable as a CLI with distinct, independently-resumable commands for: run extraction, run audit sample, run vault filing, show status.
- AC: `chat-insights status`, `extract`, `audit`, `file` each run and exit cleanly as separate invocations without requiring the others to run first in the same process.

**REQ-22**: All bulk extraction calls MUST go through the existing vLLM OpenAI-compatible endpoint at `http://localhost:8000` using `Qwen/Qwen3.6-35B-A3B-FP8`. No other model/API dependency for extraction.
- AC: `config.py` exposes the endpoint URL and model id as overridable settings, defaulting to the above.

**REQ-22a**: Stage 1 extraction MUST send multiple conversations to Qwen concurrently, not one at a time, following the pattern already proven in this user's other projects against the same vLLM server (`poster-train/pipeline/generate_descriptions.py`'s refill-slot `ThreadPoolExecutor`, `poster-gen-qwen/tools/retag_posters.py`'s `--concurrency` flag tuned to vLLM's serving limit). Concurrency is a CLI-overridable setting, not hardcoded, since the right value depends on the current `--gpu-memory-utilization` (affects available KV cache and thus effective concurrent-request capacity — observed 13.77x at 0.65 utilization, 20.33x at 0.8, for full 262144-token requests) and may need retuning if that changes.
- AC: `extract` accepts a `--concurrency`/`--workers` flag (default informed by the vLLM server's current effective concurrency, not an arbitrary constant).
- AC: A single failed/slow conversation does not block others — failures are caught and logged per-conversation (mirroring `retag_posters.py`'s no-retry-just-log-and-continue approach) or retried per-conversation (mirroring `generate_descriptions.py`'s bounded retry-with-sleep), a choice to make explicit in design.md rather than leave implicit.
- AC: Output writes (extraction_log.jsonl, ledger updates) are safe under concurrent writers (e.g. a lock around appends, as both reference implementations do), so concurrent workers never interleave/corrupt a JSONL line or race on a SQLite write.

**REQ-23**: The prior manual file `Claude History Insights - FOR REVIEW.md` is used only as a quality-calibration reference during audits (comparing Qwen's output against it for the same conversations), never as seed/ledger data.
- AC: No conversation is marked `filed` or `audited_pass` on the basis of that file alone; every filed insight traces to a real extraction_log row produced by Stage 1.

## Out of scope (v1)

- Local Claude Code `.jsonl` transcript ingestion (REQ-2 reserves the schema; parsing itself is v1.1).
- Any UI beyond the CLI.
- Automatic (non-reviewed) vault writes.
