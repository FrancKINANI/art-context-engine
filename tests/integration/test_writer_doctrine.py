"""The writer's stance, checked end to end rather than asserted in a docstring.

`src/answer/llm.py::SYSTEM` promises four things: a sentence exists only
because a dated claim supports it; a disagreement is reported, not harmonised;
silence is named, not filled; and a question the evidence cannot answer gets an
empty document. A prompt is not a guarantee — a model can ignore all of it — so
each rule is tested where the reader meets it: the assembled document.

The model here is a fake that does exactly what the prompt forbids. If the
document still behaves, the doctrine survives the writer rather than depending
on its obedience.
"""

from __future__ import annotations

import httpx
import pytest

from src.answer.llm import Provider, synthesizer
from src.answer.writer import Proposal
from src.models import BlockKind, Sufficiency
from src.service import answer_question, clear_cache

pytestmark = pytest.mark.usefixtures("fixture_mode")

QUESTION = "Why does the second movement sound so plain?"


@pytest.fixture(autouse=True)
def _clear():
    clear_cache()
    yield
    clear_cache()


def test_a_refusal_never_reaches_the_model_even_when_it_would_answer():
    """A work the corpus cannot support is a refusal, not an invitation to chat."""
    calls: list[str] = []

    def chatty(claims, question):
        calls.append(question)
        return [Proposal(
            text="It is about the fragility of power and the fall of kings.",
            claim_ids=(claims[0].id,),
        )]

    result = answer_question(
        "What does Humpty Dumpty mean?", work_id="humpty-dumpty", synthesize=chatty
    )
    assert result.answer.sufficiency is Sufficiency.INSUFFICIENT
    assert calls == [], "the writer was called to write prose the evidence refuses"
    assert result.answer.model == "deterministic-v1"
    printed = " ".join(block.text for block in result.answer.blocks).lower()
    assert "fragility of power" not in printed


def test_a_model_cannot_harmonise_a_conflict_the_sources_left_open():
    """The disagreement is structural; the writer cannot vote it away."""
    calls: list[str] = []

    def harmonizer(claims, question):
        calls.append(question)
        return [Proposal(
            text=(
                "Scholars agree that the movement is a lament, and its plainness "
                "is a deliberate effect."
            ),
            claim_ids=(claims[0].id,),
        )]

    result = answer_question(QUESTION, work_id="beethoven-op111", synthesize=harmonizer)
    assert calls, "this document has evidence, so the writer should have been asked"

    open_conflicts = [
        conflict for conflict in result.pack.conflicts
        if conflict.resolution.value == "UNRESOLVED"
    ]
    assert open_conflicts, "the fixture corpus should leave a disagreement standing"

    conflict_blocks = [
        block for block in result.answer.blocks if block.kind is BlockKind.CONFLICT
    ]
    assert conflict_blocks, "an unresolved conflict must be printed as a conflict block"
    printed_ids = {cid for block in conflict_blocks for cid in block.conflict_ids}
    assert {conflict.id for conflict in open_conflicts} <= printed_ids

    # The reader meets the positions in the rendered document, not in the block
    # text: both values are on the page, with the sources that hold them.
    from src.api import reader

    page = reader.page(result.answer, result.pack, result.sources)
    for conflict in open_conflicts:
        for position in conflict.positions:
            value = position.value_text or str(position.value or "")
            if value:
                assert value in page, f"a position ({value}) was dropped from the page"
    assert "scholars agree" not in page.lower()
    printed = " ".join(block.text for block in result.answer.blocks)
    assert "consensus" not in printed.lower()


def test_the_doctrine_is_in_the_request_and_the_gate_still_disposes():
    """What the provider is told, and what survives its answer, in one pass."""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.append(json.loads(request.content))
        body = (
            '{"sentences": ['
            '{"text": "Scholars agree on the reading.", "claims": ["C1"]},'
            '{"text": "It was composed in 1822.", "claims": ["C1"]}'
            "]}"
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": body}}]})

    provider = Provider(
        name="openai",
        model="fake-model",
        base_url="https://example.invalid/v1",
        api_key="test-key",
        timeout=5,
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = answer_question(
        QUESTION,
        work_id="beethoven-op111",
        synthesize=synthesizer(provider, client=client),
    )

    assert seen, "the provider was never called"
    system = seen[0]["messages"][0]
    assert system["role"] == "system"
    doctrine = system["content"].lower()
    assert "that is the finding" in doctrine          # disagreement is content
    assert "do not average" in doctrine
    assert "what is not recorded" in doctrine          # silence is content
    assert "keep the two dates apart" in doctrine      # event vs attestation
    assert "rather than an essay" in doctrine          # empty document is an answer
    assert "every sentence must cite" in doctrine

    printed = " ".join(block.text for block in result.answer.blocks).lower()
    assert "scholars agree" not in printed
    assert result.pack.conflicts, "the pack still carries the disagreement"
