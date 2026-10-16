"""Post-call validation: never trust the model's citations/quotes at face
value (REQ-7 ACs). Failures go to validation_failures.jsonl, never silently
dropped and never treated as a real insight/exclusion.
"""

import re
from dataclasses import dataclass

from chat_insights.extraction.schema import (
    Citation,
    ExtractionResult,
    ModelCitation,
    RawExclusion,
    RawInsight,
)
from chat_insights.sources.common import Conversation

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class ValidationFailure:
    item_kind: str  # "insight" | "exclusion"
    reason: str
    item: dict


def _normalize_whitespace(text: str) -> str:
    """Collapse all whitespace runs (including newlines) to a single space.

    Confirmed by direct inspection of a real rejected quote: source text with
    markdown bullets ("- Wasabi needs 60-70F\\n- High humidity\\n- Partial
    shade") gets quoted by the model as "Wasabi needs 60-70F - High humidity
    - Partial shade" -- real, faithful content, just reformatted onto one
    line. That's not fabrication (which REQ-7's substring check exists to
    catch); it's a formatting difference that a pure substring check
    wrongly rejects. Normalizing whitespace on both sides before comparing
    keeps the fabrication guarantee while accepting this kind of reflow.
    """
    return _WHITESPACE_RE.sub(" ", text).strip()


# A fragment like "The term " or "}" is trivially "verbatim" but anchors
# nothing; a real span, even a short question such as "Should I use
# agents", has at least this many words.
MIN_QUOTE_WORDS = 4

_LINE_BREAK_HYPHEN_RE = re.compile(r"(\w)- (\w)")
_MARKDOWN_RE = re.compile(r"[*_`#>\\'\"]")  # also straight quotes: the model swaps \" for \' when copying
_CHAR_MAP = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"})


def _normalize_for_match(text: str) -> str:
    """Whitespace normalisation plus markdown emphasis/code/heading markers
    and typographic quotes/dashes: the model routinely drops `**`/backticks
    or swaps curly quotes when copying, which is reformatting, not
    fabrication (v4 rejected 63 real quotes this way)."""
    text = _normalize_whitespace(_MARKDOWN_RE.sub("", text.translate(_CHAR_MAP)))
    # Text pasted from PDFs splits words across lines ("bench-\nmarks");
    # the model copies them joined ("benchmarks").
    return _LINE_BREAK_HYPHEN_RE.sub(r"\1\2", text)


def _resolve(convo: Conversation, mc: ModelCitation) -> Citation | None:
    """Map the model's [MSG n] index to the real message uuid/sender."""
    if not 0 <= mc.msg < len(convo.messages):
        return None
    msg = convo.messages[mc.msg]
    if not 0 <= mc.content_index < len(msg.content_items):
        return None
    item = msg.content_items[mc.content_index]
    return Citation(
        message_uuid=msg.message_uuid,
        content_index=mc.content_index,
        sender=msg.sender,
        start_timestamp=item.start_timestamp,
        stop_timestamp=item.stop_timestamp,
    )


def _find_quote(convo: Conversation, quote: str, preferred: ModelCitation | None) -> ModelCitation | None:
    """Locate the quote verbatim (after normalisation): first in the cited
    item, then anywhere else in the conversation. The quote must still exist
    word for word -- this only corrects WHERE the model said it was."""
    needle = _normalize_for_match(quote)
    if not needle:
        return None
    if preferred is not None and _resolve(convo, preferred) is not None:
        text = convo.messages[preferred.msg].content_items[preferred.content_index].text
        if needle in _normalize_for_match(text):
            return preferred
    for i, msg in enumerate(convo.messages):
        for j, item in enumerate(msg.content_items):
            if needle in _normalize_for_match(item.text):
                return ModelCitation(msg=i, content_index=j)
    return None


@dataclass
class ValidInsight:
    insight: RawInsight
    citations: list[Citation]
    reanchored: bool  # quote found verbatim, but not where the model cited it
    quote_repaired: bool = False  # quote was re-requested after failing the first check


@dataclass
class ValidExclusion:
    exclusion: RawExclusion
    claim_citation: Citation
    superseding_citation: Citation


def validate_insight(convo: Conversation, insight: RawInsight) -> ValidationFailure | ValidInsight:
    if not insight.citations:
        return ValidationFailure("insight", "no citations", insight.model_dump())

    primary = insight.citations[0]
    if len(_normalize_for_match(insight.quote).split()) < MIN_QUOTE_WORDS:
        return ValidationFailure(
            "insight",
            f"quote too short to anchor the insight (cited MSG {primary.msg}:{primary.content_index})",
            insight.model_dump(),
        )
    found = _find_quote(convo, insight.quote, primary)
    if found is None:
        return ValidationFailure(
            "insight",
            f"quote not found verbatim anywhere in conversation (cited MSG {primary.msg}:{primary.content_index})",
            insight.model_dump(),
        )
    reanchored = found != primary

    # Primary citation is wherever the quote really is; secondary citations
    # are kept only if they resolve (they carry no quote to check).
    citations = [_resolve(convo, found)]
    for mc in insight.citations[1:]:
        resolved = _resolve(convo, mc)
        if resolved is not None and resolved not in citations:
            citations.append(resolved)
    return ValidInsight(insight, citations, reanchored)


def validate_exclusion(convo: Conversation, exclusion: RawExclusion) -> ValidationFailure | ValidExclusion:
    claim = _resolve(convo, exclusion.claim_citation)
    if claim is None:
        return ValidationFailure(
            "exclusion",
            f"claim_citation does not exist in source: MSG {exclusion.claim_citation.msg}:{exclusion.claim_citation.content_index}",
            exclusion.model_dump(),
        )
    superseding = _resolve(convo, exclusion.superseding_citation)
    if superseding is None:
        return ValidationFailure(
            "exclusion",
            f"superseding_citation does not exist in source: MSG {exclusion.superseding_citation.msg}:{exclusion.superseding_citation.content_index}",
            exclusion.model_dump(),
        )
    return ValidExclusion(exclusion, claim, superseding)


@dataclass
class ValidatedResult:
    valid_insights: list[ValidInsight]
    valid_exclusions: list[ValidExclusion]
    failures: list[ValidationFailure]


def validate_extraction_result(convo: Conversation, result: ExtractionResult) -> ValidatedResult:
    valid_insights = []
    valid_exclusions = []
    failures = []

    for insight in result.insights:
        outcome = validate_insight(convo, insight)
        if isinstance(outcome, ValidationFailure):
            failures.append(outcome)
        else:
            valid_insights.append(outcome)

    for exclusion in result.exclusions:
        outcome = validate_exclusion(convo, exclusion)
        if isinstance(outcome, ValidationFailure):
            failures.append(outcome)
        else:
            valid_exclusions.append(outcome)

    return ValidatedResult(valid_insights, valid_exclusions, failures)
