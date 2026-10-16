"""Common internal conversation representation both source parsers normalize into.

Every source (claude_ai, claude_ai_design_chat) maps its own schema into this
shape so downstream code (hashing, transcript rendering, citations) is
source-agnostic, per REQ-2's requirement that adding a third source later be
additive, not a rewrite.
"""

from dataclasses import dataclass, field


@dataclass
class ContentItem:
    text: str
    start_timestamp: str | None = None
    stop_timestamp: str | None = None


@dataclass
class Message:
    message_uuid: str
    sender: str  # "human" | "assistant"
    created_at: str | None
    content_items: list[ContentItem] = field(default_factory=list)


@dataclass
class Conversation:
    conversation_uuid: str
    conversation_name: str
    source_type: str  # "claude_ai" | "claude_ai_design_chat" | "chatgpt"
    source_file: str
    created_at: str | None
    updated_at: str | None
    messages: list[Message]
    project_uuid: str | None = None
    project_name: str | None = None

    def as_hash_input(self) -> list[dict]:
        """Shape expected by ledger.content_hash()."""
        return [
            {
                "message_uuid": m.message_uuid,
                "content_items": [{"text": ci.text} for ci in m.content_items],
            }
            for m in self.messages
        ]
