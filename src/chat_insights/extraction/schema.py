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


class ModelCitation(BaseModel):
    """What the model emits: the short [MSG n] index and content_index from
    the rendered transcript. Copying 36-char uuids out of long transcripts
    was the main cause of v4 validation rejections (wrong/invented uuids);
    validation.py resolves these to a full Citation."""

    msg: int
    content_index: int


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

    kind: Literal["answer", "idea", "project", "technical_note", "general_knowledge"] = Field(
        description="answer = the user's own question tied to their plans, "
        "projects or situation, and what they ended up learning; idea = an "
        "exploration of an idea/concept the user was developing; project = "
        "state, decisions or direction of something the user is working on; "
        "technical_note = a reusable technical fact or gotcha; "
        "general_knowledge = the answer to a general-knowledge question the "
        "user asked out of curiosity. technical_note and general_knowledge "
        "are filed as one-liners."
    )
    question: str | None = Field(
        default=None,
        description="For kind=answer or general_knowledge: the question the "
        "user actually asked, in their own words. Null for other kinds.",
    )
    statement: str = Field(
        description="answer/idea/project: a short self-contained summary "
        "(2-4 sentences). technical_note/general_knowledge: ONE sentence."
    )
    why_it_matters: str = Field(
        description="One sentence on why this matters to THIS user -- what "
        "they could do, decide or avoid because of it. Must follow from the "
        "conversation, not generic importance."
    )
    quote: str = Field(
        max_length=300,
        description="ONE short contiguous verbatim sentence from the cited "
        "content item that anchors the insight. A provenance pointer, not a "
        "summary: never join fragments with '...'.",
    )
    confidence: Literal["high", "medium"]
    citations: list[ModelCitation]
    reconciled: bool
    topic_tags: list[str] = Field(
        description="2-5 short free-text tags describing the insight's actual "
        "subject matter -- domain area, technology, or activity type, derived "
        "from the specific content, not from a fixed list."
    )


class RawExclusion(BaseModel):
    """Shape Qwen must emit for one excluded/superseded claim (REQ-5)."""

    claim: str
    claim_citation: ModelCitation
    reason: Literal[
        "superseded", "corrected", "disproved-by-user", "assistant-self-corrected"
    ]
    superseding_citation: ModelCitation
    superseding_summary: str


class ExtractionResult(BaseModel):
    """Top-level JSON schema passed to vLLM's response_format."""

    insights: list[RawInsight] = Field(default_factory=list)
    exclusions: list[RawExclusion] = Field(default_factory=list)


def json_schema_for_vllm() -> dict:
    return ExtractionResult.model_json_schema()
