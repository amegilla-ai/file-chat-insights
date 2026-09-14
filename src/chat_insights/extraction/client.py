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
            {"role": "system", "content": system_prompt},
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
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "extraction_result", "schema": json_schema_for_vllm()},
        },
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
            parsed = json.loads(content)
            return ExtractionResult.model_validate(parsed)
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
