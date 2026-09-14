"""REQ-20: INDEX.md gets one row per net-new note; STATUS.md's existing
"Claude vault population" line is updated, not a new project line added.
"""

import re
from pathlib import Path

INDEX_PATH = Path("/home/haidij/Personal/Obsidian/Claude/index/INDEX.md")
STATUS_PATH = Path("/home/haidij/Personal/Obsidian/Claude/STATUS.md")

_HOWTOS_SECTION_HEADER = "## How-Tos & Snippets"
_TABLE_ROW_RE = re.compile(r"^\|.*\|$", re.MULTILINE)


def add_index_row(vault_relative_path: str, summary: str, tags: list[str]) -> None:
    """Appends one row to the "How-Tos & Snippets" table in INDEX.md.
    v1 always targets this section since insight notes are filed
    conceptually alongside howtos; revisit if a dedicated "Insights"
    section is wanted later."""
    text = INDEX_PATH.read_text(encoding="utf-8")
    if _HOWTOS_SECTION_HEADER not in text:
        raise RuntimeError(f"Expected section '{_HOWTOS_SECTION_HEADER}' not found in {INDEX_PATH}")

    tag_str = " ".join(f"`#{t}`" for t in tags)
    note_link = vault_relative_path.removesuffix(".md")
    new_row = f"| [[{note_link}]] | {summary} | {tag_str} |"

    # Insert after the last row of the How-Tos table (before the next "---").
    section_start = text.index(_HOWTOS_SECTION_HEADER)
    next_section = text.index("\n---", section_start)
    section_text = text[section_start:next_section]
    updated_section = section_text.rstrip() + f"\n{new_row}\n"
    new_text = text[:section_start] + updated_section + text[next_section:]
    INDEX_PATH.write_text(new_text, encoding="utf-8")


def update_status_line(note: str) -> None:
    """Updates the existing 'Claude vault population' line's date/note
    rather than adding a new untracked project entry (REQ-20)."""
    text = STATUS_PATH.read_text(encoding="utf-8")
    pattern = re.compile(r"🟢 \*\*Claude vault population\*\*.*")
    match = pattern.search(text)
    if not match:
        raise RuntimeError("Expected 'Claude vault population' status line not found.")

    from datetime import datetime, timezone

    today = datetime.now(timezone.utc).date().isoformat()
    new_line = f"🟢 **Claude vault population** - {note}. Last updated: {today}"
    new_text = text[: match.start()] + new_line + text[match.end() :]
    STATUS_PATH.write_text(new_text, encoding="utf-8")
