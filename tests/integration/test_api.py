"""API surface (§6): the contract a client (and later the app) depends on."""

from __future__ import annotations

import json

from src.service import clear_cache

QUESTION = {
    "question": "Why does the second movement sound so plain?",
    "work_id": "beethoven-op111",
}


def _create(client) -> dict:
    clear_cache()
    response = client.post("/api/v1/answers", json=QUESTION)
    assert response.status_code == 200
    return response.json()


def test_healthz(client):
    assert client.get("/healthz").json()["status"] == "ok"


def test_create_answer(client):
    payload = _create(client)
    assert payload["status"] == "ok"
    answer = payload["answer"]
    assert answer["work_id"] == "beethoven-op111"
    assert answer["sufficiency"] in ("SUFFICIENT", "THIN")
    assert answer["blocks"]


def test_get_answer_by_permalink(client):
    answer_id = _create(client)["answer"]["id"]
    fetched = client.get(f"/api/v1/answers/{answer_id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == answer_id


def test_unknown_answer_is_404(client):
    assert client.get("/api/v1/answers/does-not-exist").status_code == 404


def test_ambiguous_question_returns_candidates(client):
    clear_cache()
    payload = client.post(
        "/api/v1/answers", json={"question": "the sad piano piece from that film"}
    ).json()
    assert payload["status"] in ("ambiguous", "not_found")
    if payload["status"] == "ambiguous":
        assert payload["candidates"]


def test_deepening_is_rights_gated(client):
    answer = _create(client)["answer"]
    block = next(b for b in answer["blocks"] if b["kind"] == "CONTEXT")
    response = client.get(
        f"/api/v1/answers/{answer['id']}/deepening", params={"block_id": block["id"]}
    )
    assert response.status_code == 200
    deepening = response.json()
    assert deepening["block_id"] == block["id"]
    for quote in deepening["quotes"]:
        assert quote["text"], "a quote with no text should not be returned"


def test_export_markdown_has_attribution(client):
    answer_id = _create(client)["answer"]["id"]
    response = client.get(f"/api/v1/export/{answer_id}", params={"format": "markdown"})
    assert response.status_code == 200
    assert "## Attribution" in response.text
    assert "text/markdown" in response.headers["content-type"]


def test_export_json_hides_source_text(client):
    answer_id = _create(client)["answer"]["id"]
    payload = json.loads(
        client.get(f"/api/v1/export/{answer_id}", params={"format": "json"}).text
    )
    assert payload["sources"]
    assert all(source["text_included"] is False for source in payload["sources"])
    assert "rights" in payload["sources"][0]


def test_work_endpoints(client):
    _create(client)
    for path in ("context", "timeline", "sources", "conflicts", "conflict-candidates"):
        response = client.get(f"/api/v1/works/beethoven-op111/{path}")
        assert response.status_code == 200, path

    sources = client.get("/api/v1/works/beethoven-op111/sources").json()
    for source in sources:
        if not source["rights"]["display_policy"] in ("FULL_TEXT", "EXCERPT", "QUOTE_SPAN"):
            assert source["text"] == ""


def test_search_returns_ranked_candidates(client):
    candidates = client.get("/api/v1/works/search", params={"q": "op 111"}).json()
    assert candidates[0]["work_id"] == "beethoven-op111"
    assert candidates[0]["confidence"] > 0.8


def test_feedback_is_recorded(client):
    answer_id = _create(client)["answer"]["id"]
    block_id = client.get(f"/api/v1/answers/{answer_id}").json()["blocks"][0]["id"]
    feedback = client.post(
        f"/api/v1/answers/{answer_id}/feedback",
        json={"block_id": block_id, "kind": "THIS_IS_WRONG", "note": "The count is six."},
    )
    assert feedback.status_code == 200
    listed = client.get(f"/api/v1/answers/{answer_id}/feedback").json()
    assert listed[0]["kind"] == "THIS_IS_WRONG"


def test_annotation_is_private_and_stored(client):
    answer_id = _create(client)["answer"]["id"]
    created = client.post(
        "/api/v1/annotations",
        json={"target_type": "answer", "target_id": answer_id, "text": "Check the metronome."},
    )
    assert created.status_code == 200
    listed = client.get("/api/v1/annotations", params={"target_id": answer_id}).json()
    assert listed[0]["text"] == "Check the metronome."


def test_reader_page_renders_document(client):
    answer_id = _create(client)["answer"]["id"]
    html = client.get(f"/a/{answer_id}")
    assert html.status_code == 200
    assert "Attribution" in html.text
    assert "Timeline" in html.text


def test_crawl_surface_names_every_document(client):
    """A public document that the sitemap omits is a document nobody finds."""
    answer_id = _create(client)["answer"]["id"]

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert f"/a/{answer_id}" in sitemap.text
    assert "/pricing" in sitemap.text

    robots = client.get("/robots.txt")
    assert "Sitemap:" in robots.text
    # The card is under /static, which robots otherwise disallows; without the
    # longer Allow rule a crawler cannot fetch the image a preview advertises.
    assert "Allow: /static/og.png" in robots.text

    assert client.get("/feed.xml").status_code == 200


def test_pages_advertise_a_social_card(client):
    """og:image and its dimensions: a preview without them is a bare link."""
    answer_id = _create(client)["answer"]["id"]
    for path in ("/", "/pricing", f"/a/{answer_id}"):
        page = client.get(path).text
        assert 'property="og:image"' in page
        assert "/static/og.png" in page
        assert 'property="og:image:width" content="1200"' in page
        assert 'summary_large_image' in page

    card = client.get("/static/og.png")
    assert card.status_code == 200
    assert card.headers["content-type"] == "image/png"
    assert card.content.startswith(b"\x89PNG")


def test_answer_page_offers_structured_data(client):
    answer_id = _create(client)["answer"]["id"]
    page = client.get(f"/a/{answer_id}").text
    assert '"@type":"Article"' in page
    assert '"BreadcrumbList"' in page
    assert "/static/og.png" in page


def test_pricing_page_is_a_rate_card(client):
    page = client.get("/pricing")
    assert page.status_code == 200
    # One h1, and the plans are two columns of the same page, not two cards.
    assert page.text.count("<h1") == 1
    assert 'class="rates"' in page.text
    assert page.text.count('class="rate ') == 1
    assert "Free" in page.text and "Pro" in page.text
    assert '"@type":"WebPage"' in page.text


def _fake_backend(text: str):
    """A backend that serves the same body for every URL, without a network."""
    from src.retrieval.http import Response

    class Fake:
        def get(self, url: str, *, public_only: bool = False) -> Response:
            return Response(url=url, status=200, body=text, content_type="text/html")

    return Fake()


def test_verify_pass_records_what_still_stands(client, test_store, monkeypatch):
    """The check is the product: it must run, persist, and be visible."""
    answer_id = _create(client)["answer"]["id"]
    sources = test_store.sources(answer_id)
    monkeypatch.setattr(
        "src.retrieval.http.get_backend",
        lambda force=None: _fake_backend(" ".join(s.text for s in sources.values())),
    )

    response = client.post(f"/a/{answer_id}/verify", follow_redirects=False)
    assert response.status_code == 303

    ledger = test_store.ledger(answer_id)
    assert ledger is not None and ledger.total > 0
    assert ledger.checked_at is not None
    assert ledger.held >= 1

    page = client.get(f"/a/{answer_id}").text
    assert "Evidence checked" in page
    assert "claims hold" in page or "claims hold" in page.lower()
    assert 'class="matrix-table"' in page
    assert "Corrections" not in page


def test_a_source_that_lost_the_sentence_becomes_a_correction(
    client, test_store, monkeypatch
):
    answer_id = _create(client)["answer"]["id"]
    monkeypatch.setattr(
        "src.retrieval.http.get_backend",
        lambda force=None: _fake_backend("A page that now says none of it."),
    )
    client.post(f"/a/{answer_id}/verify", follow_redirects=False)

    page = client.get(f"/a/{answer_id}").text
    assert "Corrections" in page
    assert "no longer contains the sentence" in page
    assert "source changed" in page


def test_the_nightly_pass_records_drift_on_the_work(client, test_store):
    """Two passes: the first sets the baseline, the second finds what was lost."""
    from src import nightly
    from src.nightly import DriftKind

    answer_id = _create(client)["answer"]["id"]
    answer = test_store.answer(answer_id)
    sources = test_store.sources(answer_id)
    full = " ".join(s.text for s in sources.values())

    nightly.run(test_store, limit=50, backend=_fake_backend(full))
    baseline = test_store.digest(answer.work_id)
    assert baseline is not None and baseline.documents >= 1
    assert baseline.events == []          # nothing to report on a baseline

    nightly.run(
        test_store, limit=50,
        backend=_fake_backend("A page that now says none of it."),
    )
    digest = test_store.digest(answer.work_id)
    assert digest is not None
    assert digest.events
    assert any(event.kind is DriftKind.LOST for event in digest.events)

    page = client.get(f"/w/{answer.work_id}")
    assert page.status_code == 200
    assert "No longer says it" in page.text
    assert "Documents on this work" in page.text
    assert "Since the last pass" in page.text


def test_work_page_without_a_pass_says_so(client):
    page = client.get("/w/beethoven-op111")
    assert page.status_code == 200
    assert "has not been through a verification pass" in page.text


def test_api_docs_load_from_this_host(client):
    """The default Swagger page points at a CDN, which the CSP blocks: blank page."""
    docs = client.get("/api/docs")
    assert docs.status_code == 200
    assert "/static/swagger/swagger-ui-bundle.js" in docs.text
    assert "jsdelivr" not in docs.text
    assert client.get("/static/swagger/swagger-ui-bundle.js").status_code == 200
    assert client.get("/static/swagger/swagger-ui.css").status_code == 200


def test_a_claim_has_an_evidence_page(client, test_store):
    answer_id = _create(client)["answer"]["id"]
    answer = test_store.answer(answer_id)
    claim_id = next(
        cid for block in answer.blocks for cid in block.claim_ids
    )

    page = client.get(f"/a/{answer_id}/c/{claim_id}")
    assert page.status_code == 200
    assert "What this sentence rests on" in page.text
    assert "The rest of the field" in page.text
    assert "Back to the document" in page.text

    # The document links the sentence to it, and its matrix links the cells.
    document = client.get(f"/a/{answer_id}").text
    assert f"/a/{answer_id}/c/{claim_id}" in document

    assert client.get(f"/a/{answer_id}/c/c-missing").status_code == 404


def test_index_page_loads(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Subtext" in page.text
    assert "and who said so" in page.text
    # The landing page is the product's claim about itself: every art form is in
    # scope, not just the concert hall.
    for form in ("Rap", "Classical", "Poetry", "Painting", "Film"):
        assert form in page.text
