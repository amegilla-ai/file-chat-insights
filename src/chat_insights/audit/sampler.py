"""Stratified sampling for Stage 2 audits (design.md section 4, REQ-11).

Weights toward:
  - low-confidence insights (Qwen itself was less sure)
  - conversations that also produced exclusions (the highest-risk
    "starts one place, ends another" case, since reconciliation logic
    is exactly what's being tested)
plus a random control group so the audit isn't blind to error classes
that don't correlate with either signal.
"""

import random
from dataclasses import dataclass

from chat_insights.log_io import read_jsonl
from chat_insights.config import Config


@dataclass
class SampleItem:
    item_id: str
    item_kind: str  # "insight" | "exclusion"
    conversation_uuid: str
    row: dict


def _load_rows_for_run(cfg: Config, run_id: str | None) -> list[dict]:
    rows = list(read_jsonl(cfg.extraction_log_path))
    if run_id is not None:
        rows = [r for r in rows if r.get("run_id") == run_id]
    return rows


def sample_for_audit(
    cfg: Config,
    *,
    run_id: str | None = None,
    sample_size: int | None = None,
    seed: int | None = None,
) -> list[SampleItem]:
    """REQ-11: build a stratified sample of insights/exclusions to audit.

    sample_size defaults to min(all items, max(15, ceil(5% of insights)))
    per design.md section 4. Pass a seed for reproducible sampling in tests.
    """
    rng = random.Random(seed)
    rows = _load_rows_for_run(cfg, run_id)

    insight_rows = [r for r in rows if r["kind"] == "insight"]
    exclusion_rows = [r for r in rows if r["kind"] == "exclusion"]

    if sample_size is None:
        sample_size = max(15, -(-len(insight_rows) * 5 // 100))  # ceil(5%)
    total_items = len(insight_rows) + len(exclusion_rows)
    sample_size = min(sample_size, total_items)

    if sample_size == 0:
        return []

    # Conversations that produced at least one exclusion -- the highest-risk
    # "reconciliation" case per design.md section 4.
    convos_with_exclusions = {r["conversation_uuid"] for r in exclusion_rows}

    low_confidence = [r for r in insight_rows if r.get("confidence") != "high"]
    high_risk = [r for r in insight_rows if r["conversation_uuid"] in convos_with_exclusions]
    remaining_pool = [r for r in insight_rows if r not in low_confidence and r not in high_risk]

    selected: list[dict] = []
    selected_ids: set[str] = set()

    def _take(pool: list[dict], n: int):
        candidates = [r for r in pool if r["insight_id"] not in selected_ids]
        rng.shuffle(candidates)
        for r in candidates[:n]:
            selected.append(r)
            selected_ids.add(r["insight_id"])

    # Roughly: 40% low-confidence, 30% high-risk (exclusion-adjacent),
    # 30% random control -- weighting is a design choice, not a hard
    # requirement; adjust via these ratios if real audit results suggest a
    # different split is more useful.
    n_low_conf = round(sample_size * 0.4)
    n_high_risk = round(sample_size * 0.3)
    n_random = sample_size - n_low_conf - n_high_risk

    _take(low_confidence, n_low_conf)
    _take(high_risk, n_high_risk)
    _take(insight_rows, n_random)

    # Fill any shortfall (e.g. small batches with few low-confidence items)
    # from the general insight pool so we still return sample_size items
    # when enough insights exist.
    if len(selected) < sample_size:
        _take(insight_rows, sample_size - len(selected))

    # Always include exclusion rows up to remaining budget -- exclusions are
    # exactly what REQ-5's auditability requirement is about.
    remaining_budget = max(0, sample_size - len(selected))
    exclusion_sample = list(exclusion_rows)
    rng.shuffle(exclusion_sample)
    exclusion_sample = exclusion_sample[:remaining_budget]

    items = [
        SampleItem(r["insight_id"], "insight", r["conversation_uuid"], r) for r in selected
    ] + [
        SampleItem(r["exclusion_id"], "exclusion", r["conversation_uuid"], r)
        for r in exclusion_sample
    ]
    return items
