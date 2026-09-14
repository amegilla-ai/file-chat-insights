"""REQ-15: before filing, check existing vault notes for topical
duplication -- mirrors the vault's own CLAUDE.md rule ("search existing
notes FIRST -- don't duplicate").

Also catches the cross-run duplicate case found in Phase 4 testing (the
same conversation re-extracted across runs producing near-identical
insight text) by checking pending insights against EACH OTHER, not just
against the vault, before either one reaches a filing decision.

IMPORTANT: SequenceMatcher below is a cheap PRE-FILTER only -- it narrows
which pairs/files are worth a real look, so a reasoning step (Claude,
same as destination resolution) doesn't have to compare every insight
against every file in the vault. It is NOT the duplicate/match decision
itself. String similarity cannot tell "takes 1-2 years to offset
emissions" and "requires roughly two years to pay back its carbon cost"
are the same fact (low string similarity, same meaning), nor that two
statements sharing lots of literal words are actually about different
things (high string similarity, different meaning). The actual judgment
belongs to whoever reviews find_duplicate_candidates'/
find_vault_match_candidates' output, not to a threshold.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

# Deliberately loose -- a pre-filter should cast a wide net and let the
# reasoning step discard false positives, rather than risk a tight
# threshold silently discarding a real duplicate/match before anyone
# looks at it.
PREFILTER_THRESHOLD = 0.5


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _normalize(a), _normalize(b)).ratio()


@dataclass
class DuplicateCandidate:
    insight_ids: list[str]
    statements: list[str]
    prefilter_score: float


def find_duplicate_candidates(insights: list[dict]) -> list[DuplicateCandidate]:
    """Pre-filters insight pairs worth checking for duplication -- does NOT
    decide they ARE duplicates. Caller (the filing review step) reads the
    actual statements and judges whether each candidate pair is really the
    same fact before deciding to drop/merge one."""
    candidates: list[DuplicateCandidate] = []
    seen_pairs: set[tuple[str, str]] = set()

    for i, a in enumerate(insights):
        for j in range(i + 1, len(insights)):
            b = insights[j]
            pair_key = tuple(sorted([a["insight_id"], b["insight_id"]]))
            if pair_key in seen_pairs:
                continue
            score = _similarity(a["statement"], b["statement"])
            if score >= PREFILTER_THRESHOLD:
                seen_pairs.add(pair_key)
                candidates.append(
                    DuplicateCandidate(
                        insight_ids=[a["insight_id"], b["insight_id"]],
                        statements=[a["statement"], b["statement"]],
                        prefilter_score=score,
                    )
                )

    return candidates


@dataclass
class VaultMatchCandidate:
    file_path: str
    prefilter_score: float
    matched_heading: str | None
    file_excerpt: str  # first ~500 chars, enough context to judge relevance without opening the file separately


def find_vault_match_candidates(vault_root: Path, insight_statement: str) -> list[VaultMatchCandidate]:
    """Pre-filters existing vault files worth checking for topical overlap
    with a candidate insight (REQ-15) -- does NOT decide there IS a match.
    Loose threshold, sorted by score, so the reasoning step can quickly
    scan the top few candidates rather than exhaustively read the vault,
    without a tight cutoff silently hiding a real match."""
    candidates = []
    for md_file in vault_root.rglob("*.md"):
        try:
            text = md_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        headings = re.findall(r"^#{1,3}\s+(.+)$", text, re.MULTILINE)
        title_match = re.search(r'^title:\s*"?(.+?)"?\s*$', text, re.MULTILINE)
        heading_candidates = headings + ([title_match.group(1)] if title_match else [])

        best = 0.0
        best_heading = None
        for heading in heading_candidates:
            sim = _similarity(insight_statement, heading)
            if sim > best:
                best = sim
                best_heading = heading

        if best >= PREFILTER_THRESHOLD:
            candidates.append(
                VaultMatchCandidate(
                    file_path=str(md_file),
                    prefilter_score=best,
                    matched_heading=best_heading,
                    file_excerpt=text[:500],
                )
            )

    candidates.sort(key=lambda c: -c.prefilter_score)
    return candidates
