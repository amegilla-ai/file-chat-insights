"""A vault-root page listing every file the pipeline has filed into, grouped
by folder. Regenerated in full from the ledger's filing_log after each
`file execute`, so it never drifts from what was actually written.
"""

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from chat_insights.ledger import Ledger

FILED_PAGES_PAGE = "Chat Insights - Filed Pages.md"


def render_filed_pages(ledger: Ledger, vault_root: Path) -> str:
    cur = ledger._conn.cursor()
    cur.execute(
        "SELECT vault_path, COUNT(*) AS n, MIN(filed_at) AS first, MAX(filed_at) AS last "
        "FROM filing_log GROUP BY vault_path"
    )
    rows = cur.fetchall()

    by_folder: dict[str, list] = defaultdict(list)
    for r in rows:
        folder, _, name = r["vault_path"].rpartition("/")
        by_folder[folder].append((name, r))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    total = sum(r["n"] for r in rows)
    lines = [
        "---",
        "title: Chat Insights - Filed Pages",
        f"updated: {now}",
        "---",
        "",
        f"Every vault file the chat-insights pipeline has filed into: {len(rows)} files, "
        f"{total} insights. Regenerated after each filing run -- edits here are overwritten.",
    ]
    for folder in sorted(by_folder):
        lines += ["", f"## {folder or '(vault root)'}", ""]
        for name, r in sorted(by_folder[folder], key=lambda x: x[0].lower()):
            link = r["vault_path"].removesuffix(".md")
            count = f" -- {r['n']} insights" if r["n"] > 1 else ""
            missing = "" if (vault_root / r["vault_path"]).exists() else " -- *(file no longer in vault)*"
            lines.append(f"- [[{link}|{name.removesuffix('.md')}]]{count} (filed {r['last'][:10]}){missing}")
    return "\n".join(lines) + "\n"


def write_filed_pages(ledger: Ledger, vault_root: Path) -> Path:
    path = vault_root / FILED_PAGES_PAGE
    path.write_text(render_filed_pages(ledger, vault_root), encoding="utf-8")
    return path
