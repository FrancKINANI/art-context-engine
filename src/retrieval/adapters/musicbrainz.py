"""MusicBrainz adapter (§5: CC0 metadata).

MusicBrainz is the one catalogue that answers, without a key, the questions a
track's Wikipedia article usually leaves implicit: when the recording was first
released, who wrote it, and which release it first appeared on. For a song that
is most of what a reader can honestly be told, and it is the difference between
a document and a refusal: a Wikipedia article plus a Wikidata item is two
sources, and the engine needs three.

The data is CC0, so nothing here is quotable prose — the statements are
serialised one per line, exactly like Wikidata's, and the rights gate renders a
citation rather than a quotation. That is not a downgrade: a release date is a
fact with a source, and the reader gets the link.

The API asks for a descriptive User-Agent and rate-limits by IP (one request a
second). This adapter makes at most three requests per work and reports a
failure as a note on the pack rather than an exception.
"""

from __future__ import annotations

import threading
import time

from src import rights as rights_mod
from src.models import AuthorityTier, Source, SourceType, Work
from src.retrieval.adapters.base import Hit, SourceAdapter
from src.retrieval.http import build_url
from src.temporal import unknown

API = "https://musicbrainz.org/ws/2"

#: MusicBrainz allows roughly one request per second per IP and answers 503
#: above it. A search, a fetch and a writer lookup are three requests in a row,
#: so they are paced here rather than by hoping the network is slow. The lock
#: matters because uvicorn serves requests on a threadpool.
_MIN_INTERVAL = 1.1
_pace_lock = threading.Lock()
_last_call = 0.0


def _pace() -> None:
    global _last_call
    with _pace_lock:
        delta = time.monotonic() - _last_call
        if delta < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - delta)
        _last_call = time.monotonic()


class MusicBrainzAdapter(SourceAdapter):
    name = "musicbrainz"
    default_subtype = "structured_data"

    # ── search ────────────────────────────────────────────────────────────

    def search(self, query: str, work: Work | None = None, limit: int = 3) -> list[Hit]:
        if work is None or not work.title:
            return []
        maker = work.primary_creator.name if work.primary_creator else ""
        words = f'recording:"{work.title}"'
        if maker:
            words += f' AND artist:"{maker}"'
        url = build_url(f"{API}/recording", {
            "query": words, "fmt": "json", "limit": max(1, limit),
        })
        data = self._json(url)
        if not data:
            return []
        hits: list[Hit] = []
        # One recording, not two: each hit costs a fetch and a writer lookup,
        # and the second-best match on a catalogue search is rarely the work.
        for item in data.get("recordings", [])[:1]:
            # 100 is the API's "the title and artist both matched exactly".
            if int(item.get("score") or 0) < 90:
                continue
            hits.append(Hit(
                adapter=self.name,
                key=item["id"],
                title=item.get("title") or work.title,
                url=f"https://musicbrainz.org/recording/{item['id']}",
                snippet=", ".join(
                    credit.get("name", "") for credit in item.get("artist-credit", [])
                ),
            ))
        return hits

    # ── fetch ─────────────────────────────────────────────────────────────

    def fetch(self, hit: Hit, work: Work) -> Source | None:
        url = build_url(f"{API}/recording/{hit.key}", {
            "inc": "releases+artist-credits+work-rels", "fmt": "json",
        })
        data = self._json(url)
        if not data:
            return None

        statements: list[dict] = []
        released = _first_release_date(data)
        if released:
            statements.append({
                "property": "P577",
                "property_label": "release date",
                "line": f"P577 release date: {released} (MusicBrainz first release)",
                "value_text": released,
                "time_raw": None,
            })

        title = data.get("title") or hit.title
        artists = ", ".join(
            credit.get("name", "") for credit in data.get("artist-credit", [])
            if credit.get("name")
        )
        lines = [f"Recording: {title}" + (f" — {artists}" if artists else "")]
        if released:
            lines.append(f"First released {released}.")
        for release in (data.get("releases") or [])[:3]:
            when = release.get("date") or ""
            country = release.get("country") or ""
            label = " · ".join(part for part in (release.get("title"), when, country) if part)
            if label:
                lines.append(f"Appears on {label}.")

        writers = self._writers(data)
        if writers:
            lines.append("Written by " + ", ".join(writers) + ".")
            statements.append({
                "property": "P50",
                "property_label": "writer",
                "line": "P50 writer: " + ", ".join(writers),
                "value_text": ", ".join(writers),
                "time_raw": None,
            })

        if len(lines) == 1 and not statements:
            return None

        # The statement lines are appended to the prose because they are the
        # spans the extractor points at: a claim must resolve inside the stored
        # text, so the serialisation the reader never sees is still part of it.
        text = "\n".join(lines + [s["line"] for s in statements])

        return self.normalize(Source(
            id=f"{self.name}:{hit.key}",
            work_id=work.id,
            type=SourceType.TERTIARY,
            subtype=self.default_subtype,
            title=f"{title} (MusicBrainz {hit.key[:8]})",
            author="MusicBrainz contributors",
            date_document=unknown("undated"),
            url=f"https://musicbrainz.org/recording/{hit.key}",
            text=text,
            language="en",
            rights=self.rights(),
            authority=AuthorityTier.REFERENCE,
        ).model_copy(update={"metadata": {"mbid": hit.key, "statements": statements}}))

    def rights(self, payload: dict | None = None):
        return rights_mod.wikidata_rights()   # CC0, same determination

    def _get(self, url: str):
        """A 503 here is the rate limiter, not a missing page, so retry it.

        MusicBrainz documents its limiter as global and answers `retry-after:
        1`; treating that as an absent source would make the third citation of
        every song disappear for a second-long reason. Two retries, then it is
        reported like any other failure.
        """
        base = len(self.errors)
        waits = (1.5, 3.0, 4.5)
        for attempt in range(len(waits) + 1):
            before = len(self.errors)
            _pace()
            response = super()._get(url)
            if response is not None:
                # Drop the 503 notes the retries left behind: the source was
                # ultimately read, and an error list is a record of what failed.
                del self.errors[base:]
                return response
            if attempt < len(waits) and any("503" in note for note in self.errors[before:]):
                time.sleep(waits[attempt])
                continue
            break
        return None

    # ── relations ─────────────────────────────────────────────────────────

    def _writers(self, recording: dict) -> list[str]:
        """Composer/lyricist credits, from the work the recording performs.

        One extra request, and only when the recording is linked to a work —
        an unlinked recording has no writer credit to report, and inventing one
        from the performer would be the exact conflation this project refuses.
        """
        work_id = None
        for relation in recording.get("relations") or []:
            if relation.get("target-type") == "work" and relation.get("work"):
                work_id = relation["work"].get("id")
                if work_id:
                    break
        if not work_id:
            return []
        data = self._json(build_url(f"{API}/work/{work_id}", {
            "inc": "artist-rels", "fmt": "json",
        }))
        if not data:
            return []
        names: list[str] = []
        for relation in data.get("relations") or []:
            kind = (relation.get("type") or "").lower()
            if kind not in ("writer", "composer", "lyricist"):
                continue
            artist = relation.get("artist") or {}
            name = artist.get("name")
            if name and name not in names:
                names.append(name)
        return names


def _first_release_date(recording: dict) -> str:
    """The earliest date MusicBrainz records for this recording.

    `first-release-date` is the field the API documents for exactly this, but
    it is often empty on older entries, so the releases are checked too. An
    unknown date stays unknown: a release *year* on the album is not the day the
    track came out, and printing it as one would be a precision the source does
    not have.
    """
    best = recording.get("first-release-date") or ""
    for release in recording.get("releases") or []:
        date = release.get("date") or ""
        if date and (not best or date < best):
            best = date
    return best
