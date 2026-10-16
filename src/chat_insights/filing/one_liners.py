"""Technical-note and general-knowledge insights are filed as one-liners on
two shared pages rather than one note each: they are quick-reference
("question -- answer -- why it matters"), and need no per-insight
destination decision.
"""

from datetime import datetime, timezone
from pathlib import Path

from chat_insights.config import Config
from chat_insights.filing.render import render_and_save, render_link
from chat_insights.filing.vault_writer import write_note
from chat_insights.ingest import load_conversation_by_uuid
from chat_insights.ledger import Ledger


def _header(title: str, blurb: str) -> str:
    """Same simple frontmatter as the vault's other notes outside Claude/
    (see vault_writer.render_legacy_note_content)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return f"""---
title: {title}
updated: {now}
created: {now}
---

{blurb} Newest at the bottom.
"""


# insight_kind -> (vault-relative page, header used when the page is created)
ONE_LINER_PAGES = {
    "technical_note": (
        "AI-ML/Technical Insights.md",
        _header("Technical Insights", "Technical one-liners from Claude chat history, each with why it matters."),
    ),
    "general_knowledge": (
        "Haidi-Brain/7 ME General Knowledge/General Knowledge.md",
        _header("General Knowledge", "Answers to curiosity questions from Claude chat history."),
    ),
}


# Insights judged not worth their own note or a place on the pages above
# (a `file decide --action archive` decision) are kept here as one-liners,
# so nothing reviewed-and-passed is silently dropped.
ARCHIVE_PAGE = (
    "Chat Insights - Archive.md",
    _header("Chat Insights - Archive", "Lower-value insights from chat history, kept for search rather than filed as notes."),
)


def is_one_liner(insight: dict) -> bool:
    return insight.get("insight_kind") in ONE_LINER_PAGES


def one_liner_page(insight: dict, archived: frozenset[str] = frozenset()) -> str:
    if insight["insight_id"] in archived:
        return ARCHIVE_PAGE[0]
    return ONE_LINER_PAGES[insight["insight_kind"]][0]


def format_one_liner(cfg: Config, insight: dict) -> str:
    c = insight["citations"][0]
    link = render_link(cfg, insight["conversation_uuid"], c["message_uuid"], c["content_index"])
    text = insight["statement"].strip()
    if insight.get("question"):
        text = f"**{insight['question'].strip()}** {text}"
    if insight.get("why_it_matters"):
        text = f"{text} — *{insight['why_it_matters'].strip()}*"
    return f"- {text} ([{insight['conversation_name']}]({link})) <!-- {insight['insight_id']} -->"


def pending_one_liners(
    vault_root: Path, insights: list[dict], archived: frozenset[str] = frozenset()
) -> dict[str, list[dict]]:
    """One-liners (and archived insights of any kind) not already on their
    page (matched by insight-id marker), grouped by page."""
    existing: dict[str, str] = {}
    pending: dict[str, list[dict]] = {}
    for i in insights:
        if not is_one_liner(i) and i["insight_id"] not in archived:
            continue
        page = one_liner_page(i, archived)
        if page not in existing:
            path = vault_root / page
            existing[page] = path.read_text(encoding="utf-8") if path.exists() else ""
        if f"<!-- {i['insight_id']} -->" not in existing[page]:
            pending.setdefault(page, []).append(i)
    return pending


def file_one_liners(
    cfg: Config, ledger: Ledger, vault_root: Path, insights: list[dict], archived: frozenset[str] = frozenset()
) -> dict[str, list[dict]]:
    """Appends pending one-liners to their pages; returns those filed, by page."""
    pending = pending_one_liners(vault_root, insights, archived)
    if not pending:
        return {}

    for conversation_uuid in {i["conversation_uuid"] for items in pending.values() for i in items}:
        convo = load_conversation_by_uuid(cfg, conversation_uuid)
        if convo is not None:
            render_and_save(cfg, convo)

    headers = dict([*ONE_LINER_PAGES.values(), ARCHIVE_PAGE])
    filed_at = datetime.now(timezone.utc).isoformat()
    for page, items in pending.items():
        lines = "\n".join(format_one_liner(cfg, i) for i in items)
        path = vault_root / page
        if path.exists():
            # append_to_note prefixes a blank line; keep the list contiguous.
            text = path.read_text(encoding="utf-8").rstrip("\n")
            path.write_text(f"{text}\n{lines}\n", encoding="utf-8")
        else:
            write_note(vault_root, page, f"{headers[page]}\n{lines}\n")
        for i in items:
            ledger.record_filing(insight_id=i["insight_id"], vault_path=page, action="created", filed_at=filed_at)
    return pending
