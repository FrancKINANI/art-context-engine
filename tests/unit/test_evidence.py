"""The evidence ledger: does the page still say what we quoted?

The hard part is not the fetch, it is agreeing on what "still says it" means.
These tests pin the three answers the reader acts on — holds, reworded, gone —
and the two traps that made the first pass lie: comparing against the wrong
representation of a source, and flattening an abstract's inverted index.
"""

from __future__ import annotations

from src.evidence import Fingerprint, CheckStatus, page_text, verify_url
from src.models import Source, SourceType, Temporal, AuthorityTier
from src.temporal import unknown


def _source(source_id: str, url: str | None = "https://example.org/page") -> Source:
    return Source(
        id=source_id,
        work_id="w",
        type=SourceType.SECONDARY,
        subtype="abstract",
        title="A title",
        author="Someone",
        date_document=unknown("undated"),
        url=url,
        text="",
        authority=AuthorityTier.SCHOLARLY,
    )


def test_a_quote_that_survives_whitespace_holds():
    live = Fingerprint("First line.\n\nThe  poem, one-hundred lines long, was written in 1871.")
    quote = "The poem, one-hundred lines long, was written in 1871."

    assert live.verdict(quote) is CheckStatus.HOLDS


def test_typographic_quotes_are_the_same_words():
    live = Fingerprint("Baudelaire called it “a masterpiece” in his letter.")
    assert live.verdict('Baudelaire called it "a masterpiece" in his letter.') is CheckStatus.HOLDS


def test_a_copyedit_leaves_the_claim_standing():
    live = Fingerprint(
        "The poem, one hundred lines long, was composed in the summer of 1871 "
        "and published that autumn."
    )
    quote = "The poem, one-hundred lines long, was written in the summer of 1871 and published soon after."

    assert live.verdict(quote) is CheckStatus.REWORDED


def test_a_rewritten_sentence_is_reported_as_gone():
    live = Fingerprint(
        "Rimbaud sent the poem to Verlaine in a letter and never collected it in a book."
    )
    quote = "The poem is built of twenty-five quatrains and describes a boat adrift on the sea."

    assert live.verdict(quote) is CheckStatus.CHANGED


def test_short_quotes_do_not_get_the_benefit_of_the_doubt():
    """A three-word quote is either present or it is not; nothing to match."""
    live = Fingerprint("A poem about a boat.")
    assert live.verdict("a drunken boat") is CheckStatus.CHANGED


def test_page_text_strips_html_and_keeps_the_sentence():
    body = "<html><head><style>.a{color:red}</style></head><body><p>The poem was <b>written</b> in 1871.</p></body></html>"
    assert "written in 1871" in page_text(body, "text/html")


def test_page_text_rebuilds_an_inverted_abstract():
    """OpenAlex stores abstracts as {word: [positions]}; order is the meaning."""
    body = (
        '{"abstract_inverted_index": {"The": [0], "poem": [1], "was": [2],'
        ' "written": [3], "in": [4], "1871": [5]}}'
    )
    assert page_text(body, "application/json").strip() == "The poem was written in 1871"


def test_a_source_is_read_from_where_its_text_came_from():
    """The landing page of an API source is a shell; the check must use the API."""
    openalex = verify_url(_source("openalex:W3022490252", "https://openalex.org/W3022490252"))
    assert openalex == "https://api.openalex.org/works/W3022490252"

    wikipedia = verify_url(_source("wikipedia:2265025", "https://en.wikipedia.org/?curid=2265025"))
    assert "pageids=2265025" in wikipedia and "explaintext=1" in wikipedia

    scholar = verify_url(_source("semantic_scholar:abc", "https://www.semanticscholar.org/paper/abc"))
    assert scholar.startswith("https://api.semanticscholar.org/graph/v1/paper/abc")

    # Genius and IMSLP publish the page itself; there is no second representation.
    page = verify_url(_source("genius:123", "https://genius.com/123"))
    assert page == "https://genius.com/123"

    assert verify_url(_source("genius:123", None)) is None
