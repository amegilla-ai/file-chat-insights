"""Parse Claude.ai conversations.json exports (REQ-1, REQ-3a).

Schema confirmed by direct inspection of both real export files:
{uuid, name, summary, created_at, updated_at, account,
 chat_messages: [{uuid, text, content: [{type, text, start_timestamp,
                                          stop_timestamp, citations}],
                   sender, created_at, updated_at, attachments, files,
                   parent_message_uuid}]}
"""

import json
import logging
from pathlib import Path
from typing import Iterator

from chat_insights.sources.common import Conversation, ContentItem, Message

logger = logging.getLogger(__name__)

SOURCE_TYPE = "claude_ai"


def parse_file(path: str) -> Iterator[Conversation]:
    """Yields Conversation objects; a malformed individual conversation is
    logged and skipped rather than aborting the whole file (REQ-1 AC)."""
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        raw = json.load(f)

    if not isinstance(raw, list):
        raise ValueError(f"{path}: expected a JSON array of conversations, got {type(raw)}")

    for entry in raw:
        try:
            yield _parse_conversation(entry, source_file=str(p))
        except Exception:
            logger.exception(
                "Failed to parse conversation %s from %s; skipping",
                entry.get("uuid", "<unknown>"),
                path,
            )
            continue


def _item_text(item: dict) -> str:
    """Text of one content block. Claude often writes its substantive answer
    into an artifact or a created file (a tool_use block with no `text`);
    reading only `text` dropped ~1.6M chars across 64 conversations. One
    ContentItem per block either way, so content_index citations are
    unchanged."""
    if item.get("type") != "tool_use":
        return item.get("text") or ""
    inp = item.get("input") or {}
    name = item.get("name")
    if name == "artifacts":
        label = inp.get("title") or inp.get("id") or "untitled"
        if inp.get("type") == "image/svg+xml":
            return f"[Artifact: {label} (SVG image)]"
        if inp.get("content"):
            return f"[Artifact: {label}]\n{inp['content']}"
        if inp.get("new_str"):
            return f"[Artifact update: {label}]\n{inp['new_str']}"
    if name == "create_file" and inp.get("file_text"):
        label = inp.get("path") or inp.get("description") or "file"
        return f"[File: {label}]\n{inp['file_text']}"
    return ""


def _parse_conversation(entry: dict, *, source_file: str) -> Conversation:
    messages = []
    for msg in entry.get("chat_messages", []):
        content_items = [
            ContentItem(
                text=_item_text(item),
                start_timestamp=item.get("start_timestamp"),
                stop_timestamp=item.get("stop_timestamp"),
            )
            for item in msg.get("content", [])
        ]
        messages.append(
            Message(
                message_uuid=msg["uuid"],
                sender=msg.get("sender", "unknown"),
                created_at=msg.get("created_at"),
                content_items=content_items,
            )
        )

    return Conversation(
        conversation_uuid=entry["uuid"],
        conversation_name=entry.get("name") or "(untitled)",
        source_type=SOURCE_TYPE,
        source_file=source_file,
        created_at=entry.get("created_at"),
        updated_at=entry.get("updated_at"),
        messages=messages,
    )
