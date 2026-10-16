"""Stage 3 orchestration (design.md section 5, REQ-14/15/16/17/18/20).

Reads only extraction_log.jsonl rows for audited_pass conversations --
never re-opens conversations.json except via render.py's bounded,
per-conversation render step (REQ-12).

Destination resolution is NOT a coded rule table. An earlier version of
this file hardcoded keyword->folder rules, which is exactly the same
mistake Qwen made guessing paths it never verified: it broke on the very
first batch (missed 4 of 5 wasabi insights until the keyword list was
hand-patched), and every future new topic would hit the same wall. Real
vault filing requires actually reading folder contents and reasoning
about fit -- something Claude can do directly and a keyword table cannot.
So: plan_filing() only gathers data (dedup matches, duplicate groups);
destination decisions are made by Claude reading `chat-insights file
prepare` output and the real vault, then recorded via `chat-insights file
decide`; execute_filing() only ever applies already-recorded decisions.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from chat_insights.config import Config
from chat_insights.filing.dedup import find_duplicate_candidates, find_vault_match_candidates
from chat_insights.filing.index_update import add_index_row, update_status_line
from chat_insights.filing.filed_pages import write_filed_pages
from chat_insights.filing.one_liners import file_one_liners, is_one_liner
from chat_insights.filing.render import render_and_save
from chat_insights.filing.vault_writer import (
    render_legacy_note_content,
    render_note_content,
    write_note,
)
from chat_insights.ingest import load_conversation_by_uuid
from chat_insights.ledger import STATUS_AUDITED_PASS, STATUS_FILED, Ledger
from chat_insights.log_io import append_jsonl, read_jsonl

VAULT_ROOT = Path("/home/haidij/Personal/Obsidian")
INSIGHTS_SUBFOLDER = "Chat Insights"


@dataclass
class VaultMatchInfo:
    file_path: str
    prefilter_score: float
    matched_heading: str | None
    file_excerpt: str


@dataclass
class DuplicateCandidateInfo:
    other_insight_id: str
    other_statement: str
    prefilter_score: float


@dataclass
class FilingCandidate:
    """One insight awaiting a destination decision, with pre-filtered (not
    decided) candidate data for duplicate-checking and vault-matching.
    Neither destination nor duplicate/match status is computed here --
    those are reasoning tasks for whoever runs `file prepare` (normally
    Claude, reading this alongside the actual statements/excerpts and the
    real vault), not something this dataclass or any code decides."""

    insight_id: str
    conversation_uuid: str
    conversation_name: str
    statement: str
    topic_tags: list[str]
    insight_kind: str | None = None
    question: str | None = None
    why_it_matters: str | None = None
    duplicate_candidates: list[DuplicateCandidateInfo] = field(default_factory=list)
    vault_match_candidates: list[VaultMatchInfo] = field(default_factory=list)


def _load_audited_pass_insights(cfg: Config, ledger: Ledger) -> list[dict]:
    cur = ledger._conn.cursor()
    cur.execute(
        "SELECT conversation_uuid FROM conversation_state WHERE status = ?",
        (STATUS_AUDITED_PASS,),
    )
    ok_uuids = {r["conversation_uuid"] for r in cur.fetchall()}
    # An insight that failed review is never filed, whatever its
    # conversation's status (see audit finish --drop-failed).
    cur.execute("SELECT item_id FROM audit_samples WHERE verdict = 'fail'")
    rejected = {r["item_id"] for r in cur.fetchall()}

    insights = [
        row
        for row in read_jsonl(cfg.extraction_log_path)
        if row["kind"] == "insight"
        and row["conversation_uuid"] in ok_uuids
        and row["insight_id"] not in rejected
    ]
    return insights


def gather_filing_candidates(cfg: Config, ledger: Ledger) -> list[FilingCandidate]:
    """Data-gathering only: cheap pre-filters for possible duplicates
    (within this batch) and possible existing-vault matches. Neither is a
    decision -- both are candidates for the reasoning step to judge. See
    module docstring and dedup.py's docstring for why this isn't a
    similarity-threshold decision."""
    insights = [i for i in _load_audited_pass_insights(cfg, ledger) if not is_one_liner(i)]
    insights_by_id = {i["insight_id"]: i for i in insights}

    dup_candidates = find_duplicate_candidates(insights)
    dup_map: dict[str, list[DuplicateCandidateInfo]] = {}
    for dc in dup_candidates:
        id_a, id_b = dc.insight_ids
        dup_map.setdefault(id_a, []).append(
            DuplicateCandidateInfo(id_b, insights_by_id[id_b]["statement"], dc.prefilter_score)
        )
        dup_map.setdefault(id_b, []).append(
            DuplicateCandidateInfo(id_a, insights_by_id[id_a]["statement"], dc.prefilter_score)
        )

    candidates = []
    for insight in insights:
        vault_matches_raw = find_vault_match_candidates(VAULT_ROOT, insight["statement"])
        candidates.append(
            FilingCandidate(
                insight_id=insight["insight_id"],
                conversation_uuid=insight["conversation_uuid"],
                conversation_name=insight["conversation_name"],
                statement=insight["statement"],
                topic_tags=insight.get("topic_tags", []),
                insight_kind=insight.get("insight_kind"),
                question=insight.get("question"),
                why_it_matters=insight.get("why_it_matters"),
                duplicate_candidates=dup_map.get(insight["insight_id"], []),
                vault_match_candidates=[
                    VaultMatchInfo(m.file_path, m.prefilter_score, m.matched_heading, m.file_excerpt)
                    for m in vault_matches_raw[:5]
                ],
            )
        )
    return candidates


@dataclass
class FilingDecision:
    """Recorded once a destination has actually been reasoned about
    (normally by Claude, reading gather_filing_candidates' output plus
    the live vault tree) -- persisted so it's an auditable artifact, not
    ephemeral chat output, and so execute_filing never has to guess."""

    insight_id: str
    destination: str  # vault-relative folder, no filename
    frontmatter_style: str  # "legacy" | "claude"
    reasoning: str
    action: str = "create"  # "create" | "skip_duplicate" | "merge_into_existing" | "archive"
    merge_target: str | None = None  # vault-relative existing file path, if action == merge_into_existing


def record_decision(cfg: Config, decision: FilingDecision) -> None:
    append_jsonl(cfg.data_dir / "filing_decisions.jsonl", {**decision.__dict__, "decided_at": datetime.now(timezone.utc).isoformat()})


def load_decisions(cfg: Config) -> dict[str, FilingDecision]:
    path = cfg.data_dir / "filing_decisions.jsonl"
    decisions: dict[str, FilingDecision] = {}
    for row in read_jsonl(path):
        decisions[row["insight_id"]] = FilingDecision(
            insight_id=row["insight_id"],
            destination=row["destination"],
            frontmatter_style=row["frontmatter_style"],
            reasoning=row["reasoning"],
            action=row.get("action", "create"),
            merge_target=row.get("merge_target"),
        )
    return decisions


def archived_ids(decisions: dict[str, FilingDecision]) -> frozenset[str]:
    """Insights decided as not worth a note; they go to the archive page."""
    return frozenset(i for i, d in decisions.items() if d.action == "archive")


def _group_key(decision: FilingDecision, conversation_uuid: str) -> tuple:
    """Insights bound for the same destination AND the same source
    conversation are combined into one note (matching the vault's own
    pattern of one file per topic, e.g. Wisteria.md, rather than one file
    per extracted fact)."""
    return (decision.destination, conversation_uuid)


def execute_filing(cfg: Config, ledger: Ledger) -> list[str]:
    """REQ-14: only ever called after decisions have been recorded via
    record_decision AND the resulting plan has been reviewed/approved
    (the CLI's --dry-run shows exactly what would be written). Applies
    decisions only -- makes no destination choices of its own."""
    all_insights = _load_audited_pass_insights(cfg, ledger)
    insights = {i["insight_id"]: i for i in all_insights if not is_one_liner(i)}
    decisions = load_decisions(cfg)
    archived = archived_ids(decisions)
    written = []

    # One-liners (and archived insights) first: they need audited_pass
    # status, which the grouped notes below flip to filed.
    one_liners = file_one_liners(cfg, ledger, VAULT_ROOT, all_insights, archived)
    written.extend(one_liners)
    if one_liners:
        for conversation_uuid in {i["conversation_uuid"] for items in one_liners.values() for i in items}:
            if all(
                is_one_liner(i) or i["insight_id"] in archived
                for i in all_insights
                if i["conversation_uuid"] == conversation_uuid
            ):
                ledger.set_status(conversation_uuid, STATUS_FILED)

    create_decisions = [
        d for insight_id, d in decisions.items() if d.action == "create" and insight_id in insights
    ]
    groups: dict[tuple, list[FilingDecision]] = {}
    for decision in create_decisions:
        conversation_uuid = insights[decision.insight_id]["conversation_uuid"]
        groups.setdefault(_group_key(decision, conversation_uuid), []).append(decision)

    for (destination, conversation_uuid), group_decisions in groups.items():
        group_insights = [insights[d.insight_id] for d in group_decisions]

        convo = load_conversation_by_uuid(cfg, conversation_uuid)
        if convo is not None:
            render_and_save(cfg, convo)

        conversation_name = group_insights[0]["conversation_name"]
        frontmatter_style = group_decisions[0].frontmatter_style

        if len(group_insights) > 1 or frontmatter_style == "legacy":
            content = render_legacy_note_content(cfg, conversation_name, group_insights)
        else:
            content = render_note_content(cfg, group_insights[0])

        slug = conversation_name[:60].lower().replace(" ", "-").replace("/", "-")
        slug = "".join(c for c in slug if c.isalnum() or c == "-")
        # Busy folders keep their chat-insight notes in a "Chat Insights"
        # subfolder; file into it when it exists.
        destination = destination.rstrip("/")
        if (VAULT_ROOT / destination / INSIGHTS_SUBFOLDER).is_dir():
            destination = f"{destination}/{INSIGHTS_SUBFOLDER}"
        relative_path = f"{destination}/{slug}.md"
        # Two conversations can share a title ("Unclear conversation start");
        # disambiguate rather than let write_note refuse midway through a run.
        if (VAULT_ROOT / relative_path).exists():
            relative_path = f"{destination}/{slug}-{conversation_uuid[:6]}.md"

        write_note(VAULT_ROOT, relative_path, content)
        summary = (
            group_insights[0]["statement"][:80]
            if len(group_insights) == 1
            else f"{conversation_name} ({len(group_insights)} insights)"
        )
        add_index_row(relative_path, summary, ["insight"])

        for decision in group_decisions:
            ledger.record_filing(
                insight_id=decision.insight_id,
                vault_path=relative_path,
                action="created",
                filed_at=datetime.now(timezone.utc).isoformat(),
            )
        ledger.set_status(conversation_uuid, STATUS_FILED)
        written.append(relative_path)

    if written:
        update_status_line(f"{len(written)} note(s) filed from chat history synthesis")
        write_filed_pages(ledger, VAULT_ROOT)

    return written
