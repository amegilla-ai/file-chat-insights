"""Parse Claude.ai design_chats exports (REQ-1).

Schema confirmed by direct inspection of the one real file present:
{uuid, title, project: {uuid, name}, created_at, updated_at,
 messages: [{uuid, role, content: {role, content, attachments, pill,
                                    authorAccountUuid, authorName, id,
                                    timestamp}, created_at}]}

Distinct from claude_ai.py's schema: content is a single string per message
(not a list of typed content blocks), and the per-item timestamp lives at
content.timestamp rather than top-level start/stop_timestamp. Normalized
into the same common.Conversation shape with exactly one ContentItem per
message so content_index remains meaningful across both sources.

This is the only source that carries a Project link (REQ-1 AC) -- the
regular claude_ai.py conversations have no project field at all (REQ-1a).
"""

import json
import logging
from pathlib import Path
from typing import Iterator

from chat_insights.sources.common import Conversation, ContentItem, Message

logger = logging.getLogger(__name__)

SOURCE_TYPE = "claude_ai_design_chat"


def parse_dir(dir_path: str) -> Iterator[Conversation]:
    d = Path(dir_path)
    if not d.exists():
        logger.warning("design_chats directory not found: %s", dir_path)
        return

    for f in sorted(d.glob("*.json")):
        try:
            with f.open("r", encoding="utf-8") as fh:
                entry = json.load(fh)
            yield _parse_conversation(entry, source_file=str(f))
        except Exception:
            logger.exception("Failed to parse design chat %s; skipping", f)
            continue


def _parse_conversation(entry: dict, *, source_file: str) -> Conversation:
    messages = []
    for msg in entry.get("messages", []):
        content = msg.get("content") or {}
        text = content.get("content") or ""
        timestamp = content.get("timestamp")
        messages.append(
            Message(
                message_uuid=msg["uuid"],
                sender="human" if msg.get("role") == "user" else msg.get("role", "unknown"),
                created_at=msg.get("created_at"),
                content_items=[
                    ContentItem(text=text, start_timestamp=timestamp, stop_timestamp=timestamp)
                ],
            )
        )

    project = entry.get("project") or {}

    return Conversation(
        conversation_uuid=entry["uuid"],
        conversation_name=entry.get("title") or "(untitled)",
        source_type=SOURCE_TYPE,
        source_file=source_file,
        created_at=entry.get("created_at"),
        updated_at=entry.get("updated_at"),
        messages=messages,
        project_uuid=project.get("uuid"),
        project_name=project.get("name"),
    )
