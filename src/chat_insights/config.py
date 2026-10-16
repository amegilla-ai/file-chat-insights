"""Pipeline configuration. All values overridable via environment variables."""

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("CHAT_INSIGHTS_DATA_DIR", REPO_ROOT / "data"))

# REQ-1 / REQ-3a: source file list is config-driven, not hardcoded to a fixed count.
DEFAULT_CONVERSATIONS_JSON_PATHS = [
    "/home/haidij/Personal/Claude/conversations.json",
    "/home/haidij/Personal/Claude/exports/extracted/conversations-000/conversations.json",
]
DEFAULT_DESIGN_CHATS_DIR = (
    "/home/haidij/Personal/Claude/exports/extracted/design_chats-000/design_chats"
)

# REQ-22: vLLM OpenAI-compatible endpoint and model.
DEFAULT_VLLM_BASE_URL = "http://localhost:8001/v1"
DEFAULT_MODEL_ID = "Qwen/Qwen3.6-35B-A3B-FP8"

# REQ-22a: concurrency default, conservative given measured ~13.77x effective
# concurrency at --gpu-memory-utilization 0.65 for full-context requests.
DEFAULT_CONCURRENCY = 8
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_DELAY_SECONDS = 5.0
DEFAULT_REQUEST_TIMEOUT_SECONDS = 300
# This model is served as a reasoning model (--reasoning-parser qwen3) that
# spends tokens on a `reasoning` field before final `content`. Uncapped, a
# call can burn its whole budget reasoning and never return content --
# confirmed directly: a real extraction call hung 28+ minutes with no
# max_tokens set. This cap covers reasoning + a full JSON insight/exclusion
# response for one conversation.
DEFAULT_MAX_TOKENS = 8000

# REQ-13: audit batch-verdict thresholds.
AUDIT_ACCEPT_THRESHOLD = 0.90
AUDIT_RETRY_THRESHOLD = 0.70

PROMPT_VERSION = "v7"  # v7: general_knowledge kind (curiosity Q&A, filed as one-liners); unconstrained JSON output
                        # v6: personal-value focus -- kinds (answer/idea/project/technical_note) + why_it_matters
                        # v5: cite by [MSG n] index instead of uuid; one contiguous quote, no "..." joins
                        # v4: removed specific example tags/plant names ("wasabi") from
                        # the topic_tags prompt/schema description per feedback_prompt_overfit
                        # memory -- specific examples bias the extractor toward those exact
                        # instances regardless of actual content


def _split_env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if not raw:
        return default
    return [p.strip() for p in raw.split(",") if p.strip()]


@dataclass
class Config:
    conversations_json_paths: list[str] = field(
        default_factory=lambda: _split_env_list(
            "CHAT_INSIGHTS_CONVERSATIONS_JSON", DEFAULT_CONVERSATIONS_JSON_PATHS
        )
    )
    # ChatGPT exports: every conversations-NNN.json found under this folder.
    chatgpt_export_dir: str = os.environ.get(
        "CHAT_INSIGHTS_CHATGPT_DIR", str(DATA_DIR / "chatgpt")
    )
    design_chats_dir: str = os.environ.get(
        "CHAT_INSIGHTS_DESIGN_CHATS_DIR", DEFAULT_DESIGN_CHATS_DIR
    )
    vllm_base_url: str = os.environ.get("CHAT_INSIGHTS_VLLM_URL", DEFAULT_VLLM_BASE_URL)
    model_id: str = os.environ.get("CHAT_INSIGHTS_MODEL_ID", DEFAULT_MODEL_ID)
    concurrency: int = int(os.environ.get("CHAT_INSIGHTS_CONCURRENCY", DEFAULT_CONCURRENCY))
    max_retries: int = int(os.environ.get("CHAT_INSIGHTS_MAX_RETRIES", DEFAULT_MAX_RETRIES))
    retry_delay_seconds: float = float(
        os.environ.get("CHAT_INSIGHTS_RETRY_DELAY", DEFAULT_RETRY_DELAY_SECONDS)
    )
    request_timeout_seconds: int = int(
        os.environ.get("CHAT_INSIGHTS_REQUEST_TIMEOUT", DEFAULT_REQUEST_TIMEOUT_SECONDS)
    )
    max_tokens: int = int(os.environ.get("CHAT_INSIGHTS_MAX_TOKENS", DEFAULT_MAX_TOKENS))
    audit_accept_threshold: float = AUDIT_ACCEPT_THRESHOLD
    audit_retry_threshold: float = AUDIT_RETRY_THRESHOLD
    prompt_version: str = PROMPT_VERSION
    data_dir: Path = DATA_DIR

    @property
    def state_db_path(self) -> Path:
        return self.data_dir / "state.db"

    @property
    def extraction_log_path(self) -> Path:
        return self.data_dir / "extraction_log.jsonl"

    @property
    def validation_failures_path(self) -> Path:
        return self.data_dir / "validation_failures.jsonl"

    @property
    def rendered_dir(self) -> Path:
        return self.data_dir / "rendered"


def load_config() -> Config:
    cfg = Config()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    return cfg
