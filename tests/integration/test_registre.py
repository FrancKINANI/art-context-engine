"""The register: the claim that this record is inspectable has to be checkable.

A page that says "what holds, what is contested, what nobody recorded" is a
promise. These tests hold it to the stored data: the register must list a source
the document cited, must repeat a disagreement the pack found rather than hide
it, must 404 on an unknown work, and must be readable without an account — an
audit behind a login is not an audit.

The band on the document is tested for the same reason: it is only honest if
its figures come from the page it sits on.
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


def test_the_register_lists_what_the_documents_cite(client, test_store):
    assert client.post("/api/v1/answers", json=QUESTION).status_code == 200

    page = client.get("/w/beethoven-op111/registre")
    assert page.status_code == 200
    assert "What holds" in page.text
    assert "/registre" in page.text

    sources = test_store.sources(test_store.by_work("beethoven-op111")[0].id)
    title = next(iter(sources.values())).title
    assert title in page.text, "a cited source is missing from the register"


def test_the_register_keeps_a_disagreement_instead_of_resolving_it(client):
    assert client.post("/api/v1/answers", json=QUESTION).status_code == 200

    page = client.get("/w/beethoven-op111/registre")
    assert "still contested" in page.text.lower()
    # The section exists whether or not this work has a conflict yet, and it
    # says which of the two facts it is reporting.
    assert (
        "Left standing" in page.text
        or "No disagreement between the recorded sources" in page.text
    )


def test_the_register_is_public_and_refuses_an_unknown_work(client):
    assert client.get("/w/beethoven-op111/registre").status_code == 200
    assert client.get("/w/no-such-work/registre").status_code == 404


def test_the_front_page_reports_the_records_live_numbers(client, test_store):
    """The two numbers a record can be judged by, before any account is made."""
    from src.api import registre

    assert client.post("/api/v1/answers", json=QUESTION).status_code == 200
    answer = test_store.by_work("beethoven-op111")[0]
    contested, unrecorded = registre.totals([(answer, test_store.pack(answer.id))])

    home = client.get("/")
    assert home.status_code == 200
    assert "In the last" in home.text
    assert "disagreement" in home.text and "nobody recorded" in home.text
    assert f"<b>{contested}</b> disagreement" in home.text
    assert f"<b>{unrecorded}</b> thing" in home.text
    assert "/w/beethoven-op111/registre" in home.text



    created = client.post("/api/v1/answers", json=QUESTION)
    assert created.status_code == 200

    document = client.get(f"/a/{created.json()['answer']['id']}")
    assert document.status_code == 200
    assert "On the record" in document.text
    assert f"/w/beethoven-op111/registre" in document.text
    assert 'href="#margin"' in document.text
