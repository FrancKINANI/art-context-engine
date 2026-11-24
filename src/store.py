"""Persistence: answers are permalinks, so they have to outlive the request.

SQLite because the MVP needs durable documents and nothing else: no migrations
framework, no connection pool, no ORM. Every payload is the model's JSON, so the
store cannot drift from the schema — and when a model changes, old rows fail
loudly on read instead of silently returning half an object.

Pack notes:
* `sources` are stored per answer, because the rights determination at the time
  of publication is part of the record. Re-resolving a licence years later must
  not rewrite what a published document was allowed to show.
* Annotations are private (§3.8), which is enforced here: every row carries an
  owner and every read filters on it. "Private" that the API does not check is a
  promise, not a property.
* Accounts, one-time sign-in tokens and processed Stripe event ids live here too.
  WAL mode + a busy timeout keep concurrent reads from failing under uvicorn's
  thread pool; writes are serialized by the database, which is honest for the
  MVP's volume.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from src.config import DATA_DIR
from src.documents import DocumentVersion, EditRefused, WorkDocument
from src.models import (
    Annotation,
    Answer,
    ContextPack,
    Contribution,
    Feedback,
    Source,
    Work,
)

DB_PATH = DATA_DIR / "runtime" / "ace.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answers (
    id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL,
    parent_id TEXT,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS packs (
    answer_id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    answer_id TEXT NOT NULL,
    id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (answer_id, id)
);
CREATE TABLE IF NOT EXISTS works (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY,
    answer_id TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contributions (
    id TEXT PRIMARY KEY,
    answer_id TEXT NOT NULL,
    author TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS endorsements (
    answer_id TEXT NOT NULL,
    visitor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (answer_id, visitor)
);
CREATE TABLE IF NOT EXISTS handles (
    author TEXT PRIMARY KEY,
    handle TEXT NOT NULL COLLATE NOCASE UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS annotations (
    id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_answers_work ON answers(work_id);
CREATE TABLE IF NOT EXISTS work_documents (
    work_id TEXT PRIMARY KEY,
    updated_at TEXT NOT NULL,
    current_version_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_versions (
    id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    author TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_versions_work ON work_versions(work_id);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    plan TEXT NOT NULL DEFAULT 'free',
    email_verified INTEGER NOT NULL DEFAULT 0,
    stripe_customer_id TEXT,
    stripe_subscription_id TEXT,
    subscription_status TEXT,
    current_period_end TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_tokens (
    token_hash TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS stripe_events (
    id TEXT PRIMARY KEY,
    received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    user_id TEXT NOT NULL,
    period TEXT NOT NULL,
    answers INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, period)
);
CREATE TABLE IF NOT EXISTS ledgers (
    answer_id TEXT PRIMARY KEY,
    checked_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS digests (
    work_id TEXT PRIMARY KEY,
    checked_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
"""

#: Columns added after the first deploy. `_migrate` applies the ones a given
#: database is missing, so an existing `ace.sqlite3` keeps its rows.
_ADDED_COLUMNS = {
    "users": {"email_verified": "INTEGER NOT NULL DEFAULT 0"},
    "annotations": {"owner": "TEXT NOT NULL DEFAULT ''"},
    "contributions": {"created_at": "TEXT NOT NULL DEFAULT ''"},
}


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        for table, columns in _ADDED_COLUMNS.items():
            present = {
                row[1] for row in self._conn.execute(f"PRAGMA table_info({table})")
            }
            for name, ddl in columns.items():
                if name not in present:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        # Old annotations had no owner; they were local-only and cannot be
        # attributed now. Leaving them owned by '' keeps them unreachable rather
        # than handing them to the next visitor.
        self._conn.execute("UPDATE annotations SET owner='' WHERE owner IS NULL")
        # Indexed after the migration: on an existing database the `owner`
        # column only exists once the ALTER above has run.
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_target ON annotations(target_id, owner)"
        )

    # ── answers ───────────────────────────────────────────────────────────

    def save(self, answer: Answer, pack: ContextPack, sources: dict[str, Source]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO answers (id, work_id, parent_id, created_at, payload)"
                " VALUES (?,?,?,?,?)",
                (answer.id, answer.work_id, answer.parent_id,
                 answer.generated_at.isoformat(), answer.model_dump_json()),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO packs (answer_id, work_id, payload) VALUES (?,?,?)",
                (answer.id, pack.work_id, pack.model_dump_json()),
            )
            for source in sources.values():
                self._conn.execute(
                    "INSERT OR REPLACE INTO sources (answer_id, id, payload) VALUES (?,?,?)",
                    (answer.id, source.id, source.model_dump_json()),
                )
            self._conn.commit()

    def answer(self, answer_id: str) -> Answer | None:
        row = self._conn.execute(
            "SELECT payload FROM answers WHERE id=?", (answer_id,)
        ).fetchone()
        return Answer.model_validate_json(row[0]) if row else None

    def pack(self, answer_id: str) -> ContextPack | None:
        row = self._conn.execute(
            "SELECT payload FROM packs WHERE answer_id=?", (answer_id,)
        ).fetchone()
        return ContextPack.model_validate_json(row[0]) if row else None

    def sources(self, answer_id: str) -> dict[str, Source]:
        rows = self._conn.execute(
            "SELECT id, payload FROM sources WHERE answer_id=?", (answer_id,)
        ).fetchall()
        return {sid: Source.model_validate_json(payload) for sid, payload in rows}

    # ── evidence ledger ──────────────────────────────────────────────────

    def save_ledger(self, ledger) -> None:
        """One row per document: the latest pass is the current truth.

        A ledger is not history. `work_versions` keeps the history of what was
        said; this keeps the answer to "is it still true?", and yesterday's
        answer to that question has no readers.
        """
        checked_at = (ledger.checked_at or datetime.now(timezone.utc)).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO ledgers (answer_id, checked_at, payload)"
                " VALUES (?,?,?)",
                (ledger.answer_id, checked_at, ledger.model_dump_json()),
            )
            self._conn.commit()

    def ledger(self, answer_id: str):
        from src.evidence import Ledger

        row = self._conn.execute(
            "SELECT payload FROM ledgers WHERE answer_id=?", (answer_id,)
        ).fetchone()
        return Ledger.model_validate_json(row[0]) if row else None

    # ── drift digest (one per work, latest pass) ─────────────────────────

    def save_digest(self, digest) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO digests (work_id, checked_at, payload)"
                " VALUES (?,?,?)",
                (digest.work_id, digest.checked_at.isoformat(),
                 digest.model_dump_json()),
            )
            self._conn.commit()

    def digest(self, work_id: str):
        from src.nightly import Digest

        row = self._conn.execute(
            "SELECT payload FROM digests WHERE work_id=?", (work_id,)
        ).fetchone()
        return Digest.model_validate_json(row[0]) if row else None

    def children(self, answer_id: str) -> list[Answer]:
        rows = self._conn.execute(
            "SELECT payload FROM answers WHERE parent_id=? ORDER BY created_at", (answer_id,)
        ).fetchall()
        return [Answer.model_validate_json(r[0]) for r in rows]

    def save_work(self, work: Work) -> Work:
        """A work resolved online, kept so its documents still render later.

        Without this, an answer would outlive the only copy of the work it is
        about, and the page would fall back to "Document" for ever.
        """
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO works (id, created_at, payload) VALUES (?,?,?)",
                (work.id, datetime.now().isoformat(timespec="seconds"),
                 work.model_dump_json()),
            )
            self._conn.commit()
        return work

    def work(self, work_id: str) -> Work | None:
        row = self._conn.execute(
            "SELECT payload FROM works WHERE id=?", (work_id,)
        ).fetchone()
        return Work.model_validate_json(row[0]) if row else None

    def works(self, limit: int = 500) -> list[Work]:
        rows = self._conn.execute(
            "SELECT payload FROM works ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [Work.model_validate_json(r[0]) for r in rows]

    # ── work documents (§3.9) ─────────────────────────────────────────────

    def save_document(self, document: WorkDocument) -> None:
        """Append the versions that are new; refuse to rewrite one that exists.

        The row is the record. `INSERT OR REPLACE` here would make an accidental
        id collision silently rewrite history, so the insert is plain and a
        reused id is compared: identical means the save is a no-op, different
        means `EditRefused` and the transaction is rolled back.
        """
        with self._lock:
            try:
                for version in document.versions:
                    if version.work.id != document.work_id:
                        raise EditRefused(
                            f"version {version.id} is about {version.work.id},"
                            f" document is about {document.work_id}"
                        )
                    row = self._conn.execute(
                        "SELECT payload FROM work_versions WHERE id=?", (version.id,)
                    ).fetchone()
                    if row is not None:
                        if DocumentVersion.model_validate_json(row[0]) != version:
                            raise EditRefused(
                                f"version {version.id} already exists with other content"
                            )
                        continue
                    self._conn.execute(
                        "INSERT INTO work_versions (id, work_id, created_at, author, payload)"
                        " VALUES (?,?,?,?,?)",
                        (version.id, document.work_id, version.created_at.isoformat(),
                         version.author, version.model_dump_json()),
                    )
                head = document.current
                self._conn.execute(
                    "INSERT INTO work_documents (work_id, updated_at, current_version_id)"
                    " VALUES (?,?,?)"
                    " ON CONFLICT(work_id) DO UPDATE SET"
                    " updated_at=excluded.updated_at,"
                    " current_version_id=excluded.current_version_id",
                    (document.work_id, datetime.now().isoformat(timespec="seconds"),
                     head.id if head is not None else ""),
                )
            except EditRefused:
                self._conn.rollback()
                raise
            self._conn.commit()

    def document(self, work_id: str) -> WorkDocument | None:
        """Every version of one work's document, in the order it was written."""
        rows = self._conn.execute(
            "SELECT payload FROM work_versions WHERE work_id=? ORDER BY rowid", (work_id,)
        ).fetchall()
        if not rows:
            return None
        document = WorkDocument(work_id=work_id)
        for (payload,) in rows:
            document.add(DocumentVersion.model_validate_json(payload))
        return document

    def document_version(self, version_id: str) -> DocumentVersion | None:
        row = self._conn.execute(
            "SELECT payload FROM work_versions WHERE id=?", (version_id,)
        ).fetchone()
        return DocumentVersion.model_validate_json(row[0]) if row else None

    def recent(self, limit: int = 12) -> list[Answer]:
        """Newest documents across every work.

        The index used to ask each registry work in turn; that stops working the
        moment a work is resolved online, and it is the wrong query anyway.
        """
        rows = self._conn.execute(
            "SELECT payload FROM answers ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [Answer.model_validate_json(r[0]) for r in rows]

    def feedback_count(self, answer_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM feedback WHERE answer_id=?", (answer_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    def by_work(self, work_id: str, limit: int = 20) -> list[Answer]:
        rows = self._conn.execute(
            "SELECT payload FROM answers WHERE work_id=? ORDER BY created_at DESC LIMIT ?",
            (work_id, limit),
        ).fetchall()
        return [Answer.model_validate_json(r[0]) for r in rows]

    # ── feedback / annotations ────────────────────────────────────────────

    def add_feedback(self, feedback: Feedback) -> Feedback:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO feedback (id, answer_id, payload) VALUES (?,?,?)",
                (feedback.id, feedback.answer_id, feedback.model_dump_json()),
            )
            self._conn.commit()
        return feedback

    # ── contributions ─────────────────────────────────────────────────────

    def add_contribution(self, contribution: Contribution) -> Contribution:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO contributions "
                "(id, answer_id, author, status, created_at, payload) "
                "VALUES (?,?,?,?,?,?)",
                (contribution.id, contribution.answer_id, contribution.author,
                 contribution.status.value,
                 contribution.created_at.isoformat(timespec="seconds"),
                 contribution.model_dump_json()),
            )
            self._conn.commit()
        return contribution

    def contributions_for(
        self, answer_id: str, *, accepted_only: bool = True
    ) -> list[Contribution]:
        sql = "SELECT payload FROM contributions WHERE answer_id=?"
        params: tuple = (answer_id,)
        if accepted_only:
            sql += " AND status=?"
            params += ("ACCEPTED",)
        rows = self._conn.execute(sql + " ORDER BY created_at ASC", params).fetchall()
        return [Contribution.model_validate_json(r[0]) for r in rows]

    def contributions_by(self, author: str) -> list[Contribution]:
        rows = self._conn.execute(
            "SELECT payload FROM contributions WHERE author=? ORDER BY created_at DESC",
            (author,),
        ).fetchall()
        return [Contribution.model_validate_json(r[0]) for r in rows]

    def accepted_count(self, author: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM contributions WHERE author=? AND status=?",
            (author, "ACCEPTED"),
        ).fetchone()
        return int(row[0]) if row else 0

    def endorsements_received(self, author: str) -> int:
        """Endorsements on the documents this person contributed to.

        Counted per (document, visitor): joining contributions to endorsements
        directly multiplies a document's endorsements by the number of accepted
        notes its contributor wrote, which would reward one person twice for
        two notes on the same page.
        """
        row = self._conn.execute(
            "SELECT COUNT(*) FROM ("
            "  SELECT DISTINCT e.answer_id, e.visitor FROM endorsements e"
            "  JOIN contributions c ON c.answer_id = e.answer_id"
            "  WHERE c.author=? AND c.status=?"
            ")",
            (author, "ACCEPTED"),
        ).fetchone()
        return int(row[0]) if row else 0

    def answers_with_readings(self) -> set[str]:
        """Documents a reader has already added a verified note to.

        A refusal stops being unanswered the moment someone supplies a sourced
        reading, even though the engine still cannot quote one itself.
        """
        rows = self._conn.execute(
            "SELECT DISTINCT answer_id FROM contributions WHERE status=?",
            ("ACCEPTED",),
        ).fetchall()
        return {str(row[0]) for row in rows}

    # ── handles ───────────────────────────────────────────────────────────
    #
    # A visitor id is a cookie; a handle is a person someone can cite. It is
    # unique case-insensitively, because two "Marie"s on one page would make the
    # attribution of a margin note worthless, and it is chosen by its owner only
    # — the route checks that the visitor *is* the author before writing here.

    def set_handle(self, author: str, handle: str) -> bool:
        """Claim or rename. False when another reader already holds the name."""
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO handles (author, handle, created_at) VALUES (?,?,?) "
                    "ON CONFLICT(author) DO UPDATE SET handle=excluded.handle",
                    (author, handle, datetime.now().isoformat(timespec="seconds")),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                # The only unique constraint here is the handle itself.
                self._conn.rollback()
                return False
        return True

    def handle_for(self, author: str) -> str | None:
        row = self._conn.execute(
            "SELECT handle FROM handles WHERE author=?", (author,)
        ).fetchone()
        return str(row[0]) if row else None

    def handles(self, authors: list[str]) -> dict[str, str]:
        """The names for one page, in one query, so a margin is not N lookups."""
        if not authors:
            return {}
        marks = ",".join("?" * len(authors))
        rows = self._conn.execute(
            f"SELECT author, handle FROM handles WHERE author IN ({marks})",
            tuple(authors),
        ).fetchall()
        return {row[0]: row[1] for row in rows}

    # ── endorsements ──────────────────────────────────────────────────────
    #
    # A separate table from feedback on purpose. Feedback is a verdict on the
    # answer ("it missed"); an endorsement is a person putting their name to it
    # ("this is right, and I will say so"). They drive different decisions, and
    # the endorsement is the one that can become a reputation later.

    def endorse(self, answer_id: str, visitor: str) -> int:
        """One person, one endorsement. Repeating it is not twice the support."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO endorsements (answer_id, visitor, created_at) "
                "VALUES (?,?,?)",
                (answer_id, visitor, datetime.now().isoformat(timespec="seconds")),
            )
            self._conn.commit()
        return self.endorsement_count(answer_id)

    def endorsement_count(self, answer_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM endorsements WHERE answer_id=?", (answer_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    def has_endorsed(self, answer_id: str, visitor: str | None) -> bool:
        if not visitor:
            return False
        row = self._conn.execute(
            "SELECT 1 FROM endorsements WHERE answer_id=? AND visitor=?",
            (answer_id, visitor),
        ).fetchone()
        return row is not None

    def feedback_for(self, answer_id: str) -> list[Feedback]:
        rows = self._conn.execute(
            "SELECT payload FROM feedback WHERE answer_id=?", (answer_id,)
        ).fetchall()
        return [Feedback.model_validate_json(r[0]) for r in rows]

    # ── accounts / billing ───────────────────────────────────────────────

    def upsert_user(self, email: str, *, verified: bool = False) -> dict:
        email = email.strip().lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE email=?", (email,)
            ).fetchone()
            if row is None:
                # Opaque id: deriving it from the address let anyone predict
                # another customer's identifier.
                user_id = f"usr_{secrets.token_hex(12)}"
                self._conn.execute(
                    "INSERT INTO users (id, email, plan, email_verified, created_at)"
                    " VALUES (?,?,?,?,?)",
                    (user_id, email, "free", int(verified),
                     datetime.now(timezone.utc).isoformat()),
                )
            elif verified:
                self._conn.execute(
                    "UPDATE users SET email_verified=1 WHERE email=?", (email,)
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM users WHERE email=?", (email,)
            ).fetchone()
        return self._row_to_user(row)

    def user(self, user_id: str) -> dict | None:
        row = self._conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return self._row_to_user(row) if row else None

    def user_by_email(self, email: str) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE email=?", (email.strip().lower(),)
        ).fetchone()
        return self._row_to_user(row) if row else None

    def user_by_customer(self, customer_id: str) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE stripe_customer_id=?", (customer_id,)
        ).fetchone()
        return self._row_to_user(row) if row else None

    def update_subscription(
        self,
        user_id: str,
        *,
        plan: str | None = None,
        customer_id: str | None = None,
        subscription_id: str | None = None,
        status: str | None = None,
        period_end: str | None = None,
    ) -> None:
        updates = {
            "plan": plan,
            "stripe_customer_id": customer_id,
            "stripe_subscription_id": subscription_id,
            "subscription_status": status,
            "current_period_end": period_end,
        }
        fields = {k: v for k, v in updates.items() if v is not None}
        if not fields:
            return
        assignments = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE users SET {assignments} WHERE id=?",
                (*fields.values(), user_id),
            )
            self._conn.commit()

    # ── one-time sign-in tokens ───────────────────────────────────────────

    def create_login_token(self, token_hash: str, email: str, expires_at: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO login_tokens (token_hash, email, expires_at, used)"
                " VALUES (?,?,?,0)",
                (token_hash, email.strip().lower(), expires_at),
            )
            # Expired rows are worthless; pruning here keeps the table bounded
            # without a scheduler.
            self._conn.execute(
                "DELETE FROM login_tokens WHERE expires_at < ?",
                (datetime.now(timezone.utc).isoformat(),),
            )
            self._conn.commit()

    def consume_login_token(self, token_hash: str) -> str | None:
        """Atomically burn a token and return its email, or None."""
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            row = self._conn.execute(
                "SELECT email FROM login_tokens"
                " WHERE token_hash=? AND used=0 AND expires_at >= ?",
                (token_hash, now),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE login_tokens SET used=1 WHERE token_hash=?", (token_hash,)
            )
            self._conn.commit()
        return row[0]

    # ── Stripe event idempotency ──────────────────────────────────────────

    def mark_event(self, event_id: str) -> bool:
        """True the first time an event id is seen, False on replay."""
        if not event_id:
            return True
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO stripe_events (id, received_at) VALUES (?,?)",
                    (event_id, datetime.now(timezone.utc).isoformat()),
                )
            except sqlite3.IntegrityError:
                return False
            self._conn.commit()
        return True

    def event_seen(self, event_id: str) -> bool:
        if not event_id:
            return False
        row = self._conn.execute(
            "SELECT 1 FROM stripe_events WHERE id=?", (event_id,)
        ).fetchone()
        return row is not None

    def usage(self, user_id: str | None, period: str) -> int:
        row = self._conn.execute(
            "SELECT answers FROM usage WHERE user_id=? AND period=?",
            (user_id or "anon", period),
        ).fetchone()
        return int(row[0]) if row else 0

    def record_usage(self, user_id: str, period: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage (user_id, period, answers) VALUES (?,?,1)"
                " ON CONFLICT(user_id, period) DO UPDATE SET answers = answers + 1",
                (user_id, period),
            )
            self._conn.commit()

    @staticmethod
    def _row_to_user(row) -> dict:
        # By name, not position: a column added by `_migrate` is appended to the
        # table, so positional mapping silently shifts every field after it.
        return {
            key: row[key]
            for key in (
                "id", "email", "plan", "email_verified", "stripe_customer_id",
                "stripe_subscription_id", "subscription_status",
                "current_period_end", "created_at",
            )
        }

    def add_annotation(self, annotation: Annotation, owner: str) -> Annotation:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO annotations (id, target_type, target_id, owner, payload)"
                " VALUES (?,?,?,?,?)",
                (annotation.id, annotation.target_type, annotation.target_id, owner,
                 annotation.model_dump_json()),
            )
            self._conn.commit()
        return annotation

    def annotations_for(self, target_id: str, owner: str) -> list[Annotation]:
        if not owner:
            return []
        rows = self._conn.execute(
            "SELECT payload FROM annotations WHERE target_id=? AND owner=?",
            (target_id, owner),
        ).fetchall()
        return [Annotation.model_validate_json(r[0]) for r in rows]


_STORE: Store | None = None


def get_store(path: Path | None = None) -> Store:
    global _STORE
    if _STORE is None or path is not None:
        _STORE = Store(path)
    return _STORE
