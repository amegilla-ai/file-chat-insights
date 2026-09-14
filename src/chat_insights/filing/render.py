"""Render a conversation to static HTML with per-message/content-item
anchors (REQ-18, design.md section 6). Only called for conversations that
actually have at least one filed insight -- not all 706 -- since most
conversations yield zero insights (REQ-6) and rendering them would be
wasted work.
"""

import html
from pathlib import Path

from chat_insights.config import Config
from chat_insights.sources.common import Conversation

_PAGE_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 800px; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
.msg {{ margin-bottom: 1.5rem; padding: 1rem; border-radius: 8px; scroll-margin-top: 2rem; }}
.msg.human {{ background: #eef2ff; }}
.msg.assistant {{ background: #f4f4f5; }}
.msg:target {{ outline: 3px solid #f59e0b; }}
.sender {{ font-weight: 600; font-size: 0.85rem; text-transform: uppercase; color: #555; }}
.timestamp {{ font-size: 0.75rem; color: #888; }}
.content {{ white-space: pre-wrap; margin-top: 0.5rem; }}
</style>
</head>
<body>
<h1>{title}</h1>
{body}
</body>
</html>
"""


def render_conversation_html(convo: Conversation) -> str:
    parts = []
    for msg in convo.messages:
        for idx, item in enumerate(msg.content_items):
            anchor_id = f"{msg.message_uuid}-{idx}"
            parts.append(
                f'<div class="msg {html.escape(msg.sender)}" id="{html.escape(anchor_id)}">'
                f'<div class="sender">{html.escape(msg.sender)}</div>'
                f'<div class="timestamp">{html.escape(msg.created_at or "")}</div>'
                f'<div class="content">{html.escape(item.text)}</div>'
                f"</div>"
            )
    return _PAGE_TEMPLATE.format(title=html.escape(convo.conversation_name), body="\n".join(parts))


def render_and_save(cfg: Config, convo: Conversation) -> Path:
    cfg.rendered_dir.mkdir(parents=True, exist_ok=True)
    out_path = cfg.rendered_dir / f"{convo.conversation_uuid}.html"
    out_path.write_text(render_conversation_html(convo), encoding="utf-8")
    return out_path


def render_link(cfg: Config, conversation_uuid: str, message_uuid: str, content_index: int) -> str:
    path = cfg.rendered_dir / f"{conversation_uuid}.html"
    return f"file://{path}#{message_uuid}-{content_index}"
