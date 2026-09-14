"""Group audited-pass insights by topic into candidate destination notes
(design.md section 5). Destination is resolved per-insight in Stage 3
(destination.py) against the REAL vault tree, since Qwen (Stage 1) has
never seen the vault and was confirmed to guess nonexistent folder paths;
Qwen instead supplies topic_tags (REQ-16 revised), and grouping happens
by the resolved destination, not a model-guessed one.
"""

from dataclasses import dataclass, field


@dataclass
class FilingGroup:
    destination: str
    insight_ids: list[str] = field(default_factory=list)
    insights: list[dict] = field(default_factory=list)


def group_by_destination(insights_with_destinations: list[tuple[dict, str]]) -> list[FilingGroup]:
    """Takes (insight, resolved_destination) pairs -- callers compute the
    destination via destination.resolve_destination() first."""
    groups: dict[str, FilingGroup] = {}
    for insight, dest in insights_with_destinations:
        if dest not in groups:
            groups[dest] = FilingGroup(destination=dest)
        groups[dest].insight_ids.append(insight["insight_id"])
        groups[dest].insights.append(insight)
    return list(groups.values())
