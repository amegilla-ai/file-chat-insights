"""Parse ChatGPT data exports (conversations-NNN.json).

Schema confirmed by direct inspection of a real 2026 export (435
conversations): each file is a JSON array of
{conversation_id, title, create_time, update_time (epoch floats),
 current_node, mapping: {node_id: {message, parent, children}}}.
A message is {id, author: {role}, create_time, content: {content_type,
parts}}. The mapping is a tree (edits/regenerations branch it); the thread
the user actually saw is the path from current_node back to the root.

Kept: user/assistant messages with content_type text or multimodal_text.
Skipped: thoughts / reasoning_recap (the model's internal reasoning, like
Claude thinking blocks), system/tool messages, and empty messages. One
ContentItem per part so content_index citations stay stable; non-string
parts (images) become a placeholder.
"""

import glob
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from chat_insights.sources.common import Conversation, ContentItem, Message

logger = logging.getLogger(__name__)

SOURCE_TYPE = "chatgpt"
_KEPT_CONTENT_TYPES = {"text", "multimodal_text"}
_SENDER = {"user": "human", "assistant": "assistant"}


def find_export_files(root: str) -> list[str]:
    """Every ChatGPT conversations-NNN.json under root (any export folder)."""
    return sorted(glob.glob(os.path.join(root, "**", "conversations-[0-9][0-9][0-9].json"), recursive=True))


def parse_file(path: str) -> Iterator[Conversation]:
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, list):
        raise ValueError(f"{path}: expected a JSON array of conversations, got {type(raw)}")
    for entry in raw:
        try:
            convo = _parse_conversation(entry, source_file=str(p))
        except Exception:
            logger.exception("Failed to parse ChatGPT conversation %s from %s; skipping", entry.get("id"), path)
            continue
        if convo.messages:
            yield convo


def _iso(ts) -> str | None:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else None


def _thread(mapping: dict, current_node: str | None) -> list[dict]:
    """Messages on the path from the root to current_node, in order."""
    path, node_id, seen = [], current_node, set()
    while node_id and node_id in mapping and node_id not in seen:
        seen.add(node_id)
        node = mapping[node_id]
        if node.get("message"):
            path.append(node["message"])
        node_id = node.get("parent")
    return list(reversed(path))


def _part_text(part) -> str:
    if isinstance(part, str):
        return part
    if isinstance(part, dict) and part.get("content_type") == "image_asset_pointer":
        return "[image]"
    return ""


def _parse_conversation(entry: dict, *, source_file: str) -> Conversation:
    messages = []
    for m in _thread(entry["mapping"], entry.get("current_node")):
        sender = _SENDER.get((m.get("author") or {}).get("role"))
        content = m.get("content") or {}
        if sender is None or content.get("content_type") not in _KEPT_CONTENT_TYPES:
            continue
        items = [ContentItem(text=_part_text(p)) for p in content.get("parts") or []]
        if not any(i.text.strip() for i in items):
            continue
        messages.append(
            Message(message_uuid=m["id"], sender=sender, created_at=_iso(m.get("create_time")), content_items=items)
        )

    return Conversation(
        conversation_uuid=entry.get("conversation_id") or entry["id"],
        conversation_name=entry.get("title") or "(untitled)",
        source_type=SOURCE_TYPE,
        source_file=source_file,
        created_at=_iso(entry.get("create_time")),
        updated_at=_iso(entry.get("update_time")),
        messages=messages,
    )
