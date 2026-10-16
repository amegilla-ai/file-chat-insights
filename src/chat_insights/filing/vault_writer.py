"""Write insights into vault notes using the insight template (REQ-17,
REQ-18). Only ever called after --dry-run review and explicit user
approval (REQ-14) -- this module itself doesn't gate that, the CLI does.
"""

from datetime import datetime, timezone
from pathlib import Path

from chat_insights.config import Config
from chat_insights.filing.render import render_link

TEMPLATE_PATH = Path(__file__).resolve().parents[3] / "templates" / "insight-template.md"


def citation_string(insight: dict) -> str:
    """REQ-7/18: the always-available structured citation, source_type-aware."""
    c = insight["citations"][0]
    prefix = {"claude_ai": "claude-ai", "chatgpt": "chatgpt"}.get(insight.get("source_type", "claude_ai"), "claude-ai-design")
    return f"{prefix}:{insight['conversation_uuid']}#{c['message_uuid']}:{c['content_index']} ({c.get('start_timestamp') or 'unknown time'})"


def _statement_with_question(insight: dict) -> str:
    if insight.get("question"):
        return f"**Question:** {insight['question']}\n\n{insight['statement']}"
    return insight["statement"]


def render_note_content(cfg: Config, insight: dict, *, extra_tags: str = "") -> str:
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    c = insight["citations"][0]
    link = render_link(cfg, insight["conversation_uuid"], c["message_uuid"], c["content_index"])

    title = (insight.get("question") or insight["statement"])[:80].rstrip(".?")
    return (
        template.replace("{{title}}", title)
        .replace("{{date}}", datetime.now(timezone.utc).date().isoformat())
        .replace("{{extra_tags}}", extra_tags)
        .replace("{{statement}}", _statement_with_question(insight))
        .replace(
            "{{context}}",
            insight.get("why_it_matters")
            or f"Extracted from a conversation about: {insight['conversation_name']}.",
        )
        .replace("{{conversation_name}}", insight["conversation_name"])
        .replace("{{conversation_date}}", "")
        .replace("{{citation_string}}", citation_string(insight))
        .replace("{{render_link}}", link)
    )


def render_legacy_note_content(cfg: Config, title: str, insights: list[dict]) -> str:
    """Renders a note matching the vault's other, older convention (simple
    title/updated/created frontmatter, plain prose body, no tags/status/
    Sources section) -- used for destinations outside Claude/ that don't
    follow the insight-template style (per the vault filing-criteria
    memory: most of Haidi-Brain/YNO/Family-Travel use this simpler style).
    Combines multiple insights from the same topic into one note, matching
    the existing pattern of one file per plant/topic (e.g. Wisteria.md)
    rather than one file per fact.
    """
    now = datetime.now(timezone.utc)
    lines = [
        "---",
        f"title: {title}",
        f"updated: {now.isoformat(timespec='seconds')}",
        f"created: {now.isoformat(timespec='seconds')}",
        "---",
        "",
    ]

    for insight in insights:
        lines.append(_statement_with_question(insight))
        lines.append("")
        if insight.get("why_it_matters"):
            lines.append(f"*Why it matters:* {insight['why_it_matters']}")
            lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("Sources:")
    for insight in insights:
        c = insight["citations"][0]
        link = render_link(cfg, insight["conversation_uuid"], c["message_uuid"], c["content_index"])
        lines.append(f"- [{insight['conversation_name']}]({link}) — {citation_string(insight)}")

    return "\n".join(lines)


def write_note(vault_root: Path, relative_path: str, content: str) -> Path:
    """REQ-14: caller must have already gotten user approval. Never
    overwrites an existing file without the caller explicitly choosing an
    append/merge action instead -- this function only creates new files."""
    full_path = vault_root / relative_path
    if full_path.exists():
        raise FileExistsError(
            f"{full_path} already exists -- use append/merge, not write_note, for existing files."
        )
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text(content, encoding="utf-8")
    return full_path


def append_to_note(vault_root: Path, relative_path: str, section_content: str) -> Path:
    full_path = vault_root / relative_path
    if not full_path.exists():
        raise FileNotFoundError(f"{full_path} does not exist -- use write_note for new files.")
    with full_path.open("a", encoding="utf-8") as f:
        f.write("\n\n" + section_content)
    return full_path
