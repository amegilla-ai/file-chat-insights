# Tasks: Claude History Synthesis Pipeline

Ordered, testable build steps. Each cites the REQ-### it satisfies. No task starts until `design.md` is approved; no vault-writing task runs against real data until the user approves that specific batch (REQ-14).

## Phase 0 — Project scaffold

- **T-1**: Create `pyproject.toml`, `src/chat_insights/` package skeleton, `tests/` dir, `.gitignore` (excluding `data/`). No REQ, pure scaffolding.
- **T-2**: `config.py` — source file list (REQ-3a), vLLM endpoint + model id (REQ-22), default concurrency (REQ-22a), audit thresholds (REQ-13), all overridable via env/CLI. Unit test: defaults load correctly, override works.

## Phase 1 — Ledger

- **T-3**: `ledger.py` — SQLite schema from design.md §2.1 (`conversation_state`, `extraction_runs`, `audit_samples`, `filing_log`) + CRUD. Satisfies REQ-8, REQ-10.
  - Test: create ledger, insert conversation, transition through all states in REQ-10, query by status.
- **T-4**: Content-hash function (sha256 of ordered `(message_uuid, content_index, text)` tuples). Satisfies REQ-8.
  - Test: same conversation → same hash; a changed message → different hash; hash is order-sensitive.

## Phase 2 — Source parsing

- **T-5**: `sources/claude_ai.py` — parse both `conversations.json` files (REQ-1), normalize to a common internal conversation representation, compute content hash, upsert into ledger with `source_type='claude_ai'`.
  - Test (synthetic fixture, not real data): parses a small fixture matching the real schema; dedupes on uuid; per-conversation parse failure logs and continues (REQ-1 AC).
- **T-6**: `sources/claude_ai_design.py` — parse `design_chats/*.json` (REQ-1), map its different schema (`title`, `project`, `messages[].content.content`) into the same internal representation, preserve `project_uuid`/`project_name` (REQ-1 AC), `source_type='claude_ai_design_chat'`.
  - Test: fixture with a `project` field round-trips into ledger's `project_uuid`/`project_name` columns.
- **T-7**: Ingest command (`chat-insights ingest` or folded into `extract`'s pre-step) — run all sources, upsert ledger, report new/changed/unchanged counts. Satisfies REQ-9 (resumability starts here).
  - Test: run twice with no source changes → zero new/changed on second run.

## Phase 3 — Extraction (Stage 1)

- **T-8**: Transcript renderer — conversation → position-indexed text block (design.md §3). No new REQ directly, but is what makes REQ-7's citation accuracy achievable.
  - Test: renders a fixture conversation; every `message_uuid`/`content_index` in the output is findable and matches source.
- **T-9**: `extraction/schema.py` — pydantic models for insight/exclusion rows (design.md §2.2), JSON schema for vLLM structured output. Satisfies REQ-4, REQ-5, REQ-7 (schema-level).
- **T-10**: `extraction/prompt.py` — the REQ-4 insight definition (open/editorial, not checklist) + REQ-5 reconciliation instructions, versioned (`prompt_version` field ties to `extraction_runs`).
- **T-11**: `extraction/client.py` — `requests`-based call to `http://localhost:8000/v1/chat/completions` (REQ-22), structured output, timeout, bounded retry with backoff on failure (design.md §3, REQ-22a AC).
  - Test: mock server — success path, malformed-JSON retry path, exhausted-retries → error path.
- **T-12**: Post-call validation — JSON schema check, quote substring-match (REQ-7 AC), citation-existence check (REQ-7 AC). Failures → `validation_failures.jsonl`, conversation flagged for retry not `extracted`.
  - Test: a fabricated response with a non-matching quote is rejected; a response with a bogus `message_uuid` is rejected.
- **T-13**: `log_io.py` — JSONL append/read with `threading.Lock` (REQ-22a AC — concurrent-write safety).
  - Test: N threads appending concurrently produce N valid, non-interleaved JSON lines.
- **T-14**: `extraction/runner.py` — refill-slot `ThreadPoolExecutor` orchestration (design.md §3, REQ-22a): pulls pending/stale conversations from ledger, dispatches to workers, writes results, updates ledger status.
  - Test (mocked vLLM client): a batch of N fixture conversations processes with `--concurrency` respected (never more than N in flight), one failing conversation doesn't block others, ledger ends in correct per-conversation states.
- **T-15**: `chat-insights extract` CLI command wiring T-7/T-8..T-14 together, with `--limit`, `--force`, `--concurrency` flags (REQ-21, REQ-22a AC).
  - **Real-data dry run**: `extract --limit 5` against actual `conversations.json`, inspect `extraction_log.jsonl` by hand against `FOR REVIEW.md`'s known findings for those same conversations (design.md §9) before proceeding to Phase 4.

## Phase 4 — Audit (Stage 2)

- **T-16**: `audit/sampler.py` — stratified sampling (design.md §4): weighted toward low-confidence + exclusion-producing conversations, plus random control. Satisfies REQ-11.
  - Test: given a fixture extraction_log with known confidence/exclusion distribution, sampler's output is weighted as specified and reproducible given a seed.
- **T-17**: `audit/runner.py` — surfaces sampled items with their cited source span (bounded read, REQ-12) for Claude to review; `audit record <id> pass|fail --reason` persists verdicts to `audit_samples` (REQ-11 AC).
- **T-18**: Batch verdict logic — pass-rate thresholds from config → accept/targeted-re-extract/escalate (REQ-13).
  - Test: fixture verdict sets at 95%, 80%, 50% pass rates each produce the documented outcome.
- **T-19**: FOR REVIEW.md cross-check helper — for conversations the audit batch covers that also appear in `FOR REVIEW.md`, surface both side by side for comparison (REQ-23, design.md §4).
- **T-20**: `chat-insights audit` CLI wiring.
  - **Real-data run**: audit the Phase 3 dry-run batch, confirm the workflow surfaces sampled items correctly and verdicts persist, before proceeding to Phase 5.

## Phase 5 — Vault filing (Stage 3)

- **T-21**: `filing/dedup.py` — search existing vault notes for topical overlap (REQ-15).
  - Test: fixture vault with a known note on "topic X" + a candidate insight on "topic X" → dedup check flags overlap.
- **T-22**: `filing/grouping.py` — cluster insights by topic into candidate destination notes (design.md §5).
- **T-23**: `templates/insight-template.md` (REQ-17) — create the file per design.md §7.
- **T-24**: Add `insight` tag to `Claude/README.md` and `Claude/CLAUDE.md` tag tables (REQ-19). This is the first task that touches the real vault — do it as a standalone, reviewable, small edit before any note-writing task.
- **T-25**: `filing/render.py` — conversation → HTML with per-message anchors (REQ-18, design.md §6), only for conversations with ≥1 filed insight.
  - Test: fixture conversation renders; anchor ids match `message_uuid-content_index` pairs; opening the anchor lands on the right block (structural check, not visual).
- **T-26**: `filing/vault_writer.py` — frontmatter + template rendering + citation/render-link construction (REQ-17, REQ-18).
- **T-27**: INDEX.md / STATUS.md updaters (REQ-20).
  - Test: fixture INDEX.md gets exactly one new row per net-new note; an append/merge action updates an existing row instead of adding one.
- **T-28**: `chat-insights file --dry-run` — full pipeline, no writes, shows proposed destinations + content for review (REQ-14 AC).
  - **User review checkpoint**: run `--dry-run` on the Phase 3/4 batch, present output to user for approval.
- **T-29**: `chat-insights file` (real writes) — only after T-28's batch is explicitly approved (REQ-14 AC). Marks ledger `filed`, writes `filing_log`.

## Phase 6 — Full run

- **T-30**: `chat-insights status` — ledger summary command (REQ-10 AC, REQ-21).
- **T-31**: `chat-insights render <uuid>` — on-demand single-conversation render (design.md §6).
- **T-32**: `chat-insights ledger show <uuid>` — debug view of one conversation's full state.
- **T-33**: Full run across all 706 conversations: `extract` (no `--limit`) → `audit` → review/approve → `file`. Target end-state per design.md §9: all conversations in `filed` or `skipped`, zero in `error`.

## Out of scope (tracked, not built here)

- v1.1: `sources/claude_code.py` for `~/.claude/projects/*/*.jsonl` (REQ-2's reserved `source_type` slot).
- Any non-CLI UI.
