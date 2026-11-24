"""The evidence ledger: does the source still say what the document printed?

A document is a dated state, not a fact. Wikipedia gets edited, a review is
retracted, a translation is revised — and the sentence a document quoted last
month can stop existing without anyone being told. A chatbot cannot notice this,
because it never kept the page. We did, and this module is the payoff: it re-reads
every cited page and records, per claim, what happened.

The fingerprint is the quote, not the character offsets: a re-fetch is a new
extraction, and offsets into yesterday's parse mean nothing inside today's page.
The stored span still proves the document was right *when it was written*; the
ledger answers the different question of whether it is right *now*.

Statuses are deliberately blunt, because a reader has to act on them:

* ``HOLDS`` — the page still contains the quoted sentence, word for word;
* ``REWORDED`` — most of the sentence is still there; the claim survives a copyedit;
* ``CHANGED`` — the page is reachable and the sentence is gone;
* ``UNREACHABLE`` — the page could not be read at all;
* ``NO_URL`` — the source is stored but has no address to re-read;
* ``CITATION_ONLY`` — the licence forbids quoting, so there is no fingerprint;
* ``UNCHECKED`` — no pass has run yet.

Fetching is the one place in this codebase that reaches the open internet from
a request handler, so it goes through the existing backend: fixtures in tests,
``public_only`` addresses always, one fetch per URL whatever the number of
claims that cite it.
"""

from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field

from src.answer.claims import from_pack
from src.models import Answer, ContextPack, Source, Stance

#: A pass costs one fetch per cited source. Twelve is a document's worth of
#: evidence and a bounded amount of somebody else's bandwidth.
MAX_SOURCES = 12

#: How many consecutive words must survive for a quote to count as reworded
#: rather than replaced. Five is about a clause; below that, anything matches.
SHINGLE = 5

#: Below this share of surviving clauses the sentence is treated as gone.
REWORDED_AT = 0.5

#: A check runs inside a page request. Twelve pages at eight seconds each is
#: already more than a reader will wait, so the pass has a wall-clock budget and
#: reports the rest as unchecked rather than holding the page open.
BUDGET_SECONDS = 20.0


class CheckStatus(str, Enum):
    HOLDS = "HOLDS"
    REWORDED = "REWORDED"
    CHANGED = "CHANGED"
    UNREACHABLE = "UNREACHABLE"
    NO_URL = "NO_URL"
    CITATION_ONLY = "CITATION_ONLY"
    UNCHECKED = "UNCHECKED"

    @property
    def holds(self) -> bool:
        return self in (CheckStatus.HOLDS, CheckStatus.REWORDED)


class Check(BaseModel):
    """One claim of the document, against the source it cites."""

    claim_id: str
    text: str                       # the sentence the document printed
    quote: str = ""                 # the span that sentence rests on
    source_id: str
    source_title: str = ""
    source_url: str | None = None      # the human page, for the reader to open
    check_url: str | None = None       # the representation the check reads
    source_date: str = ""
    status: CheckStatus = CheckStatus.UNCHECKED
    detail: str = ""                # why it failed, in the source's terms


class Ledger(BaseModel):
    """What one pass over a document found."""

    answer_id: str
    checked_at: datetime | None = None
    checks: list[Check] = Field(default_factory=list)

    def counts(self) -> dict[CheckStatus, int]:
        out = {status: 0 for status in CheckStatus}
        for check in self.checks:
            out[check.status] += 1
        return out

    @property
    def total(self) -> int:
        return len(self.checks)

    @property
    def held(self) -> int:
        return sum(1 for c in self.checks if c.status.holds)

    @property
    def broken(self) -> list[Check]:
        """Claims a reader has to look at: changed, unreachable or unaddressable."""
        return [
            c for c in self.checks
            if c.status in (CheckStatus.CHANGED, CheckStatus.UNREACHABLE)
        ]

    def verdict(self) -> str:
        if not self.checks:
            return "Nothing to check"
        if self.checked_at is None:
            return f"{self.total} claim{'' if self.total == 1 else 's'}, never checked"
        if self.held == self.total:
            return f"All {self.total} claims hold"
        return f"{self.held} of {self.total} claims hold"


# ═══════════════════════════════════════════════════════════════════════════
# TEXT
# ═══════════════════════════════════════════════════════════════════════════

#: Hyphens split so "one-hundred" and "one hundred" are the same words; a
#: copyedit of a compound is not a change of claim.
_WORD = re.compile(r"[\w'’]+", re.UNICODE)
_TAGS = re.compile(r"(?s)<[^>]+>")
_SCRIPTS = re.compile(r"(?is)<(script|style|noscript)\b.*?</\1>")


def normalize(text: str) -> str:
    """Whitespace and quotes are furniture; compare the words."""
    text = text.replace("\u200b", "").replace("\xa0", " ")
    text = text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return " ".join(text.split()).casefold()


def words(text: str) -> list[str]:
    return _WORD.findall(normalize(text))


def verify_url(source: Source) -> str | None:
    """Where to re-read *this* source, which is not always its landing page.

    A scholarly abstract is stored from an API and an encyclopedia article from
    the MediaWiki extract API. Re-fetching the human landing page would compare
    the quote against a shell of HTML — an app that renders client-side, an
    abstract hidden behind a link — and mark every claim as changed. The check
    goes to the representation the text actually came from.
    """
    kind, _, rest = source.id.partition(":")
    if kind == "openalex" and rest:
        return f"https://api.openalex.org/works/{rest}"
    if kind == "semantic_scholar" and rest:
        return (
            "https://api.semanticscholar.org/graph/v1/paper/"
            f"{rest}?fields=abstract,title"
        )
    if kind == "wikipedia" and rest:
        parts = rest.split(":")
        lang, pageid = (parts[0], parts[1]) if len(parts) > 1 else ("en", parts[0])
        return (
            f"https://{lang}.wikipedia.org/w/api.php?action=query&format=json"
            "&prop=extracts&explaintext=1&exsectionformat=plain"
            f"&pageids={pageid}"
        )
    return source.url


def _inverted_abstract(payload) -> str:
    """Rebuild an OpenAlex abstract from its inverted index.

    The words are stored as ``{word: [positions]}``; flattening that object in
    dictionary order would scramble the sentence and fail every quote.
    """
    if not isinstance(payload, dict):
        return ""
    index = payload.get("abstract_inverted_index")
    if not isinstance(index, dict):
        return ""
    slots: dict[int, str] = {}
    for word, positions in index.items():
        for position in positions or []:
            if isinstance(position, int):
                slots[position] = word
    return " ".join(slots[i] for i in sorted(slots))


def page_text(body: str, content_type: str = "") -> str:
    """Readable text from whatever the page returned.

    Sources are fetched in their native form — an HTML article, an API JSON
    payload, a plain text file — and the quote has to be looked for in all
    three. JSON is flattened to its string values, because an abstract is a
    string inside a payload, not a page.
    """
    content_type = (content_type or "").lower()
    head = body.lstrip()[:1]
    if "json" in content_type or head in ("{", "["):
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return body
        abstract = _inverted_abstract(payload)
        return " ".join(filter(None, [abstract, *_strings(payload)]))
    if "html" in content_type or "<" in body[:400]:
        body = _SCRIPTS.sub(" ", body)
        body = _TAGS.sub(" ", body)
        return " ".join(html.unescape(body).split())
    return body


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, (list, tuple)):
        return [s for item in value for s in _strings(item)]
    return []


class Fingerprint:
    """A fetched page, ready to be searched once per quoted sentence."""

    def __init__(self, text: str) -> None:
        self.text = normalize(text)
        self._words = _WORD.findall(self.text)
        self._shingles: set[tuple[str, ...]] | None = None

    def verdict(self, quote: str) -> CheckStatus:
        target = normalize(quote)
        if not target:
            return CheckStatus.UNCHECKED
        if target in self.text:
            return CheckStatus.HOLDS
        quote_words = _WORD.findall(target)
        if len(quote_words) < SHINGLE:
            return CheckStatus.CHANGED
        if self._shingles is None:
            self._shingles = {
                tuple(self._words[i:i + SHINGLE])
                for i in range(len(self._words) - SHINGLE + 1)
            }
        windows = [
            tuple(quote_words[i:i + SHINGLE])
            for i in range(len(quote_words) - SHINGLE + 1)
        ]
        survived = sum(1 for window in windows if window in self._shingles)
        if survived / len(windows) >= REWORDED_AT:
            return CheckStatus.REWORDED
        # A sentence can be reworded without keeping a single five-word run
        # ("was written in the summer of 1871" → "was composed in the summer of
        # 1871"). If the page still uses nearly all of the same words, the
        # claim survives a copyedit; if it does not, it is gone.
        quote_vocabulary = set(quote_words)
        if quote_vocabulary:
            kept = len(quote_vocabulary & set(self._words)) / len(quote_vocabulary)
            if kept >= 0.75:
                return CheckStatus.REWORDED
        return CheckStatus.CHANGED


# ═══════════════════════════════════════════════════════════════════════════
# BUILD
# ═══════════════════════════════════════════════════════════════════════════

def _printed_claims(answer: Answer, pack: ContextPack, sources: dict[str, Source]):
    """The claims the document actually printed, deduped, in document order."""
    groups = from_pack(pack, sources, only_verified=False)
    by_id = {claim.id: claim for group in groups.values() for claim in group}

    ordered: list[str] = []
    for block in answer.blocks:
        ordered.extend(block.claim_ids)
    if not ordered:
        ordered = list(by_id)

    seen: set[str] = set()
    for claim_id in ordered:
        claim = by_id.get(claim_id)
        if claim is None or claim.id in seen:
            continue
        seen.add(claim.id)
        yield claim


def build_ledger(
    answer: Answer, pack: ContextPack, sources: dict[str, Source]
) -> Ledger:
    """One check per printed claim, all unchecked until a pass runs."""
    checks: list[Check] = []
    for claim in _printed_claims(answer, pack, sources):
        if claim.stance is Stance.INFERENCE:
            continue
        source = sources.get(claim.source_ids[0]) if claim.source_ids else None
        span = claim.spans[0] if claim.spans else None
        if source is None:
            status = CheckStatus.NO_URL
        elif claim.stance is Stance.CITATION_ONLY or span is None:
            status = CheckStatus.CITATION_ONLY
        elif not verify_url(source):
            status = CheckStatus.NO_URL
        else:
            status = CheckStatus.UNCHECKED
        checks.append(Check(
            claim_id=claim.id,
            text=claim.text,
            quote=span.text if span is not None else "",
            source_id=source.id if source is not None else "",
            source_title=source.title if source is not None else "",
            source_url=source.url if source is not None else None,
            check_url=verify_url(source) if source is not None else None,
            source_date=(
                source.date_document.display
                if source is not None and source.date_document else ""
            ),
            status=status,
        ))
    return Ledger(answer_id=answer.id, checks=checks)


# ═══════════════════════════════════════════════════════════════════════════
# REFRESH
# ═══════════════════════════════════════════════════════════════════════════

def _fetch_fingerprints(
    checks: list[Check],
    backend,
    cache: dict[str, tuple] | None = None,
    budget: float = BUDGET_SECONDS,
) -> dict[str, tuple]:
    """Fetch each cited page once. Returns url -> (fingerprint | None, detail).

    ``cache`` lets one nightly pass share a page between every document that
    cites it: the same Wikipedia article backs dozens of documents, and fetching
    it once is the difference between a pass and a stampede.
    """
    urls: list[str] = []
    for check in checks:
        if check.status is CheckStatus.UNCHECKED and check.check_url:
            if check.check_url not in urls:
                urls.append(check.check_url)
    fetched: dict[str, tuple] = cache if cache is not None else {}
    started = time.monotonic()
    for url in urls[:MAX_SOURCES]:
        if url in fetched:
            continue
        if time.monotonic() - started > budget:
            fetched[url] = (None, "the check ran out of time before this page")
            continue
        try:
            # public_only: the URL came from a third party and the server is
            # doing the fetching, so a private address must never be reached.
            response = backend.get(url, public_only=True)
        except Exception as exc:          # a dead link is a result, not a crash
            fetched[url] = (None, f"{type(exc).__name__}: {exc}"[:180])
            continue
        if not response.ok:
            fetched[url] = (None, f"HTTP {response.status}")
            continue
        text = page_text(response.body, response.content_type)
        fetched[url] = (Fingerprint(text), "")
    return fetched


def refresh(
    ledger: Ledger,
    sources: dict[str, Source],
    backend=None,
    *,
    cache: dict[str, tuple] | None = None,
    budget: float = BUDGET_SECONDS,
) -> Ledger:
    """Re-read every cited page and restate the ledger.

    A source that is only named (``CITATION_ONLY``) keeps that status: there is
    no quoted sentence to look for, and a check that pretends otherwise is
    theatre.
    """
    if backend is None:
        from src.retrieval.http import get_backend

        backend = get_backend()

    fetched = _fetch_fingerprints(ledger.checks, backend, cache, budget)
    checked_at = datetime.now(timezone.utc)
    for check in ledger.checks:
        if check.status is not CheckStatus.UNCHECKED or not check.check_url:
            continue
        fingerprint, detail = fetched.get(check.check_url, (None, "not fetched"))
        if fingerprint is None:
            check.status = CheckStatus.UNREACHABLE
            check.detail = detail
            continue
        check.status = fingerprint.verdict(check.quote)
        check.detail = {
            CheckStatus.REWORDED: "the sentence is still there, in other words",
            CheckStatus.CHANGED: "the page no longer contains this sentence",
        }.get(check.status, "")
    ledger.checked_at = checked_at
    return ledger


def run(
    store,
    answer_id: str,
    backend=None,
    *,
    cache: dict[str, tuple] | None = None,
    budget: float = BUDGET_SECONDS,
) -> Ledger | None:
    """Check a stored document and persist the result. None when it is gone."""
    answer = store.answer(answer_id)
    pack = store.pack(answer_id)
    if answer is None or pack is None:
        return None
    sources = store.sources(answer_id)
    ledger = refresh(
        build_ledger(answer, pack, sources), sources, backend,
        cache=cache, budget=budget,
    )
    store.save_ledger(ledger)
    return ledger


# ═══════════════════════════════════════════════════════════════════════════
# MATRIX
# ═══════════════════════════════════════════════════════════════════════════

class Row(BaseModel):
    """One predicate, across the sources that spoke about it."""

    label: str
    subject: str
    cells: dict[str, str] = Field(default_factory=dict)   # source_id -> value
    claim_ids: dict[str, list[str]] = Field(default_factory=dict)
    disputed: bool = False


def matrix(
    answer: Answer, pack: ContextPack, sources: dict[str, Source]
) -> tuple[list[str], list[Row]]:
    """Rows are claims; columns are the document's sources; an empty cell is silence.

    Silence is the point. A paragraph hides that only one source ever said a
    thing; a matrix cannot, because the other columns are visibly empty.
    """
    columns = [sid for sid in answer.source_ids if sid in sources][:5]
    claims = [
        claim
        for claim in _printed_claims(answer, pack, sources)
        if claim.stance is not Stance.INFERENCE and claim.spans
    ]

    grouped: dict[tuple[str, str], Row] = {}
    for claim in claims:
        extracted = next(
            (e for e in pack.claims if f"c-{e.id}" == claim.id), None
        )
        predicate = extracted.predicate if extracted is not None else "claim"
        subject = extracted.subject if extracted is not None else ""
        key = (subject, predicate)
        row = grouped.get(key)
        if row is None:
            row = Row(
                label=predicate.replace("_", " "),
                subject=subject.replace("_", " "),
            )
            grouped[key] = row
        value = (extracted.value_text or claim.text) if extracted is not None else claim.text
        value = " ".join(value.split())[:90]
        if extracted is not None and extracted.polarity.value == "DENY":
            value = f"not {value}"
        source_id = claim.source_ids[0]
        if source_id in row.cells:
            row.cells[source_id] = f"{row.cells[source_id]} · {value}"
        else:
            row.cells[source_id] = value
        row.claim_ids.setdefault(source_id, []).append(claim.id)

    rows = list(grouped.values())
    # A row with one filled cell is a statement, not a disagreement; give the
    # disputed rows the top of the table and leave the rest in corpus order.
    for row in rows:
        row.disputed = len(row.cells) > 1
    rows.sort(key=lambda row: (not row.disputed, row.label))
    return columns, rows
