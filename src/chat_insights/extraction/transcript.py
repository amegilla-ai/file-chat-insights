"""Render a Conversation into a position-indexed transcript for the extraction
prompt, so Qwen copies message_uuid/content_index verbatim into citations
rather than inventing them (design.md section 3, supports REQ-7 accuracy).
"""

from chat_insights.sources.common import Conversation


def render_transcript(convo: Conversation) -> str:
    lines = []
    for i, msg in enumerate(convo.messages):
        header = f"[MSG {i} | {msg.sender} | uuid={msg.message_uuid} | {msg.created_at}]"
        lines.append(header)
        for idx, item in enumerate(msg.content_items):
            text = item.text.strip()
            if not text:
                continue
            lines.append(f"<content_index={idx}> {text}")
        lines.append("")
    return "\n".join(lines)


def find_content_item(convo: Conversation, message_uuid: str, content_index: int) -> str | None:
    """Look up the actual text for a citation, for validation (REQ-7 AC)."""
    for msg in convo.messages:
        if msg.message_uuid == message_uuid:
            if 0 <= content_index < len(msg.content_items):
                return msg.content_items[content_index].text
            return None
    return None
