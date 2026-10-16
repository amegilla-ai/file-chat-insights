"""CLI entrypoint (REQ-21). Phase 3 wires `status` and `extract`; Phase 4
adds `audit`; `file` is added in Phase 5 per tasks.md."""

import argparse
import logging
import sys

from chat_insights.config import load_config
from chat_insights.ledger import Ledger


def _cmd_status(args, cfg):
    ledger = Ledger(cfg.state_db_path)
    counts = ledger.status_counts()
    total = sum(counts.values())
    print(f"Total conversations tracked: {total}")
    for status in ["pending", "extracting", "extracted", "audited_pass", "audited_fail", "filed", "skipped", "error"]:
        print(f"  {status:15s} {counts.get(status, 0)}")
    ledger.close()


def _cmd_extract(args, cfg):
    from chat_insights.extraction.runner import run_extraction

    if args.concurrency is not None:
        cfg.concurrency = args.concurrency

    ledger = Ledger(cfg.state_db_path)
    result = run_extraction(cfg, ledger, limit=args.limit, force=args.force)
    print(f"Extraction run: {result}")
    ledger.close()


def _cmd_audit_prepare(args, cfg):
    """Prints the sampled batch with cited source text for Claude/a human to
    review (REQ-11/12). Verdicts are recorded separately via `audit record`."""
    from chat_insights.audit.runner import prepare_audit_batch

    presentations = prepare_audit_batch(cfg, run_id=args.run_id, sample_size=args.sample_size, seed=args.seed)

    if not presentations:
        print("No items to audit (no extraction_log rows for this run).")
        return

    print(f"Audit batch: {len(presentations)} items\n")
    for p in presentations:
        row = p.item.row
        print(f"--- {p.audit_id} [{p.item.item_kind}] conversation={p.item.conversation_uuid} ---")
        if p.item.item_kind == "insight":
            if row.get("insight_kind"):
                print("kind:", row["insight_kind"])
            if row.get("question"):
                print("question:", row["question"])
            print("statement:", row["statement"])
            if row.get("why_it_matters"):
                print("why_it_matters (check it follows from the conversation):", row["why_it_matters"])
            print("quote:", row["quote"])
        else:
            print("claim:", row["claim"])
            print("reason:", row["reason"])
            print("superseding_summary:", row["superseding_summary"])
        print("cited source text:")
        for key, text in p.cited_texts.items():
            print(f"  [{key}] {text[:400]}")
        print()


def _cmd_audit_record(args, cfg):
    from chat_insights.audit.runner import record_verdict
    from chat_insights.log_io import read_jsonl

    # Look up item_kind/conversation_uuid from the extraction log so the
    # caller only needs to pass the item id and verdict.
    item_kind = None
    conversation_uuid = None
    for row in read_jsonl(cfg.extraction_log_path):
        if row.get("insight_id") == args.item_id:
            item_kind, conversation_uuid = "insight", row["conversation_uuid"]
            break
        if row.get("exclusion_id") == args.item_id:
            item_kind, conversation_uuid = "exclusion", row["conversation_uuid"]
            break

    if item_kind is None:
        print(f"Error: item_id {args.item_id} not found in extraction log.")
        return

    ledger = Ledger(cfg.state_db_path)
    record_verdict(
        ledger,
        audit_id=args.audit_id,
        run_id=args.run_id,
        item_id=args.item_id,
        item_kind=item_kind,
        conversation_uuid=conversation_uuid,
        verdict=args.verdict,
        failure_reason=args.reason,
    )
    print(f"Recorded {args.verdict} for {args.item_id}")
    ledger.close()


def _cmd_audit_finish(args, cfg):
    """Computes the batch outcome from recorded verdicts and applies it to
    the ledger (REQ-13)."""
    from chat_insights.audit.runner import apply_batch_outcome, compute_batch_outcome

    ledger = Ledger(cfg.state_db_path)
    outcome = compute_batch_outcome(cfg, ledger, run_id=args.run_id)
    print(
        f"Batch outcome: {outcome.outcome} "
        f"(pass_rate={outcome.pass_rate:.0%}, {outcome.passed}/{outcome.total})"
    )
    if args.drop_failed:
        apply_batch_outcome(ledger, run_id=args.run_id, outcome=outcome, drop_failed=True)
        print(f"Every conversation advanced; {outcome.failed} rejected item(s) will not be filed.")
    elif outcome.outcome == "escalate":
        print("Escalating to user -- no conversations advanced. Review failures before retrying.")
    else:
        apply_batch_outcome(ledger, run_id=args.run_id, outcome=outcome)
        print("Ledger updated.")
    ledger.close()


def _cmd_file_prepare(args, cfg):
    """Surfaces each audited-pass insight with pre-filtered (not decided)
    duplicate and vault-match candidates, for Claude/a human to actually
    read and reason about a destination -- destination.py's old keyword-
    rule-table approach is gone; see filing/runner.py's module docstring
    for why. Nothing is decided here, only presented."""
    from chat_insights.filing.runner import gather_filing_candidates

    ledger = Ledger(cfg.state_db_path)
    candidates = gather_filing_candidates(cfg, ledger)
    ledger.close()

    if not candidates:
        print("Nothing to file (no audited_pass insights).")
        return

    print(f"{len(candidates)} insight(s) awaiting a filing decision.\n")
    for c in candidates:
        print(f"--- {c.insight_id} <- {c.conversation_name!r} ---")
        if c.insight_kind:
            print(f"  kind: {c.insight_kind}")
        if c.question:
            print(f"  question: {c.question}")
        print(f"  statement: {c.statement}")
        if c.why_it_matters:
            print(f"  why it matters: {c.why_it_matters}")
        print(f"  topic_tags: {c.topic_tags}")
        if c.duplicate_candidates:
            print("  possible duplicates in this batch (verify, don't assume):")
            for d in c.duplicate_candidates:
                print(f"    [{d.prefilter_score:.2f}] {d.other_insight_id}: {d.other_statement[:100]}")
        if c.vault_match_candidates:
            print("  possible existing vault matches (verify, don't assume):")
            for m in c.vault_match_candidates:
                print(f"    [{m.prefilter_score:.2f}] {m.file_path} (heading: {m.matched_heading})")
        print()

    print(
        "Next: for each insight, decide destination/action by reading the actual "
        "statement, the duplicate/match candidates above (verifying them, since "
        "these are pre-filter candidates not confirmed matches), and the real "
        "vault tree -- then record with `chat-insights file decide`."
    )


def _cmd_file_decide(args, cfg):
    from chat_insights.filing.runner import FilingDecision, record_decision

    record_decision(
        cfg,
        FilingDecision(
            insight_id=args.insight_id,
            destination=args.destination or "",
            frontmatter_style=args.frontmatter_style,
            reasoning=args.reasoning,
            action=args.action,
            merge_target=args.merge_target,
        ),
    )
    print(f"Recorded decision for {args.insight_id}: {args.action} -> {args.destination}")


def _cmd_file_execute(args, cfg):
    """REQ-14: shows what will be written (derived from already-recorded
    decisions) and requires --dry-run to be absent to actually write --
    real writes only happen after the operator has reviewed decisions
    recorded via `file decide`."""
    from chat_insights.filing.one_liners import pending_one_liners
    from chat_insights.filing.runner import (
        VAULT_ROOT,
        _load_audited_pass_insights,
        archived_ids,
        execute_filing,
        load_decisions,
    )

    ledger = Ledger(cfg.state_db_path)
    decisions = load_decisions(cfg)
    one_liners = pending_one_liners(
        VAULT_ROOT, _load_audited_pass_insights(cfg, ledger), archived_ids(decisions)
    )

    if not decisions and not one_liners:
        print("No decisions recorded yet -- run `file prepare` then `file decide` first.")
        ledger.close()
        return

    for page, items in one_liners.items():
        print(f"{len(items)} one-liner(s) to append to {page}:\n")
        for i in items:
            print(f"  - {i['statement']}")
        print()

    print(f"{len(decisions)} decision(s) recorded:\n")
    for d in decisions.values():
        print(f"[{d.action}] {d.destination or '(none)'} <- {d.insight_id}")
        print(f"  {d.reasoning}")
        print()

    if args.dry_run:
        print("(dry run -- nothing written)")
        ledger.close()
        return

    written = execute_filing(cfg, ledger)
    print(f"Wrote {len(written)} note(s):")
    for path in written:
        print(f"  {path}")
    ledger.close()


def main(argv=None):
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    parser = argparse.ArgumentParser(prog="chat-insights")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Show ledger status counts")
    p_status.set_defaults(func=_cmd_status)

    p_extract = sub.add_parser("extract", help="Run Stage 1 extraction (Qwen)")
    p_extract.add_argument("--limit", type=int, default=None, help="Max conversations to process")
    p_extract.add_argument("--force", action="store_true", help="Reprocess even if unchanged")
    p_extract.add_argument("--concurrency", type=int, default=None, help="Override worker count")
    p_extract.set_defaults(func=_cmd_extract)

    p_audit = sub.add_parser("audit", help="Stage 2 audit commands")
    audit_sub = p_audit.add_subparsers(dest="audit_command", required=True)

    p_audit_prepare = audit_sub.add_parser("prepare", help="Sample and present items for review")
    p_audit_prepare.add_argument("--run-id", default=None, help="Restrict to one extraction run")
    p_audit_prepare.add_argument("--sample-size", type=int, default=None)
    p_audit_prepare.add_argument("--seed", type=int, default=None, help="For reproducible sampling")
    p_audit_prepare.set_defaults(func=_cmd_audit_prepare)

    p_audit_record = audit_sub.add_parser("record", help="Record a verdict for one item")
    p_audit_record.add_argument("audit_id")
    p_audit_record.add_argument("--run-id", required=True)
    p_audit_record.add_argument("--item-id", required=True)
    p_audit_record.add_argument("verdict", choices=["pass", "fail"])
    p_audit_record.add_argument("--reason", default=None)
    p_audit_record.set_defaults(func=_cmd_audit_record)

    p_audit_finish = audit_sub.add_parser("finish", help="Compute and apply batch outcome")
    p_audit_finish.add_argument("--run-id", required=True)
    p_audit_finish.add_argument(
        "--drop-failed",
        action="store_true",
        help="Full item-by-item review: advance every conversation, never file rejected items",
    )
    p_audit_finish.set_defaults(func=_cmd_audit_finish)

    p_file = sub.add_parser("file", help="Stage 3 filing commands")
    file_sub = p_file.add_subparsers(dest="file_command", required=True)

    p_file_prepare = file_sub.add_parser("prepare", help="Show candidates awaiting a filing decision")
    p_file_prepare.set_defaults(func=_cmd_file_prepare)

    p_file_decide = file_sub.add_parser("decide", help="Record a destination decision for one insight")
    p_file_decide.add_argument("insight_id")
    p_file_decide.add_argument("action", choices=["create", "skip_duplicate", "merge_into_existing", "archive"])
    p_file_decide.add_argument("--destination", default=None, help="Vault-relative folder (required for create)")
    p_file_decide.add_argument("--frontmatter-style", choices=["legacy", "claude"], default="legacy")
    p_file_decide.add_argument("--reasoning", required=True, help="Why this destination/action -- required, not optional")
    p_file_decide.add_argument("--merge-target", default=None, help="Existing vault file path, if action is merge_into_existing")
    p_file_decide.set_defaults(func=_cmd_file_decide)

    p_file_execute = file_sub.add_parser("execute", help="Apply recorded decisions")
    p_file_execute.add_argument("--dry-run", action="store_true", help="Show what would be written without writing")
    p_file_execute.set_defaults(func=_cmd_file_execute)

    args = parser.parse_args(argv)
    cfg = load_config()
    args.func(args, cfg)


if __name__ == "__main__":
    sys.exit(main())
