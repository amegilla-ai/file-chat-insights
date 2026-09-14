"""Pydantic models for insight/exclusion rows and the vLLM structured-output
schema (design.md section 2.2). Satisfies REQ-4, REQ-5, REQ-7 at the schema
level -- runtime validation (quote substring match, citation existence)
happens separately in validation.py since it needs the source conversation.
"""

from typing import Literal

from pydantic import BaseModel, Field


class Citation(BaseModel):
    message_uuid: str
    content_index: int
    sender: str
    start_timestamp: str | None = None
    stop_timestamp: str | None = None


class RawInsight(BaseModel):
    """Shape Qwen must emit for one insight, before pipeline-added fields.

    No destination field: Qwen has never seen the vault's real folder
    structure, so asking it to guess a file path produces plausible-looking
    but often nonexistent paths (confirmed directly: it proposed
    "Haidi-Brain/Gardening/Wasabi" for a wasabi insight, but the user's
    real folder is "Haidi-Brain/7 ME Bonsai & Plants"). Destination
    resolution belongs in Stage 3 (filing), which reads the actual vault
    tree; Qwen's job here is just to describe the topic via tags so Stage
    3 has something to match against.
    """

    statement: str
    quote: str = Field(max_length=300)
    confidence: Literal["high", "medium"]
    citations: list[Citation]
    reconciled: bool
    topic_tags: list[str] = Field(
        description="2-5 short free-text tags describing the insight's actual "
        "subject matter -- domain area, technology, or activity type, derived "
        "from the specific content, not from a fixed list."
    )


class RawExclusion(BaseModel):
    """Shape Qwen must emit for one excluded/superseded claim (REQ-5)."""

    claim: str
    claim_citation: Citation
    reason: Literal[
        "superseded", "corrected", "disproved-by-user", "assistant-self-corrected"
    ]
    superseding_citation: Citation
    superseding_summary: str


class ExtractionResult(BaseModel):
    """Top-level JSON schema passed to vLLM's response_format."""

    insights: list[RawInsight] = Field(default_factory=list)
    exclusions: list[RawExclusion] = Field(default_factory=list)


def json_schema_for_vllm() -> dict:
    return ExtractionResult.model_json_schema()
