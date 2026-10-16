"""Stage 1 orchestration: refill-slot ThreadPoolExecutor over pending
conversations (design.md section 3, REQ-22a).

Pattern taken directly from this user's poster-train/pipeline/generate_descriptions.py:
submit `concurrency` futures up front, wait for the first to complete, refill
immediately -- keeps in-flight requests to vLLM bounded to exactly
`concurrency` rather than submitting everything at once (706 conversations
submitted simultaneously would create excessive backlog against the server).
"""

import logging
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone

from chat_insights.config import Config
from chat_insights.extraction.client import ExtractionCallError, call_extraction, call_quote_repair
from chat_insights.extraction.prompt import SYSTEM_PROMPT, build_user_prompt
from chat_insights.extraction.schema import RawInsight
from chat_insights.extraction.transcript import render_transcript
from chat_insights.extraction.validation import ValidationFailure, validate_extraction_result, validate_insight
from chat_insights.ingest import ingest
from chat_insights.ledger import STATUS_ERROR, STATUS_EXTRACTED, STATUS_EXTRACTING, Ledger
from chat_insights.log_io import append_jsonl
from chat_insights.sources import chatgpt, claude_ai, claude_ai_design
from chat_insights.sources.common import Conversation

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_all_conversations_by_uuid(cfg: Config) -> dict[str, Conversation]:
    """Single pass over all sources, indexed by uuid, so the runner doesn't
    re-scan the source files once per conversation."""
    result: dict[str, Conversation] = {}
    for path in cfg.conversations_json_paths:
        for convo in claude_ai.parse_file(path):
            result[convo.conversation_uuid] = convo
    for convo in claude_ai_design.parse_dir(cfg.design_chats_dir):
        result[convo.conversation_uuid] = convo
    for path in chatgpt.find_export_files(cfg.chatgpt_export_dir):
        for convo in chatgpt.parse_file(path):
            result[convo.conversation_uuid] = convo
    return result


QUOTE_REPAIR_ATTEMPTS = 2


def _fit_quote(quote: str) -> str:
    """Cut an over-long quote to the 300-char limit at a word boundary. A
    prefix of a verbatim span is still verbatim."""
    if len(quote) <= 300:
        return quote
    return quote[:300].rsplit(" ", 1)[0]


def _repair_quotes(cfg: Config, convo: Conversation, validated) -> None:
    """Gives each insight rejected for a bad quote up to QUOTE_REPAIR_ATTEMPTS
    chances to supply an exact one. The new quote goes through the same
    verbatim check as any other, so the guarantee is unchanged; whatever
    still fails stays in validated.failures."""
    still_failed = []
    for failure in validated.failures:
        if failure.item_kind != "insight" or not failure.reason.startswith("quote "):
            still_failed.append(failure)
            continue
        insight = RawInsight.model_validate(failure.item)
        primary = insight.citations[0]
        if not (0 <= primary.msg < len(convo.messages)) or not (
            0 <= primary.content_index < len(convo.messages[primary.msg].content_items)
        ):
            still_failed.append(failure)
            continue
        source = convo.messages[primary.msg].content_items[primary.content_index].text
        repaired = False
        previous = None
        for _ in range(QUOTE_REPAIR_ATTEMPTS):
            try:
                answer = call_quote_repair(
                    cfg, statement=insight.statement, source_text=source, previous_attempt=previous
                )
            except ExtractionCallError as exc:
                logger.warning("Quote repair failed for %s: %s", convo.conversation_uuid, exc)
                break
            previous = answer
            new_quote = _fit_quote(answer)
            outcome = validate_insight(convo, insight.model_copy(update={"quote": new_quote}))
            if not isinstance(outcome, ValidationFailure):
                outcome.quote_repaired = True
                validated.valid_insights.append(outcome)
                repaired = True
                break
        if not repaired:
            still_failed.append(failure)
    validated.failures = still_failed


def _process_one(cfg: Config, ledger: Ledger, run_id: str, convo: Conversation) -> bool:
    """Returns True on success (marked extracted), False on failure (marked
    error). Never raises -- errors are caught and logged so one conversation
    never blocks the pool (REQ-22a AC)."""
    ledger.set_status(convo.conversation_uuid, STATUS_EXTRACTING, timestamp=_now())

    try:
        transcript = render_transcript(convo)
        user_prompt = build_user_prompt(transcript, convo.conversation_name)
        result = call_extraction(cfg, system_prompt=SYSTEM_PROMPT, user_prompt=user_prompt)
    except ExtractionCallError as exc:
        logger.error("Extraction failed for %s: %s", convo.conversation_uuid, exc)
        ledger.set_status(
            convo.conversation_uuid,
            STATUS_ERROR,
            error_detail=str(exc),
            extraction_run_id=run_id,
            timestamp=_now(),
        )
        return False

    validated = validate_extraction_result(convo, result)
    _repair_quotes(cfg, convo, validated)

    for failure in validated.failures:
        append_jsonl(
            cfg.validation_failures_path,
            {
                "conversation_uuid": convo.conversation_uuid,
                "run_id": run_id,
                "item_kind": failure.item_kind,
                "reason": failure.reason,
                "item": failure.item,
                "logged_at": _now(),
            },
        )

    for valid in validated.valid_insights:
        insight = valid.insight
        append_jsonl(
            cfg.extraction_log_path,
            {
                "kind": "insight",
                "insight_id": f"ins_{uuid.uuid4().hex[:12]}",
                "run_id": run_id,
                "conversation_uuid": convo.conversation_uuid,
                "conversation_name": convo.conversation_name,
                "source_type": convo.source_type,
                "project": (
                    {"uuid": convo.project_uuid, "name": convo.project_name}
                    if convo.project_uuid
                    else None
                ),
                "insight_kind": insight.kind,
                "question": insight.question,
                "statement": insight.statement,
                "why_it_matters": insight.why_it_matters,
                "quote": insight.quote,
                "confidence": insight.confidence,
                "citations": [c.model_dump() for c in valid.citations],
                "reanchored": valid.reanchored,
                "quote_repaired": valid.quote_repaired,
                "reconciled": insight.reconciled,
                "topic_tags": insight.topic_tags,
                "extracted_at": _now(),
            },
        )

    for valid in validated.valid_exclusions:
        exclusion = valid.exclusion
        append_jsonl(
            cfg.extraction_log_path,
            {
                "kind": "exclusion",
                "exclusion_id": f"exc_{uuid.uuid4().hex[:12]}",
                "run_id": run_id,
                "conversation_uuid": convo.conversation_uuid,
                "conversation_name": convo.conversation_name,
                "claim": exclusion.claim,
                "claim_citation": valid.claim_citation.model_dump(),
                "reason": exclusion.reason,
                "superseding_citation": valid.superseding_citation.model_dump(),
                "superseding_summary": exclusion.superseding_summary,
                "extracted_at": _now(),
            },
        )

    # If everything the model proposed failed validation, don't claim success --
    # this still counts as extracted (possibly zero insights is a valid, common
    # outcome per REQ-6) as long as the *call* itself succeeded.
    ledger.set_status(
        convo.conversation_uuid, STATUS_EXTRACTED, extraction_run_id=run_id, timestamp=_now()
    )
    return True


def _archive_logs_for_force(cfg: Config) -> None:
    """Move the previous run's logs aside (never delete them) so a forced
    re-extraction does not mix old-prompt rows with new ones."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    for path in (cfg.extraction_log_path, cfg.validation_failures_path):
        if path.exists():
            archived = path.with_name(f"{path.stem}.pre-force-{stamp}{path.suffix}")
            path.rename(archived)
            logger.info("--force: archived %s -> %s", path.name, archived.name)


def run_extraction(cfg: Config, ledger: Ledger, *, limit: int | None = None, force: bool = False) -> dict:
    """Top-level entry point for `chat-insights extract`.

    Runs ingest first (REQ-9), then dispatches pending conversations to a
    refill-slot ThreadPoolExecutor bounded by cfg.concurrency (REQ-22a).
    """
    if force:
        _archive_logs_for_force(cfg)
        reset = ledger.reset_for_reprocessing()
        logger.info("--force: %d conversation(s) reset to pending", reset)

    ingest_report = ingest(cfg, ledger)
    logger.info(
        "Ingest: %d seen, %d new, %d changed, %d unchanged",
        ingest_report.total_seen,
        ingest_report.new,
        ingest_report.changed,
        ingest_report.unchanged,
    )

    pending_rows = ledger.select_pending(limit=limit)
    if not pending_rows:
        logger.info("No pending conversations to extract.")
        return {"attempted": 0, "succeeded": 0}

    all_convos = _load_all_conversations_by_uuid(cfg)

    run_id = f"run_{uuid.uuid4().hex[:12]}"
    ledger.start_run(
        run_id,
        started_at=_now(),
        model_id=cfg.model_id,
        prompt_version=cfg.prompt_version,
        concurrency=cfg.concurrency,
    )

    to_process = []
    for row in pending_rows:
        convo = all_convos.get(row["conversation_uuid"])
        if convo is None:
            logger.warning(
                "Conversation %s is in the ledger but not found in any source file; skipping.",
                row["conversation_uuid"],
            )
            continue
        to_process.append(convo)

    attempted = 0
    succeeded = 0

    with ThreadPoolExecutor(max_workers=cfg.concurrency) as executor:
        pending_iter = iter(to_process)
        in_flight = {}

        def submit_next():
            try:
                convo = next(pending_iter)
            except StopIteration:
                return False
            fut = executor.submit(_process_one, cfg, ledger, run_id, convo)
            in_flight[fut] = convo
            return True

        for _ in range(cfg.concurrency):
            if not submit_next():
                break

        while in_flight:
            done, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
            for fut in done:
                convo = in_flight.pop(fut)
                attempted += 1
                try:
                    if fut.result():
                        succeeded += 1
                except Exception:
                    logger.exception("Unhandled error processing %s", convo.conversation_uuid)
                submit_next()

    ledger.finish_run(run_id, finished_at=_now(), attempted=attempted, succeeded=succeeded)
    logger.info("Extraction run %s: %d attempted, %d succeeded", run_id, attempted, succeeded)
    return {"run_id": run_id, "attempted": attempted, "succeeded": succeeded}
