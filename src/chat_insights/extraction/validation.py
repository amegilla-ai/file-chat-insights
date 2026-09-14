"""Post-call validation: never trust the model's citations/quotes at face
value (REQ-7 ACs). Failures go to validation_failures.jsonl, never silently
dropped and never treated as a real insight/exclusion.
"""

import re
from dataclasses import dataclass

from chat_insights.extraction.schema import Citation, ExtractionResult, RawExclusion, RawInsight
from chat_insights.extraction.transcript import find_content_item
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


def _citation_valid(convo: Conversation, citation: Citation) -> bool:
    text = find_content_item(convo, citation.message_uuid, citation.content_index)
    return text is not None


def _quote_matches(convo: Conversation, citation: Citation, quote: str) -> bool:
    text = find_content_item(convo, citation.message_uuid, citation.content_index)
    if text is None:
        return False
    return _normalize_whitespace(quote) in _normalize_whitespace(text)


def validate_insight(convo: Conversation, insight: RawInsight) -> ValidationFailure | None:
    if not insight.citations:
        return ValidationFailure("insight", "no citations", insight.model_dump())

    for citation in insight.citations:
        if not _citation_valid(convo, citation):
            return ValidationFailure(
                "insight",
                f"citation does not exist in source: {citation.message_uuid}:{citation.content_index}",
                insight.model_dump(),
            )

    primary = insight.citations[0]
    if not _quote_matches(convo, primary, insight.quote):
        return ValidationFailure(
            "insight",
            f"quote is not an exact substring of cited message {primary.message_uuid}:{primary.content_index}",
            insight.model_dump(),
        )

    return None


def validate_exclusion(convo: Conversation, exclusion: RawExclusion) -> ValidationFailure | None:
    if not _citation_valid(convo, exclusion.claim_citation):
        return ValidationFailure(
            "exclusion",
            f"claim_citation does not exist in source: {exclusion.claim_citation.message_uuid}:{exclusion.claim_citation.content_index}",
            exclusion.model_dump(),
        )
    if not _citation_valid(convo, exclusion.superseding_citation):
        return ValidationFailure(
            "exclusion",
            f"superseding_citation does not exist in source: {exclusion.superseding_citation.message_uuid}:{exclusion.superseding_citation.content_index}",
            exclusion.model_dump(),
        )
    return None


@dataclass
class ValidatedResult:
    valid_insights: list[RawInsight]
    valid_exclusions: list[RawExclusion]
    failures: list[ValidationFailure]


def validate_extraction_result(convo: Conversation, result: ExtractionResult) -> ValidatedResult:
    valid_insights = []
    valid_exclusions = []
    failures = []

    for insight in result.insights:
        failure = validate_insight(convo, insight)
        if failure is None:
            valid_insights.append(insight)
        else:
            failures.append(failure)

    for exclusion in result.exclusions:
        failure = validate_exclusion(convo, exclusion)
        if failure is None:
            valid_exclusions.append(exclusion)
        else:
            failures.append(failure)

    return ValidatedResult(valid_insights, valid_exclusions, failures)
