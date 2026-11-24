"""The nightly pass, and the drift it finds.

A document's ledger answers "is this still true?" for one reader who clicked.
This job asks it for every document, every night, and compares the answer with
the last one: what a source stopped saying, what it started saying again, and
which page went dark. The result is a digest per work — the reason to come back
to an instrument rather than to a search box.

    python -m src.nightly                 # every document, one pass
    python -m src.nightly --work beethoven-op111
    python -m src.nightly --limit 50 --budget 90

Scheduling is `deploy/ace-nightly.timer`; the job is the same code either way,
so a digest can always be reproduced by hand.

Two things keep a pass honest and cheap:

* pages are cached across documents, so the same Wikipedia article is fetched
  once however many documents quote it;
* only *transitions* are reported. A first pass sets the baseline and is not
  news; a claim that held yesterday and holds today is not a digest entry.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field

from src import evidence
from src.models import Answer
from src.evidence import CheckStatus, Ledger


class DriftKind(str, Enum):
    LOST = "LOST"                # held, then the page stopped containing it
    RECOVERED = "RECOVERED"      # gone or unreadable, then it came back
    REWORDED = "REWORDED"        # same claim, edited wording
    UNREACHABLE = "UNREACHABLE"  # the page stopped answering


class DriftEvent(BaseModel):
    """One claim whose standing changed between two passes."""

    kind: DriftKind
    at: datetime
    work_id: str
    answer_id: str
    question: str = ""
    claim_id: str
    text: str
    source_title: str = ""
    source_url: str | None = None
    was: str = ""
    now: str = ""


class Digest(BaseModel):
    """What one pass found for one work."""

    work_id: str
    checked_at: datetime
    documents: int = 0
    claims: int = 0
    holding: int = 0
    broken: int = 0            # claims that stand changed right now
    events: list[DriftEvent] = Field(default_factory=list)

    @property
    def by_kind(self) -> dict[DriftKind, list[DriftEvent]]:
        out: dict[DriftKind, list[DriftEvent]] = {kind: [] for kind in DriftKind}
        for event in self.events:
            out[event.kind].append(event)
        return out


def changes(old: Ledger | None, new: Ledger, answer: Answer) -> list[DriftEvent]:
    """The differences a reader would want told, and nothing else.

    Statuses are compared per claim, not per document: a document whose count
    stays at "5 of 6 hold" can still have lost one claim and recovered another,
    and averaging that away would hide the only interesting event.
    """
    if old is None:
        return []                      # first pass: this is the baseline
    previous = {check.claim_id: check for check in old.checks}
    at = new.checked_at or datetime.now(timezone.utc)
    events: list[DriftEvent] = []

    for check in new.checks:
        before = previous.get(check.claim_id)
        if before is None or before.status is check.status:
            continue
        kind = _kind(before.status, check.status)
        if kind is None:
            continue
        events.append(DriftEvent(
            kind=kind,
            at=at,
            work_id=answer.work_id,
            answer_id=answer.id,
            question=answer.question,
            claim_id=check.claim_id,
            text=check.text,
            source_title=check.source_title,
            source_url=check.source_url,
            was=before.status.value,
            now=check.status.value,
        ))
    return events


def _kind(before: CheckStatus, now: CheckStatus) -> DriftKind | None:
    if before.holds and now is CheckStatus.CHANGED:
        return DriftKind.LOST
    if before.holds and now is CheckStatus.REWORDED:
        return DriftKind.REWORDED
    if before.holds and now is CheckStatus.UNREACHABLE:
        return DriftKind.UNREACHABLE
    if before in (CheckStatus.CHANGED, CheckStatus.UNREACHABLE) and now.holds:
        return DriftKind.RECOVERED
    return None


@dataclass
class Report:
    documents: int = 0
    claims: int = 0
    events: int = 0
    works: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    def line(self) -> str:
        return (
            f"{self.documents} documents, {self.claims} claims, "
            f"{self.events} changes across {self.works} works"
            + (f", {self.skipped} skipped" if self.skipped else "")
        )


def run(
    store,
    *,
    limit: int = 200,
    backend=None,
    cache: dict | None = None,
    budget: float = 120.0,
    work_id: str | None = None,
) -> Report:
    """One pass over the documents. Writes a digest for every work it touches."""
    if backend is None:
        from src.retrieval.http import get_backend

        backend = get_backend()
    shared: dict = cache if cache is not None else {}

    answers = store.by_work(work_id, limit=limit) if work_id else store.recent(limit)
    report = Report()
    by_work: dict[str, Digest] = {}

    for answer in answers:
        old = store.ledger(answer.id)
        new = evidence.run(
            store, answer.id, backend, cache=shared, budget=budget,
        )
        if new is None:
            report.skipped += 1
            continue
        found = changes(old, new, answer)

        digest = by_work.get(answer.work_id)
        if digest is None:
            digest = Digest(
                work_id=answer.work_id,
                checked_at=new.checked_at or datetime.now(timezone.utc),
            )
            by_work[answer.work_id] = digest
        digest.documents += 1
        digest.claims += new.total
        digest.holding += new.held
        digest.broken += sum(
            1 for check in new.checks if check.status is CheckStatus.CHANGED
        )
        digest.checked_at = new.checked_at or digest.checked_at
        digest.events.extend(found)

        report.documents += 1
        report.claims += new.total
        report.events += len(found)

    for digest in by_work.values():
        store.save_digest(digest)
    report.works = len(by_work)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Re-read the sources for every document.")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--work", default=None)
    parser.add_argument(
        "--budget", type=float, default=120.0,
        help="wall-clock seconds for each document's pass",
    )
    args = parser.parse_args(argv)

    from src.store import get_store

    report = run(
        get_store(), limit=args.limit, budget=args.budget, work_id=args.work,
    )
    print(report.line())
    for error in report.errors:
        print(f"  ! {error}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
