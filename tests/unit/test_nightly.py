"""The nightly pass reports transitions, not totals.

The value of the digest is that it is quiet: it must say nothing when a claim
holds again, and it must catch a document whose count stayed the same because
one claim was lost while another recovered.
"""

from __future__ import annotations

from datetime import datetime, timezone

from src.evidence import Check, CheckStatus, Ledger
from src.models import Answer
from src.nightly import DriftKind, changes, Digest


def _ledger(*statuses: CheckStatus) -> Ledger:
    return Ledger(
        answer_id="a1",
        checked_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
        checks=[
            Check(
                claim_id=f"c-{i}",
                text=f"claim {i}",
                source_id="wikipedia:1",
                source_title="An article",
                status=status,
            )
            for i, status in enumerate(statuses)
        ],
    )


def _answer() -> Answer:
    return Answer(id="a1", work_id="w1", question="What does it mean?")


def test_the_first_pass_is_a_baseline_not_a_digest():
    assert changes(None, _ledger(CheckStatus.HOLDS), _answer()) == []


def test_losing_a_claim_is_the_event_that_matters():
    events = changes(
        _ledger(CheckStatus.HOLDS), _ledger(CheckStatus.CHANGED), _answer()
    )
    assert [event.kind for event in events] == [DriftKind.LOST]
    assert events[0].was == "HOLDS" and events[0].now == "CHANGED"


def test_a_claim_that_recovers_is_reported_too():
    events = changes(
        _ledger(CheckStatus.CHANGED), _ledger(CheckStatus.HOLDS), _answer()
    )
    assert [event.kind for event in events] == [DriftKind.RECOVERED]


def test_a_copyedit_is_not_a_loss():
    events = changes(
        _ledger(CheckStatus.HOLDS), _ledger(CheckStatus.REWORDED), _answer()
    )
    assert [event.kind for event in events] == [DriftKind.REWORDED]


def test_an_unreachable_page_is_reported_without_being_a_retraction():
    events = changes(
        _ledger(CheckStatus.HOLDS), _ledger(CheckStatus.UNREACHABLE), _answer()
    )
    assert [event.kind for event in events] == [DriftKind.UNREACHABLE]


def test_a_stable_count_can_hide_two_changes():
    """One lost and one recovered leaves '1 of 2 hold' unchanged; the digest must not."""
    before = _ledger(CheckStatus.HOLDS, CheckStatus.CHANGED)
    after = _ledger(CheckStatus.CHANGED, CheckStatus.HOLDS)
    events = changes(before, after, _answer())
    assert {event.kind for event in events} == {DriftKind.LOST, DriftKind.RECOVERED}
    assert len(events) == 2


def test_nothing_changed_means_no_events():
    assert changes(
        _ledger(CheckStatus.HOLDS, CheckStatus.CITATION_ONLY),
        _ledger(CheckStatus.HOLDS, CheckStatus.CITATION_ONLY),
        _answer(),
    ) == []


def test_digest_groups_events_by_kind():
    digest = Digest(
        work_id="w1",
        checked_at=datetime(2026, 11, 21, tzinfo=timezone.utc),
        events=changes(
            _ledger(CheckStatus.HOLDS, CheckStatus.CHANGED),
            _ledger(CheckStatus.CHANGED, CheckStatus.HOLDS),
            _answer(),
        ),
    )
    grouped = digest.by_kind
    assert len(grouped[DriftKind.LOST]) == 1
    assert len(grouped[DriftKind.RECOVERED]) == 1
    assert grouped[DriftKind.REWORDED] == []
