"""REQ-23 / design.md section 4: for conversations the current audit batch
covers that also appear in `Claude History Insights - FOR REVIEW.md`,
surface both side by side as an extra calibration signal -- never as
ledger seed data (that file is never trusted directly, only used to spot-
check Qwen's output on conversations it happens to also cover).
"""

import re
from pathlib import Path

FOR_REVIEW_PATH = Path("/home/haidij/Personal/Obsidian/Claude/Claude History Insights - FOR REVIEW.md")

# The file cites source conversations by name in lines like:
# Source: "Choosing between Ollama, Llama.cpp, and vLLM" (2026-03-23), "..."
_SOURCE_LINE_RE = re.compile(r'^Source:\s*(.+)$', re.MULTILINE)
_QUOTED_NAME_RE = re.compile(r'"([^"]+)"')


def find_covered_conversation_names() -> set[str]:
    """Returns the set of conversation names FOR REVIEW.md cites as sources,
    for matching against conversation_name in the extraction log/ledger."""
    if not FOR_REVIEW_PATH.exists():
        return set()

    text = FOR_REVIEW_PATH.read_text(encoding="utf-8")
    names = set()
    for line in _SOURCE_LINE_RE.findall(text):
        names.update(_QUOTED_NAME_RE.findall(line))
    return names


def extract_section_for_conversation(conversation_name: str) -> str | None:
    """Best-effort: return the FOR REVIEW.md section text that cites this
    conversation name as a source, for a human/Claude to compare against
    Qwen's output during audit. Returns None if not found -- this is a
    convenience lookup, not a data dependency (REQ-23: never seed/gate on
    this file's content programmatically)."""
    if not FOR_REVIEW_PATH.exists():
        return None

    text = FOR_REVIEW_PATH.read_text(encoding="utf-8")
    sections = re.split(r'\n(?=## \d+\.)', text)
    for section in sections:
        if f'"{conversation_name}"' in section:
            return section.strip()
    return None
