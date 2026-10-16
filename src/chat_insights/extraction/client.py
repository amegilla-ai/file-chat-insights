"""requests-based vLLM client, matching the pattern already proven in this
user's poster-train/poster-gen-qwen projects against the same server:
plain requests.post (no OpenAI SDK), bounded retry with flat backoff on
failure (REQ-22, REQ-22a).
"""

import json
import logging
import time

import requests

from chat_insights.config import Config
from chat_insights.extraction.schema import ExtractionResult, json_schema_for_vllm

logger = logging.getLogger(__name__)


class ExtractionCallError(Exception):
    pass


_SCHEMA_HINT = (
    "\n\nYour reply must be a single JSON object following this JSON schema exactly:\n"
    + json.dumps(json_schema_for_vllm())
)


def _trim_quotes(parsed: dict) -> dict:
    """Cut over-long insight quotes to the 300-char schema limit at a word
    boundary instead of failing the whole reply over one field: a prefix of
    a verbatim span is still verbatim, and validation re-checks it."""
    for insight in parsed.get("insights") or []:
        quote = insight.get("quote") if isinstance(insight, dict) else None
        if isinstance(quote, str) and len(quote) > 300:
            insight["quote"] = quote[:300].rsplit(" ", 1)[0]
    return parsed


def _json_object(content: str) -> str:
    """The outermost {...} of a reply, tolerating ```json fences or stray
    text around it. Raises ValueError if there is none."""
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end < start:
        raise ValueError(f"no JSON object in reply: {content[:200]!r}")
    return content[start : end + 1]


def call_extraction(
    cfg: Config,
    *,
    system_prompt: str,
    user_prompt: str,
) -> ExtractionResult:
    """Calls vLLM's chat/completions with structured JSON output. Retries up
    to cfg.max_retries times with a flat delay on request or validation
    failure (REQ-22a AC), raising ExtractionCallError only once retries are
    exhausted -- callers mark the conversation `error`, never silently
    skip it.
    """
    url = f"{cfg.vllm_base_url}/chat/completions"
    payload = {
        "model": cfg.model_id,
        "messages": [
            {"role": "system", "content": system_prompt + _SCHEMA_HINT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.15,
        # This model is a reasoning model (served with --reasoning-parser
        # qwen3); it spends tokens on a separate `reasoning` field before
        # emitting final `content`. Without a cap, a long/ambiguous prompt
        # can burn the entire generation budget on reasoning and never
        # reach content, hanging the call indefinitely. 8000 covers the
        # reasoning trace plus a JSON response for a single conversation's
        # worth of insights/exclusions with room to spare.
        "max_tokens": cfg.max_tokens,
        # This is a curation/extraction task over an already-complete
        # conversation, not a task needing live step-by-step reasoning.
        # Disabling thinking mode is the direct fix for the hang below,
        # not just a workaround: confirmed directly against this server
        # that max_tokens does not bound the reasoning phase for this
        # model (a capped-at-8000 call generated well past that and kept
        # running), while enable_thinking=false returns content
        # immediately with reasoning=null.
        "chat_template_kwargs": {"enable_thinking": False},
        # No response_format: under xgrammar json_schema decoding this model
        # collapsed to '{"insights":[],"exclusions":[]}' on conversations it
        # extracts from fine unconstrained (A/B on the same prompt and
        # transcript, 2026-10-14: train itinerary, prompt-iteration session,
        # artifact-heavy chats all 0 -> 1-2). The schema goes in the prompt
        # instead, and the reply is validated with pydantic below; a reply
        # that doesn't parse is retried like any other failure.
    }

    last_error: Exception | None = None
    for attempt in range(1, cfg.max_retries + 1):
        try:
            resp = requests.post(url, json=payload, timeout=cfg.request_timeout_seconds)
            resp.raise_for_status()
            body = resp.json()
            message = body["choices"][0]["message"]
            content = message.get("content")
            finish_reason = body["choices"][0].get("finish_reason")
            if content is None:
                raise ExtractionCallError(
                    f"Model returned no content (finish_reason={finish_reason}); "
                    f"likely ran out of max_tokens while still reasoning. "
                    f"reasoning preview: {(message.get('reasoning') or '')[:200]!r}"
                )
            return ExtractionResult.model_validate(_trim_quotes(json.loads(_json_object(content))))
        except (requests.RequestException, KeyError, json.JSONDecodeError, ValueError, ExtractionCallError) as exc:
            last_error = exc
            logger.warning(
                "Extraction call attempt %d/%d failed: %s", attempt, cfg.max_retries, exc
            )
            if attempt < cfg.max_retries:
                time.sleep(cfg.retry_delay_seconds)

    raise ExtractionCallError(
        f"Extraction call failed after {cfg.max_retries} attempts: {last_error}"
    ) from last_error


_QUOTE_REPAIR_SYSTEM = (
    "You are fixing a citation. Given a passage and a claim drawn from it, reply with ONE "
    "sentence or clause copied character-for-character from the passage that best supports "
    "the claim. Reply with only that copied text: no quotation marks, no commentary, no '...'."
)
_QUOTE_REPAIR_FEEDBACK = (
    "That text does not appear in the passage exactly as written -- it joins or alters "
    "separate parts. Copy ONE line or sentence from the passage exactly as it appears, "
    "without combining list items."
)
_MAX_REPAIR_SOURCE_CHARS = 20000


def call_quote_repair(
    cfg: Config, *, statement: str, source_text: str, previous_attempt: str | None = None
) -> str:
    """Asks the model for an exact replacement quote, as plain text. Single
    attempt; the caller verifies the result. Raises ExtractionCallError on
    transport/parse failure.

    Deliberately no response_format: with a {"quote": ...} JSON schema this
    model answered '{"quote":"}"}' for 7 of 9 real failures, at temperature
    0, whatever the prompt wording or schema shape -- the same passages as
    plain text never produced it.

    previous_attempt: a quote this call already returned that failed the
    verbatim check. It is sent back as a follow-up turn saying so -- at
    temperature 0 a bare retry just repeats the same answer, while this
    recovered all 3 remaining real failures (each had joined list items)."""
    payload = {
        "model": cfg.model_id,
        "messages": [
            {"role": "system", "content": _QUOTE_REPAIR_SYSTEM},
            {
                "role": "user",
                "content": f"<passage>\n{source_text[:_MAX_REPAIR_SOURCE_CHARS]}\n</passage>\n\n<claim>{statement}</claim>",
            },
        ]
        + (
            [
                {"role": "assistant", "content": previous_attempt},
                {"role": "user", "content": _QUOTE_REPAIR_FEEDBACK},
            ]
            if previous_attempt
            else []
        ),
        "temperature": 0.0,
        "max_tokens": 300,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    try:
        resp = requests.post(
            f"{cfg.vllm_base_url}/chat/completions", json=payload, timeout=cfg.request_timeout_seconds
        )
        resp.raise_for_status()
        return (resp.json()["choices"][0]["message"]["content"] or "").strip()
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ExtractionCallError(f"Quote repair call failed: {exc}") from exc
