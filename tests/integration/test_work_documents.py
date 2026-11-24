"""The document grows behind the page: one version per change, none per visit.

The unit tests prove the rules in isolation. This proves the wiring: asking a
question through the API stores an answer **and** appends what that answer adds
to the work's document — and asking the same question again does not.

Without this, the versioned document would be a model with no caller, which is
the most expensive kind of code: it looks finished.
"""

from __future__ import annotations

import pytest

from src.service import clear_cache

QUESTION = {
    "question": "Why does the second movement sound so plain?",
    "work_id": "beethoven-op111",
}


@pytest.fixture(autouse=True)
def _clear():
    clear_cache()
    yield
    clear_cache()


def test_an_answer_appends_a_version_to_the_works_document(client, test_store):
    response = client.post("/api/v1/answers", json=QUESTION)
    assert response.status_code == 200

    document = test_store.document("beethoven-op111")
    assert document is not None
    version = document.current
    assert version.author == "system"
    assert version.summary == QUESTION["question"]
    assert version.work.title
    assert version.dossier or version.readings, "an answer that was printed adds evidence"
    # A fact carries the span that records it; a reading carries its author.
    for entry in version.dossier:
        assert entry.citations
        assert entry.citations[0].span_end > entry.citations[0].span_start
    for reading in version.readings:
        assert reading.author


def test_asking_the_same_question_again_does_not_mint_a_version(client, test_store):
    client.post("/api/v1/answers", json=QUESTION)
    client.post("/api/v1/answers", json=QUESTION)

    document = test_store.document("beethoven-op111")
    assert len(document.versions) == 1


def test_the_chain_is_intact_after_a_second_question(client, test_store):
    """Whether the second answer adds evidence or not, the chain must hold."""
    client.post("/api/v1/answers", json=QUESTION)
    client.post("/api/v1/answers", json={
        "question": "How many variations does the Arietta have?",
        "work_id": "beethoven-op111",
    })

    versions = test_store.document("beethoven-op111").versions
    assert versions
    for previous, current in zip(versions, versions[1:]):
        assert current.parent_version_id == previous.id
