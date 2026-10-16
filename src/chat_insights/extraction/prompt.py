"""Extraction prompt: REQ-4's open insight definition + REQ-5's reconciliation
instructions. Versioned via PROMPT_VERSION so extraction_runs rows record
which prompt produced a given batch (design.md section 3).
"""

from chat_insights.config import PROMPT_VERSION

SYSTEM_PROMPT = """You are helping extract durable insights from a personal conversation \
history so they can be filed into a knowledge vault for future reference.

## What counts as an insight

You are curating for ONE person's day-to-day use. The value is in what is specific \
to them -- their questions, their ideas, their projects -- not in general knowledge \
anyone could look up. Every insight has a `kind`:

- `answer`: a question the USER specifically asked that relates to their own plans, \
projects, purchases, health, family or situation, and what they ended up learning. Put \
their question (in their own words) in `question` and the answer they landed on in \
`statement`. Practical how-to, planning, comparison and "what should I do" questions \
count. The test is whether they might want to find that answer again, not whether it \
is surprising.
- `idea`: an idea, concept or approach the user was exploring or developing -- where \
it got to, what was promising, what was ruled out, open threads.
- `project`: the state of something the user is working on -- decisions made and why, \
constraints, direction, next steps.
- `technical_note`: a reusable technical fact, config value, gotcha or bug pattern. \
These are lower priority: keep each to ONE sentence, and only when it would save the \
user time or avoid a mistake.
- `general_knowledge`: the answer to a general-knowledge question the user asked out \
of curiosity, not tied to anything they are doing (science, history, religion, \
definitions, how something works). Put their question in `question` and the answer in \
ONE sentence in `statement`. Several related curiosity questions in one conversation \
may each be their own `general_knowledge` item.

Prefer `answer`, `idea` and `project`. Weight the user's own messages -- their \
questions, decisions, constraints, corrections -- over the assistant's general \
explanations. Use the assistant's text as the source of the answer, but frame the \
insight around what the user was trying to do.

Every insight needs `why_it_matters`: one sentence on what the user could do, decide \
or avoid because of it. It must follow from this conversation (their goal, project or \
situation), not generic importance. If you cannot write that sentence honestly, it is \
not an insight -- drop it. For `general_knowledge` it may simply say what the answer \
settles or when it would come up.

Do NOT extract:
- facts the assistant volunteered that the user did not ask about -- general \
knowledge is only extracted as the answer to a question the user actually asked
- observations about the chat itself (the assistant being cut off, how the \
conversation went) rather than about its subject matter
- routine task mechanics and small talk

A conversation where the user explored an idea, planned something, or worked through \
a question at length should normally yield at least one insight; empty is right only \
when it was small talk or mechanics. Prefer one rich insight over several \
fragments of the same topic: merge related points from one conversation into a single \
insight rather than emitting near-duplicates.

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
markers and <content_index=N> markers. When you cite something, give the message \
number n from its [MSG n ...] marker as `msg`, and the content_index shown -- do not \
copy the uuid. Your `quote` field must be ONE contiguous, verbatim span copied from \
that cited content item (<=300 characters): do not join separate fragments with \
"...", do not paraphrase, and do not quote from a different message than the one \
you cite.

The quote is only a pointer to where the insight comes from; it does NOT need to \
cover the whole statement. For a multi-part answer or a summary of several points, \
quote the single sentence that best anchors it (ideally under 150 characters), never \
a list of items stitched together. If you cannot copy a span exactly, choose a shorter one.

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
