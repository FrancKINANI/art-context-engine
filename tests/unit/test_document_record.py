"""An answer is a view; recording it is what makes the document grow.

The rule this pins is the one that keeps the document readable: an answer that
adds nothing new does not create a version. Otherwise every reader who asks the
same question mints a version identical to the last one, and the history becomes
a log of visits rather than a record of changes.

Two registers, never mixed: an extracted `interpretation` becomes a **reading**,
attributed to the document that published it; every other claim becomes a
**dossier** entry — a fact with the span that records it. A refusal records
nothing, because a refusal is a statement about our corpus, not about the work.
"""

from __future__ import annotations

import pytest

from src.documents import WorkDocument, record, version_from
from src.models import (
    Answer,
    AuthorityTier,
    Claim,
    ContextPack,
    CreatorRef,
    ExtractedClaim,
    RightsInfo,
    Source,
    SourceType,
    Span,
    Sufficiency,
    Work,
    WorkType,
)
from src.temporal import day, year

TEXT = (
    "Clair de lune is the third movement of the Suite bergamasque, written in 1905. "
    "The movement sets Verlaine's poem without quoting it, and the moon stands for "
    "a memory the speaker cannot name."
)
INTERPRETATION = TEXT.index("The movement sets")
FIRST = TEXT.index("Clair de lune")


def _work() -> Work:
    return Work(
        id="wd:test",
        title="Clair de lune",
        type=WorkType.MUSIC,
        creators=[CreatorRef(name="Claude Debussy", role="composer")],
        date_created=year(1905),
    )


def _source() -> Source:
    return Source(
        id="wiki:1",
        work_id="wd:test",
        type=SourceType.SECONDARY,
        subtype="encyclopedia_article",
        title="Clair de lune",
        author="Wikipedia contributors",
        date_document=day(2024, 1, 1, display="2024-01-01"),
        text=TEXT,
        rights=RightsInfo.cc_by_sa(),
        authority=AuthorityTier.REFERENCE,
    )


def _extracted(*, span_start: int, span_end: int, predicate: str) -> ExtractedClaim:
    return ExtractedClaim(
        id=f"x-{span_start}",
        work_id="wd:test",
        source_id="wiki:1",
        span=Span(start=span_start, end=span_end, text=TEXT[span_start:span_end]),
        subject="wd:test",
        predicate=predicate,
        value_text=TEXT[span_start:span_end],
    )


def _pack(*claims: ExtractedClaim) -> ContextPack:
    return ContextPack(work_id="wd:test", sources=[_source()], claims=list(claims))


def _answer(pack: ContextPack, *, sufficiency: Sufficiency = Sufficiency.SUFFICIENT) -> Answer:
    return Answer(
        work_id="wd:test",
        question="What does Clair de lune mean?",
        sufficiency=sufficiency,
        source_ids=[s.id for s in pack.sources],
        blocks=[],
    )


def _claims(pack: ContextPack) -> list[Claim]:
    from src.answer.claims import from_pack

    return [c for group in from_pack(pack, {"wiki:1": _source()}).values() for c in group]


def test_a_fact_becomes_a_dossier_entry_and_a_reading_keeps_its_author():
    fact = _extracted(span_start=FIRST, span_end=INTERPRETATION, predicate="composition_date")
    reading = _extracted(span_start=INTERPRETATION, span_end=len(TEXT), predicate="interpretation")
    pack = _pack(fact, reading)
    sources = {"wiki:1": _source()}

    version = version_from(_answer(pack), pack, sources, _work())

    assert [e.predicate for e in version.dossier] == ["composition_date"]
    assert version.dossier[0].citations[0].source_id == "wiki:1"
    assert len(version.readings) == 1
    assert version.readings[0].author == "Wikipedia contributors"
    assert "Verlaine" in version.readings[0].text
    assert version.work.title == "Clair de lune"


def test_a_refusal_records_nothing():
    pack = _pack(_extracted(span_start=FIRST, span_end=INTERPRETATION,
                            predicate="composition_date"))
    version = version_from(
        _answer(pack, sufficiency=Sufficiency.INSUFFICIENT), pack,
        {"wiki:1": _source()}, _work(),
    )
    assert version is None


def test_an_answer_with_no_claims_records_nothing():
    pack = _pack()
    assert version_from(_answer(pack), pack, {"wiki:1": _source()}, _work()) is None


def test_asking_the_same_question_again_does_not_mint_a_version():
    fact = _extracted(span_start=FIRST, span_end=INTERPRETATION, predicate="composition_date")
    pack = _pack(fact)
    sources = {"wiki:1": _source()}
    document = WorkDocument(work_id="wd:test")

    first = record(document, version_from(_answer(pack), pack, sources, _work()))
    again = record(document, version_from(_answer(pack), pack, sources, _work()))

    assert first is not None and again is None
    assert len(document.versions) == 1


def test_new_evidence_creates_a_version_whose_parent_is_the_last_one():
    fact = _extracted(span_start=FIRST, span_end=INTERPRETATION, predicate="composition_date")
    reading = _extracted(span_start=INTERPRETATION, span_end=len(TEXT), predicate="interpretation")
    sources = {"wiki:1": _source()}
    document = WorkDocument(work_id="wd:test")

    first = record(document, version_from(_answer(_pack(fact)), _pack(fact), sources, _work()))
    second = record(
        document,
        version_from(_answer(_pack(fact, reading)), _pack(fact, reading), sources, _work()),
    )

    assert second is not None
    assert second.parent_version_id == first.id
    assert len(document.versions) == 2
    assert document.current.readings
