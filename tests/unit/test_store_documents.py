"""A work document outlives the process, and the database only lets it grow.

The model in `src/documents.py` refuses a stale edit; this is the same rule with
a disk under it. Two things must hold after a restart:

* every version comes back, in the order it was written, with its citations;
* a version id that already exists is not quietly overwritten — the row is the
  record, and `INSERT OR REPLACE` here would be a way to rewrite history.
"""

from __future__ import annotations

import pytest

from src.documents import (
    DocumentVersion,
    DossierEntry,
    EditRefused,
    Reading,
    WorkDocument,
)
from src.models import Citation, CreatorRef, Work, WorkType
from src.store import Store
from src.temporal import year


def _work(work_id: str = "wd:test") -> Work:
    return Work(
        id=work_id,
        title="Clair de lune",
        type=WorkType.MUSIC,
        creators=[CreatorRef(name="Claude Debussy", role="composer")],
        date_created=year(1905),
    )


def _citation(source: str = "wikipedia:1") -> Citation:
    return Citation(source_id=source, span_start=0, span_end=10, text="a document")


def _version(parent: str | None = None, *, author: str = "julius",
             summary: str = "First reading.", reading: str | None = None) -> DocumentVersion:
    readings = []
    if reading is not None:
        readings.append(Reading(text=reading, author="A critic",
                                citations=[_citation("scholar:1")]))
    return DocumentVersion(
        work=_work(),
        author=author,
        summary=summary,
        parent_version_id=parent,
        dossier=[DossierEntry(predicate="premiere", text="Premiered in Paris.",
                              citations=[_citation()])],
        readings=readings,
    )


def _document(*versions: DocumentVersion) -> WorkDocument:
    document = WorkDocument(work_id="wd:test")
    for version in versions:
        document.add(version)
    return document


def test_a_document_round_trips(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    document = _document(_version(reading="It sets Verlaine without quoting him."))
    store.save_document(document)

    restored = store.document("wd:test")
    assert restored is not None
    assert restored.versions == document.versions
    assert restored.current.readings[0].citations[0].text == "a document"


def test_versions_come_back_in_the_order_they_were_written(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    first = _version(summary="First.")
    second = _version(parent=first.id, summary="Second.", author="reader")
    third = _version(parent=second.id, summary="Third.", author="critic")
    store.save_document(_document(first, second, third))

    restored = store.document("wd:test")
    assert [v.summary for v in restored.versions] == ["First.", "Second.", "Third."]
    assert store.document_version(second.id).author == "reader"


def test_saving_the_same_document_twice_does_not_duplicate_versions(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    document = _document(_version())
    store.save_document(document)
    store.save_document(document)

    assert len(store.document("wd:test").versions) == 1


def test_a_reused_version_id_with_new_content_is_refused(tmp_path):
    """Append-only is enforced by the database, not by the caller's good faith."""
    store = Store(tmp_path / "s.sqlite3")
    version = _version()
    store.save_document(_document(version))

    impostor = version.model_copy(update={"summary": "Something else entirely."})
    with pytest.raises(EditRefused):
        store.save_document(_document(impostor))

    assert store.document("wd:test").current.summary == "First reading."


def test_two_works_do_not_share_versions(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    store.save_document(_document(_version()))

    other = WorkDocument(work_id="wd:other")
    other.add(DocumentVersion(work=_work("wd:other"), author="system",
                              dossier=[], readings=[]))
    store.save_document(other)

    assert store.document("wd:test").work_id == "wd:test"
    assert store.document("wd:other").work_id == "wd:other"
    assert len(store.document("wd:test").versions) == 1
    assert store.document("wd:missing") is None


def test_an_existing_database_gains_the_document_tables(tmp_path):
    """A dev database written before this feature must open, not crash."""
    path = tmp_path / "old.sqlite3"
    first = Store(path)
    first._conn.execute("DROP TABLE work_versions")
    first._conn.execute("DROP TABLE work_documents")
    first._conn.commit()
    first._conn.close()

    reopened = Store(path)
    reopened.save_document(_document(_version()))
    assert reopened.document("wd:test") is not None
