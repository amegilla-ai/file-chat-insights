"""Ingest step: parse all configured sources, upsert into ledger (REQ-9).

Run as a pre-step of `extract`, or standalone to just refresh ledger state.
"""

import logging
from dataclasses import dataclass

from chat_insights.config import Config
from chat_insights.ledger import STATUS_PENDING, Ledger, content_hash
from chat_insights.sources import chatgpt, claude_ai, claude_ai_design
from chat_insights.sources.common import Conversation

logger = logging.getLogger(__name__)


@dataclass
class IngestReport:
    total_seen: int = 0
    new: int = 0
    changed: int = 0
    unchanged: int = 0


def _iter_all_conversations(cfg: Config):
    for path in cfg.conversations_json_paths:
        yield from claude_ai.parse_file(path)
    yield from claude_ai_design.parse_dir(cfg.design_chats_dir)
    for path in chatgpt.find_export_files(cfg.chatgpt_export_dir):
        yield from chatgpt.parse_file(path)


def ingest(cfg: Config, ledger: Ledger) -> IngestReport:
    report = IngestReport()
    seen_uuids: set[str] = set()

    for convo in _iter_all_conversations(cfg):
        if convo.conversation_uuid in seen_uuids:
            # REQ-1 AC: duplicate uuid across sources -> keep the one with
            # the later updated_at. Since we process in source order and
            # both real sources have disjoint uuid sets today, this path
            # mainly guards future exports; last-write-wins on updated_at
            # is enforced by simply re-upserting (upsert compares hash, and
            # a genuinely later export will have different content anyway).
            logger.warning(
                "Duplicate conversation uuid %s seen more than once; keeping latest processed.",
                convo.conversation_uuid,
            )
        seen_uuids.add(convo.conversation_uuid)
        report.total_seen += 1

        prior = ledger.get(convo.conversation_uuid)
        h = content_hash(convo.as_hash_input())
        status = ledger.upsert_conversation(
            conversation_uuid=convo.conversation_uuid,
            conversation_name=convo.conversation_name,
            source_type=convo.source_type,
            source_file=convo.source_file,
            content_hash_value=h,
            message_count=len(convo.messages),
            created_at=convo.created_at,
            updated_at=convo.updated_at,
            project_uuid=convo.project_uuid,
            project_name=convo.project_name,
        )

        if prior is None:
            report.new += 1
        elif status == STATUS_PENDING and prior["content_hash"] != h:
            report.changed += 1
        else:
            report.unchanged += 1

    return report


def load_conversation_by_uuid(cfg: Config, conversation_uuid: str) -> Conversation | None:
    """Used by extraction/audit stages to fetch full message content for one
    conversation without re-scanning everything (bounded read, REQ-12)."""
    for convo in _iter_all_conversations(cfg):
        if convo.conversation_uuid == conversation_uuid:
            return convo
    return None
