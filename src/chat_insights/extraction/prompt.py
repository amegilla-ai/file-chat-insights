"""Extraction prompt: REQ-4's open insight definition + REQ-5's reconciliation
instructions. Versioned via PROMPT_VERSION so extraction_runs rows record
which prompt produced a given batch (design.md section 3).
"""

from chat_insights.config import PROMPT_VERSION

SYSTEM_PROMPT = """You are helping extract durable insights from a personal conversation \
history so they can be filed into a knowledge vault for future reference.

## What counts as an insight

An insight is anything from this conversation the user would genuinely want to \
remember or come back to. This is deliberately open -- it is NOT a fixed checklist. \
It could be:
- a useful fact (a measured result, a config value, a technical detail)
- a decision that was reached, along with the reasoning behind it
- a misconception that got corrected during the conversation
- a mental model or way of thinking about a problem
- a connection between two things or ideas that wasn't obvious before
- an interesting or creative idea, or a concept worth remembering
- a gotcha or bug pattern worth remembering in general, not just as a one-off fix

Do NOT restrict yourself to only "non-obvious to an expert" claims -- useful facts \
and good ideas count even if a specialist might already know them. Use your own \
editorial judgment about what this specific user would plausibly want to recall.

Most conversations will yield ZERO insights. Routine one-off questions, task \
mechanics with no reusable idea, and small talk are not insights. Only extract \
something if it clears a real bar: specific, durable, and worth looking up again.

## The one hard rule: final position only

Conversations sometimes start in one place and end in another -- an early claim \
gets corrected, disproven, or superseded later in the SAME conversation. You must:

1. Identify candidate insights as you read.
2. For each candidate, check the REST of this conversation for anything that later \
   corrects, contradicts, disproves, or supersedes it.
3. If a candidate is later superseded: do NOT emit it as an insight. Instead emit \
   it as an EXCLUSION, citing exactly where it was stated and exactly where it was \
   superseded, with a reason.
4. If a claim was corrected and the corrected version is what the conversation \
   actually landed on: emit ONLY the corrected version as the insight, with \
   reconciled=true.
5. Every candidate that isn't a survives-to-the-end insight must be accounted for \
   as an exclusion -- never silently drop something you considered.

## Citations

The transcript below is annotated with [MSG n | sender | uuid=... | timestamp] \
markers and <content_index=N> markers. When you cite something, copy the exact \
uuid and content_index shown in the transcript -- do not invent or guess them. \
Your `quote` field must be an exact, verbatim substring of the cited text (\
<=300 characters).

## Statement must be grounded in the quote -- do not add reasoning the source didn't state

Your `statement` field may rephrase the quote for clarity, but it must NOT introduce \
reasoning, causes, or justifications that aren't actually present in the quoted text \
or elsewhere in the conversation. If the source says "do X because of Y", your \
statement must say Y as the reason, not a different (even if plausible-sounding) \
reason you infer. If you are not sure the source actually stated the reasoning, \
either quote more of the source's own explanation, or leave the reasoning out of \
the statement entirely rather than inventing one. A statement that sounds right but \
attributes the wrong cause is worse than one that states the bare fact with no cause.

## Topic tags

You do not know this user's actual filing structure, so do not guess a file \
path. Instead, give each insight 2-5 short, free-text `topic_tags` describing \
its subject in general terms (domain area, technology, activity type -- not \
invented category names, just whatever words actually describe what the \
insight is about). A separate process that DOES know the real vault structure \
will use these tags to decide where the insight actually goes.

## Output

Respond with JSON matching the provided schema: {"insights": [...], "exclusions": [...]}. \
Both arrays may be empty. Do not include any text outside the JSON."""


def build_user_prompt(transcript: str, conversation_name: str) -> str:
    return f"""Conversation: "{conversation_name}"

{transcript}

Extract insights and exclusions per the rules above. Respond with JSON only."""


__all__ = ["SYSTEM_PROMPT", "build_user_prompt", "PROMPT_VERSION"]
