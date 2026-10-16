"""SQLite ledger: per-conversation state, extraction runs, audit samples, filing log.

Schema per design.md section 2.1. Satisfies REQ-8 (durable ledger keyed by
uuid + content hash), REQ-9 (resumability), REQ-10 (state machine).
"""

import hashlib
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

# REQ-10: minimum required states.
STATUS_PENDING = "pending"
STATUS_EXTRACTING = "extracting"
STATUS_EXTRACTED = "extracted"
STATUS_AUDITED_PASS = "audited_pass"
STATUS_AUDITED_FAIL = "audited_fail"
STATUS_FILED = "filed"
STATUS_SKIPPED = "skipped"
STATUS_ERROR = "error"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_state (
    conversation_uuid   TEXT PRIMARY KEY,
    conversation_name   TEXT,
    source_type         TEXT NOT NULL,
    source_file         TEXT,
    content_hash        TEXT NOT NULL,
    message_count       INTEGER,
    project_uuid        TEXT,
    project_name        TEXT,
    created_at          TEXT,
    updated_at          TEXT,
    status              TEXT NOT NULL,
    extraction_run_id   TEXT,
    error_detail        TEXT,
    first_processed_at  TEXT,
    last_processed_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_conversation_state_status
    ON conversation_state(status);

CREATE TABLE IF NOT EXISTS extraction_runs (
    run_id                   TEXT PRIMARY KEY,
    started_at               TEXT,
    finished_at              TEXT,
    model_id                 TEXT,
    prompt_version           TEXT,
    concurrency              INTEGER,
    conversations_attempted  INTEGER DEFAULT 0,
    conversations_succeeded  INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audit_samples (
    audit_id           TEXT PRIMARY KEY,
    run_id              TEXT,
    item_id             TEXT,
    item_kind           TEXT,
    conversation_uuid   TEXT,
    verdict             TEXT,
    failure_reason      TEXT,
    audited_at          TEXT,
    audited_by          TEXT DEFAULT 'claude-code'
);

CREATE TABLE IF NOT EXISTS filing_log (
    insight_id  TEXT,
    vault_path  TEXT,
    action      TEXT,
    filed_at    TEXT,
    notes       TEXT
);
"""

_write_lock = threading.Lock()


def content_hash(messages: list[dict]) -> str:
    """sha256 over ordered (message_uuid, content_index, text) tuples.

    Order-sensitive and value-sensitive: any edit, reorder, or addition
    changes the hash, which is what drives REQ-8/REQ-9 reprocessing.
    """
    h = hashlib.sha256()
    for msg in messages:
        for idx, item in enumerate(msg.get("content_items", [])):
            h.update(msg["message_uuid"].encode("utf-8"))
            h.update(str(idx).encode("utf-8"))
            h.update((item.get("text") or "").encode("utf-8"))
    return h.hexdigest()


class Ledger:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        # check_same_thread=False: safe here because every write goes through
        # _write_lock, and sqlite3 connections may be shared across threads
        # for reads without issue.
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    @contextmanager
    def _cursor(self):
        with _write_lock:
            cur = self._conn.cursor()
            try:
                yield cur
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def upsert_conversation(
        self,
        *,
        conversation_uuid: str,
        conversation_name: str,
        source_type: str,
        source_file: str,
        content_hash_value: str,
        message_count: int,
        created_at: str | None,
        updated_at: str | None,
        project_uuid: str | None = None,
        project_name: str | None = None,
    ) -> str:
        """Insert or update a conversation row. Returns the resulting status.

        REQ-8/9: if the row exists and content_hash differs, status resets to
        pending (change detected -> reprocess). If it exists with the same
        hash, status is left untouched (already-done work is not redone).
        If it doesn't exist, it's inserted as pending.
        """
        with self._cursor() as cur:
            cur.execute(
                "SELECT status, content_hash FROM conversation_state WHERE conversation_uuid = ?",
                (conversation_uuid,),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """INSERT INTO conversation_state
                       (conversation_uuid, conversation_name, source_type, source_file,
                        content_hash, message_count, project_uuid, project_name,
                        created_at, updated_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        conversation_uuid,
                        conversation_name,
                        source_type,
                        source_file,
                        content_hash_value,
                        message_count,
                        project_uuid,
                        project_name,
                        created_at,
                        updated_at,
                        STATUS_PENDING,
                    ),
                )
                return STATUS_PENDING

            if row["content_hash"] != content_hash_value:
                cur.execute(
                    """UPDATE conversation_state
                       SET content_hash = ?, message_count = ?, status = ?,
                           conversation_name = ?, updated_at = ?,
                           error_detail = NULL
                       WHERE conversation_uuid = ?""",
                    (
                        content_hash_value,
                        message_count,
                        STATUS_PENDING,
                        conversation_name,
                        updated_at,
                        conversation_uuid,
                    ),
                )
                return STATUS_PENDING

            return row["status"]

    def set_status(
        self,
        conversation_uuid: str,
        status: str,
        *,
        extraction_run_id: str | None = None,
        error_detail: str | None = None,
        timestamp: str | None = None,
    ) -> None:
        with self._cursor() as cur:
            cur.execute(
                """UPDATE conversation_state
                   SET status = ?,
                       extraction_run_id = COALESCE(?, extraction_run_id),
                       error_detail = ?,
                       last_processed_at = COALESCE(?, last_processed_at),
                       first_processed_at = COALESCE(first_processed_at, ?)
                   WHERE conversation_uuid = ?""",
                (status, extraction_run_id, error_detail, timestamp, timestamp, conversation_uuid),
            )

    def get(self, conversation_uuid: str) -> sqlite3.Row | None:
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM conversation_state WHERE conversation_uuid = ?",
            (conversation_uuid,),
        )
        return cur.fetchone()

    def select_pending(self, limit: int | None = None) -> list[sqlite3.Row]:
        """REQ-9: conversations needing (re)processing."""
        cur = self._conn.cursor()
        sql = "SELECT * FROM conversation_state WHERE status IN (?, ?) ORDER BY created_at"
        params: list = [STATUS_PENDING, STATUS_ERROR]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        cur.execute(sql, params)
        return cur.fetchall()

    def reset_for_reprocessing(self) -> int:
        """`extract --force`: send every not-yet-filed conversation back to
        pending. Filed ones are left alone so notes already in the vault
        are not duplicated."""
        cur = self._conn.cursor()
        cur.execute(
            "UPDATE conversation_state SET status = ? WHERE status NOT IN (?, ?)",
            (STATUS_PENDING, STATUS_PENDING, STATUS_FILED),
        )
        self._conn.commit()
        return cur.rowcount

    def status_counts(self) -> dict[str, int]:
        cur = self._conn.cursor()
        cur.execute("SELECT status, COUNT(*) as n FROM conversation_state GROUP BY status")
        return {r["status"]: r["n"] for r in cur.fetchall()}

    def start_run(self, run_id: str, *, started_at: str, model_id: str, prompt_version: str, concurrency: int) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO extraction_runs
                   (run_id, started_at, model_id, prompt_version, concurrency)
                   VALUES (?, ?, ?, ?, ?)""",
                (run_id, started_at, model_id, prompt_version, concurrency),
            )

    def finish_run(self, run_id: str, *, finished_at: str, attempted: int, succeeded: int) -> None:
        with self._cursor() as cur:
            cur.execute(
                """UPDATE extraction_runs
                   SET finished_at = ?, conversations_attempted = ?, conversations_succeeded = ?
                   WHERE run_id = ?""",
                (finished_at, attempted, succeeded, run_id),
            )

    def record_audit(
        self,
        *,
        audit_id: str,
        run_id: str,
        item_id: str,
        item_kind: str,
        conversation_uuid: str,
        verdict: str,
        failure_reason: str | None,
        audited_at: str,
    ) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO audit_samples
                   (audit_id, run_id, item_id, item_kind, conversation_uuid,
                    verdict, failure_reason, audited_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (audit_id, run_id, item_id, item_kind, conversation_uuid, verdict, failure_reason, audited_at),
            )

    def record_filing(self, *, insight_id: str, vault_path: str, action: str, filed_at: str, notes: str = "") -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO filing_log (insight_id, vault_path, action, filed_at, notes)
                   VALUES (?, ?, ?, ?, ?)""",
                (insight_id, vault_path, action, filed_at, notes),
            )

    def close(self) -> None:
        self._conn.close()
