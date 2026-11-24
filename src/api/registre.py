"""The register of a work: what its documents keep, dispute and leave blank.

This is the page that answers the question a reader actually has after the
third good answer — *why this, and not a chatbot?* A model can produce a
paragraph about a painting on demand; it cannot show you that the paragraph is
built from eleven dated documents, that two of them disagree about the
completion date, that nobody recorded what the patron paid, and that the
sentence about the second movement has been re-read against its source six
times without changing.

So the register is not a feed and not a dashboard. It is the sheet behind the
documents, one column of what holds, one of what is still contested, one of
what is missing. Nothing on it is generated at request time: every line comes
from a stored document, a stored source, a stored check.

The other half of the page is an invitation. Preservation is not a slogan the
product can print; it has to be a thing a reader can do in ninety seconds. The
invitation at the foot states the rule exactly as the code enforces it — quote
a sentence, give the page, a machine looks for the sentence — so a contributor
knows before writing whether their note can stand.
"""

from __future__ import annotations

from src.api.reader import BRAND, esc, safe_url, shell, _date_of, _short_title
from src.models import Answer, ContextPack, Source


def _source_key(source: Source) -> str:
    """One source, even when two documents cite it through different records."""
    return source.url or f"{source.author}\u0000{source.title}"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _conflict_key(conflict) -> tuple:
    values = tuple(sorted(str(p.value_text or p.value or "") for p in conflict.positions))
    return (conflict.subject, conflict.predicate, values)


def _open_conflicts(pack: ContextPack) -> list:
    """Only what the sources left standing; a settled conflict is not news."""
    return [c for c in pack.conflicts if c.resolution.value == "UNRESOLVED"]


def totals(entries) -> tuple[int, int]:
    """Distinct open disagreements and distinct gaps across the given packs.

    Deduplicated across documents on purpose: eleven questions about one sonata
    do not create eleven disagreements, and a front page that counted them that
    way would be inflating the thing it sells.
    """
    conflicts: set[tuple] = set()
    gaps: set[str] = set()
    for _answer, pack in entries:
        if pack is None:
            continue
        conflicts.update(_conflict_key(c) for c in _open_conflicts(pack))
        gaps.update(gap.description for gap in pack.gaps)
    return len(conflicts), len(gaps)


# ═══════════════════════════════════════════════════════════════════════════
# THE BAND ON EVERY DOCUMENT
# ═══════════════════════════════════════════════════════════════════════════

def record_band(
    answer: Answer,
    sources: dict[str, Source],
    *,
    ledger=None,
    notes: int = 0,
) -> str:
    """One strip that says what this document adds to a record people share.

    Deliberately four facts and two links, not a call to action. If the figures
    are unimpressive — three sources, never re-checked — they should look
    unimpressive, because that is the honest state of a young document.
    """
    count = len(sources)
    dated = sum(1 for s in sources.values() if _date_of(s) != "undated")
    if ledger is not None and ledger.checked_at is not None:
        checked = f"re-checked {ledger.checked_at:%d %B %Y}"
    else:
        checked = "not re-checked since it was written"

    note_line = (
        _plural(notes, "reader note") + " in the margin"
        if notes else "the margin is open"
    )

    return f"""<section class="record" id="record">
  <p class="record-line">
    <span class="record-mark">On the record</span>
    <span>{_plural(count, "source")}, {dated} dated</span>
    <span>{esc(checked)}</span>
    <span>{esc(note_line)}</span>
    <a class="record-link" href="/w/{esc(answer.work_id)}/registre">the work's register <span aria-hidden="true">→</span></a>
    <a class="record-link" href="#margin">add what you know <span aria-hidden="true">→</span></a>
  </p>
  <p class="record-note">Everything above is held as a dated claim with a source
    behind it. A reader can correct a sentence, point at a document the writer
    missed, or say what nobody recorded — and the check is the same one the
    document itself passed.</p>
</section>"""


# ═══════════════════════════════════════════════════════════════════════════
# THE PAGE
# ═══════════════════════════════════════════════════════════════════════════

def registre_page(
    work,
    entries: list[tuple[Answer, ContextPack | None, dict[str, Source], object]],
    *,
    notes: int = 0,
) -> str:
    """`entries` is one tuple per document: answer, pack, sources, ledger."""
    seen: dict[str, dict] = {}
    conflicts: dict[tuple, tuple] = {}
    gaps: dict[str, str] = {}
    documents = 0

    for answer, pack, sources, _ledger in entries:
        documents += 1
        for source in sources.values():
            entry = seen.get(_source_key(source))
            if entry is None:
                seen[_source_key(source)] = {"source": source, "docs": 1}
            else:
                entry["docs"] += 1
        if pack is None:
            continue
        for conflict in _open_conflicts(pack):
            conflicts.setdefault(_conflict_key(conflict), (conflict, answer))
        for gap in pack.gaps:
            gaps.setdefault(gap.description, gap.gap_type)

    core = " · ".join(
        part for part in (
            work.primary_creator.name if work.primary_creator else "",
            work.date_created.display if work.date_created else "",
        ) if part
    )

    # ── what holds ────────────────────────────────────────────────────────
    rows = []
    ordered = sorted(
        seen.values(),
        key=lambda e: (e["source"].author.casefold(), e["source"].title.casefold()),
    )
    for number, entry in enumerate(ordered, start=1):
        source = entry["source"]
        href = safe_url(source.url)
        title = f"<em>{esc(source.title)}</em>"
        if href:
            title = f'<a href="{href}" rel="noopener nofollow">{title}</a>'
        rows.append(
            f'<li><span class="n" aria-hidden="true">{number:02d}</span>'
            f'<span class="who">{esc(source.author)} — {title}'
            f'<span class="when">{esc(_date_of(source))} · '
            f'{esc(source.authority.value)} · '
            f'{_plural(entry["docs"], "document")}</span></span></li>'
        )
    sources_html = (
        f'<ol class="srcs">{"".join(rows)}</ol>' if rows else
        '<p class="drift-empty">No source has been recorded on this work yet.</p>'
    )

    # ── what is contested ─────────────────────────────────────────────────
    contested = []
    for conflict, answer in conflicts.values():
        positions = "".join(
            f'<div class="pos"><p class="pos-value">{esc(position.value_text or position.value or "—")}</p>'
            f'<p class="pos-src">{esc(position.source_title)}</p></div>'
            for position in conflict.positions
        )
        contested.append(
            f'<article class="conflict">'
            f'<header class="conflict-head"><span class="chip chip-warn">Left standing</span>'
            f'<h3 class="conflict-q">{esc(conflict.question or conflict.subject)}</h3></header>'
            f'<div class="positions">{positions}</div>'
            f'<p class="verdict">In <a href="/a/{esc(answer.id)}">{esc(_short_title(answer.question, 70))}</a>'
            f' — no document has settled it.</p></article>'
        )
    contested_html = "".join(contested) or (
        '<p class="drift-empty">No disagreement between the recorded sources yet. '
        "That is a statement about this record, not about the work.</p>"
    )

    # ── what nobody recorded ──────────────────────────────────────────────
    gap_items = "".join(f"<li>{esc(text)}</li>" for text in gaps)
    gaps_html = (
        f'<div class="gaps"><ul>{gap_items}</ul></div>' if gap_items else
        '<p class="drift-empty">Nothing is marked as unrecorded. Absence of a gap '
        "is not proof that the record is complete.</p>"
    )

    first = f"/a/{entries[0][0].id}#margin" if entries else "/"
    dateline = "".join(
        f"<span>{esc(part)}</span>" for part in (
            _plural(documents, "document"),
            _plural(len(seen), "source"),
            _plural(len(conflicts), "disagreement") + " left standing",
            _plural(len(gaps), "thing") + " nobody recorded",
            _plural(notes, "reader note"),
        )
    )

    body = f"""<main id="main"><div class="wrap">
<header class="page-head work-head">
  <p class="kicker">The register</p>
  <h1>What the record says about {esc(work.title)}.</h1>
  <p class="work-credit">{esc(core)}</p>
  <p class="work-dateline">{dateline}</p>
</header>

<section class="work-docs" id="holds">
  <h2 class="sec-h">What holds</h2>
  <p class="drift-note">Every source below is cited by at least one document on
    this work, with the date it was written and how far it can be trusted. Nothing
    here was fetched for this page; it is the record as the documents left it.</p>
  {sources_html}
</section>

<section class="work-docs" id="contested">
  <h2 class="sec-h">What is still contested</h2>
  <p class="drift-note">Two dated sources say different things and no document
    has chosen between them. That is not a defect to be edited away: a reader who
    only ever sees the consensus cannot tell which parts of a work's history are
    actually settled.</p>
  {contested_html}
</section>

<section class="work-docs" id="unrecorded">
  <h2 class="sec-h">What nobody recorded</h2>
  <p class="drift-note">The blank spaces. They are printed because a reader
    should be able to tell an empty archive from an untouched question.</p>
  {gaps_html}
</section>

<section class="smallprint" id="add">
  <h2 class="smallprint-title">Help keep it true</h2>
  <div class="smallprint-grid">
    <div class="smallprint-item"><h3>Quote one sentence</h3><p>Copy a sentence
      exactly as a public page prints it, including punctuation. A phrase under
      forty characters cannot be checked and is refused.</p></div>
    <div class="smallprint-item"><h3>Give the page</h3><p>The address of the page
      the sentence is on. It is fetched and read; the checks that keep this
      server safe apply to it too.</p></div>
    <div class="smallprint-item"><h3>The quote is the check</h3><p>No model is
      asked whether your reading is good. If the sentence is on the page it is
      printed in the margin, attributed to you; if it is not, the note says why.
      </p></div>
  </div>
  <p class="rate-note">A correction that survives the check is worth more than a
    paragraph of agreement. <a class="rate-cta" href="{esc(first)}">Write in a
    margin <span aria-hidden="true">→</span></a></p>
</section>

<p class="drift-note"><a href="/w/{esc(work.id)}">All documents on this work</a>
  · <a href="/">Ask about another work</a></p>
</div></main>"""

    return shell(
        f"The register · {work.title} · {BRAND}",
        body,
        description=(
            f"What the documents on {work.title} hold, what their sources still "
            "disagree about, and what nobody recorded."
        ),
        path=f"/w/{work.id}/registre",
        active="works",
    )
