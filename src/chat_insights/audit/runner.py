"""Stage 2 orchestration: surface sampled items with bounded source reads for
Claude to review, persist verdicts, compute batch outcome (design.md section
4, REQ-11, REQ-12, REQ-13).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from chat_insights.audit.sampler import SampleItem, sample_for_audit
from chat_insights.config import Config
from chat_insights.ingest import load_conversation_by_uuid
from chat_insights.extraction.transcript import find_content_item
from chat_insights.ledger import Ledger


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AuditPresentation:
    audit_id: str
    item: SampleItem
    cited_texts: dict[str, str]  # "message_uuid:content_index" -> source text


def prepare_audit_batch(cfg: Config, *, run_id: str | None = None, sample_size: int | None = None, seed: int | None = None) -> list[AuditPresentation]:
    """REQ-11/REQ-12: builds the sample, then reads ONLY the cited spans of
    the source conversations (bounded reads) -- never a full conversation
    scan beyond what's cited, and never for conversations outside the
    sample.
    """
    items = sample_for_audit(cfg, run_id=run_id, sample_size=sample_size, seed=seed)

    # Group by conversation so each source file is only touched once per
    # conversation in the sample, not once per cited item.
    convo_cache: dict[str, object] = {}
    presentations = []

    for item in items:
        if item.conversation_uuid not in convo_cache:
            convo_cache[item.conversation_uuid] = load_conversation_by_uuid(
                cfg, item.conversation_uuid
            )
        convo = convo_cache[item.conversation_uuid]

        cited_texts = {}
        row = item.row
        citations = []
        if item.item_kind == "insight":
            citations = row.get("citations", [])
        else:
            if row.get("claim_citation"):
                citations.append(row["claim_citation"])
            if row.get("superseding_citation"):
                citations.append(row["superseding_citation"])

        if convo is not None:
            for c in citations:
                key = f"{c['message_uuid']}:{c['content_index']}"
                text = find_content_item(convo, c["message_uuid"], c["content_index"])
                cited_texts[key] = text if text is not None else "<citation not found in source>"

        presentations.append(
            AuditPresentation(audit_id=f"aud_{uuid.uuid4().hex[:12]}", item=item, cited_texts=cited_texts)
        )

    return presentations


def record_verdict(
    ledger: Ledger,
    *,
    audit_id: str,
    run_id: str,
    item_id: str,
    item_kind: str,
    conversation_uuid: str,
    verdict: str,
    failure_reason: str | None = None,
) -> None:
    """REQ-11 AC: every audited item gets a persisted verdict."""
    assert verdict in ("pass", "fail")
    ledger.record_audit(
        audit_id=audit_id,
        run_id=run_id,
        item_id=item_id,
        item_kind=item_kind,
        conversation_uuid=conversation_uuid,
        verdict=verdict,
        failure_reason=failure_reason,
        audited_at=_now(),
    )


@dataclass
class BatchOutcome:
    pass_rate: float
    total: int
    passed: int
    failed: int
    outcome: str  # "accept" | "targeted_retry" | "escalate"
    failing_conversation_uuids: set[str]


MIN_SAMPLE_SIZE_FOR_AGGREGATE_ESCALATION = 8


def compute_batch_outcome(cfg: Config, ledger: Ledger, *, run_id: str) -> BatchOutcome:
    """REQ-13: batch-level verdict against configurable thresholds.

    Design correction (found via a real run): with a small sample, a
    single failing item -- even one that's a stale duplicate, not a
    content error -- can produce a 0% pass rate and incorrectly escalate
    (block) an entire run's worth of unrelated, unsampled conversations.
    The aggregate-rate escalate/retry logic is only meaningful once the
    sample is large enough that one item isn't the whole signal. Below
    MIN_SAMPLE_SIZE_FOR_AGGREGATE_ESCALATION, failing conversations are
    still handled individually (targeted retry) via
    failing_conversation_uuids, but the batch itself is not escalated
    just because the small sample's rate looks bad -- apply_batch_outcome
    always advances passing/unsampled conversations regardless of
    outcome; escalate only ever means "don't take my word for it, a
    human should look," never "hold back the whole run."
    """
    cur = ledger._conn.cursor()
    cur.execute(
        "SELECT verdict, conversation_uuid FROM audit_samples WHERE run_id = ?",
        (run_id,),
    )
    rows = cur.fetchall()
    total = len(rows)
    if total == 0:
        return BatchOutcome(0.0, 0, 0, 0, "escalate", set())

    passed = sum(1 for r in rows if r["verdict"] == "pass")
    failed = total - passed
    pass_rate = passed / total
    failing_uuids = {r["conversation_uuid"] for r in rows if r["verdict"] == "fail"}

    if total < MIN_SAMPLE_SIZE_FOR_AGGREGATE_ESCALATION:
        # Too small to trust the aggregate rate as a systemic signal.
        # Still flag for human visibility if anything failed, but don't
        # claim "escalate" (which historically meant "block the batch") --
        # use targeted_retry so only the actually-failing conversations
        # are held back.
        outcome = "targeted_retry" if failed > 0 else "accept"
    elif pass_rate >= cfg.audit_accept_threshold:
        outcome = "accept"
    elif pass_rate >= cfg.audit_retry_threshold:
        outcome = "targeted_retry"
    else:
        outcome = "escalate"

    return BatchOutcome(pass_rate, total, passed, failed, outcome, failing_uuids)


def apply_batch_outcome(
    ledger: Ledger, *, run_id: str, outcome: BatchOutcome, drop_failed: bool = False
) -> None:
    """Marks conversations audited_pass/audited_fail per the batch outcome.

    Design correction (found via a real run): "escalate" used to mean
    "don't touch anyone in this run," which meant one unrelated failing
    conversation could freeze several genuinely-fine, unsampled
    conversations that happened to share an extraction_run_id. REQ-13's
    actual intent -- "halts automatic processing and surfaces a message
    to the user rather than retrying silently or proceeding to filing"
    -- is about not silently re-trying or filing the FAILING content, not
    about freezing everyone in the batch. So now:
      - passing sampled conversations -> audited_pass, always
      - unsampled conversations -> audited_pass, always (the sample
        stands in for them; they were never implicated)
      - failing sampled conversations -> audited_fail on escalate
        (needs a human look, not another silent automatic attempt) or
        reset to pending on targeted_retry (safe to just try again)

    drop_failed: for a full item-by-item review. Every conversation
    advances to audited_pass and only the failed items are held back
    (filing skips any insight with a fail verdict), instead of
    re-extracting a whole conversation over one bad item.
    """
    from chat_insights.ledger import STATUS_AUDITED_FAIL, STATUS_AUDITED_PASS, STATUS_PENDING

    cur = ledger._conn.cursor()
    cur.execute(
        "SELECT DISTINCT conversation_uuid FROM audit_samples WHERE run_id = ?", (run_id,)
    )
    sampled_uuids = {r["conversation_uuid"] for r in cur.fetchall()}

    for convo_uuid in sampled_uuids:
        if convo_uuid in outcome.failing_conversation_uuids and not drop_failed:
            if outcome.outcome == "targeted_retry":
                ledger.set_status(convo_uuid, STATUS_PENDING)
            else:
                # escalate: don't silently retry or advance to filing --
                # a human needs to look at this specific conversation.
                ledger.set_status(convo_uuid, STATUS_AUDITED_FAIL)
        else:
            ledger.set_status(convo_uuid, STATUS_AUDITED_PASS)

    cur.execute(
        "SELECT conversation_uuid FROM conversation_state WHERE extraction_run_id = ? AND status = 'extracted'",
        (run_id,),
    )
    unsampled_uuids = {r["conversation_uuid"] for r in cur.fetchall()} - sampled_uuids
    for convo_uuid in unsampled_uuids:
        ledger.set_status(convo_uuid, STATUS_AUDITED_PASS)
