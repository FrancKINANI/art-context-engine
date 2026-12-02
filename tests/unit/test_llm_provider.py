"""One adapter, three providers, and the gate still decides.

The point of supporting several providers is not choice: it is that the product
must not depend on one company's key to exist. OpenAI-compatible endpoints,
Anthropic's messages API and a local Ollama all answer the same question — give
me the sentences — and the span gate cannot tell which answered, which is the
property worth having.

Nothing here touches the network: the HTTP client is replaced by a handler, so
the request shape (headers, body, endpoint) is asserted rather than hoped for.
"""

from __future__ import annotations

import httpx
import pytest

from src.answer.llm import (
    _DEFAULT_BASE,
    _DEFAULT_MODEL,
    Provider,
    build_prompt,
    llm_status,
    proposals_from_json,
    provider_from_settings,
    synthesizer,
)
from src.answer.writer import Proposal, write
from src.config import settings
from src.models import (
    AuthorityTier,
    Claim,
    RightsInfo,
    Source,
    SourceType,
    Span,
    Sufficiency,
)
from src.retrieval.http import FetchError
from src.temporal import day

TEXT = "Debussy wrote the suite in 1905. The third movement sets Verlaine's poem."


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _provider(name: str, **overrides) -> Provider:
    data = dict(
        name=name,
        model="test-model",
        base_url={
            "openai": "https://api.example.com/v1",
            "anthropic": "https://api.anthropic.com",
            "ollama": "http://127.0.0.1:11434",
            "nvidia": "https://integrate.api.nvidia.com/v1",
        }[name],
        api_key=None if name == "ollama" else "sk-test",
    )
    data.update(overrides)
    return Provider(**data)


def test_openai_compatible_request_shape():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        import json

        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    reply = _provider("openai").complete("S", "U", client=_client(handler))

    assert reply == "hello"
    assert seen["url"] == "https://api.example.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    assert seen["body"]["model"] == "test-model"
    assert seen["body"]["temperature"] == 0
    assert seen["body"]["messages"][0] == {"role": "system", "content": "S"}
    assert seen["body"]["messages"][1] == {"role": "user", "content": "U"}


def test_anthropic_request_shape():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-api-key")
        seen["version"] = request.headers.get("anthropic-version")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "hello"}]})

    reply = _provider("anthropic").complete("S", "U", client=_client(handler))

    assert reply == "hello"
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["key"] == "sk-test"
    assert seen["version"]
    assert seen["body"]["system"] == "S"
    assert seen["body"]["messages"] == [{"role": "user", "content": "U"}]


def test_ollama_request_shape_and_no_key():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": "hello"}})

    reply = _provider("ollama").complete("S", "U", client=_client(handler))

    assert reply == "hello"
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    assert seen["auth"] is None
    assert seen["body"]["stream"] is False


def test_an_error_response_does_not_leak_the_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid key"})

    with pytest.raises(FetchError) as error:
        _provider("openai").complete("S", "U", client=_client(handler))
    assert "sk-test" not in str(error.value)
    assert "401" in str(error.value)


def test_a_remote_provider_refuses_a_plain_http_base_url():
    provider = _provider("openai", base_url="http://api.example.com/v1")
    with pytest.raises(FetchError):
        provider.complete("S", "U", client=_client(lambda request: httpx.Response(200)))


def test_fenced_json_is_parsed():
    raw = '```json\n{"sentences": [{"text": "A.", "claims": ["c-1"]}]}\n```'
    assert proposals_from_json(raw) == [Proposal(text="A.", claim_ids=("c-1",))]


def test_prose_around_the_json_is_ignored():
    raw = 'Here you go:\n[{"text": "A.", "claims": ["c-1"]}]\nHope this helps.'
    assert proposals_from_json(raw) == [Proposal(text="A.", claim_ids=("c-1",))]


def test_a_malformed_item_is_skipped_not_fatal():
    raw = (
        '{"sentences": ['
        '{"text": "", "claims": ["c-1"]},'
        '{"text": "A.", "claims": "not-a-list"},'
        '{"text": "B.", "claims": ["c-2"]}'
        "]}"
    )
    assert proposals_from_json(raw) == [Proposal(text="B.", claim_ids=("c-2",))]


def test_garbage_is_an_empty_list_not_an_exception():
    assert proposals_from_json("I cannot do that.") == []
    assert proposals_from_json("") == []


def test_at_most_twelve_sentences_are_taken():
    items = ",".join(f'{{"text": "S{i}.", "claims": ["c-1"]}}' for i in range(30))
    assert len(proposals_from_json(f'{{"sentences": [{items}]}}')) == 12


def test_the_prompt_carries_ids_and_bounds_the_evidence():
    claims = [
        Claim(id="c-1", text="A" * 2_000, source_ids=["s"], spans=[]),
        Claim(id="c-2", text="Short.", source_ids=["s"], spans=[]),
    ]
    system, user = build_prompt(claims, "What does it mean?")
    assert "c-1" in user and "c-2" in user
    assert "What does it mean?" in user
    assert len(user) < 2_000, "evidence must be bounded before it is sent"
    assert "JSON" in system


def test_no_provider_when_it_is_off_or_unkeyed(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "off")
    assert provider_from_settings() is None

    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_api_key", None)
    assert provider_from_settings() is None

    monkeypatch.setattr(settings, "llm_provider", "ollama")
    provider = provider_from_settings()
    assert provider is not None and provider.name == "ollama"


def test_nvidia_nim_is_the_openai_shape():
    """NIM needs no request branch: same body, same bearer header, other base."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    reply = _provider("nvidia").complete("S", "U", client=_client(handler))
    assert reply == "ok"
    assert seen["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"


def test_nim_is_accepted_as_a_name_for_nvidia(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "nim")
    monkeypatch.setattr(settings, "llm_api_key", "sk-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_base_url", "")
    provider = provider_from_settings()
    assert provider is not None
    assert provider.name == "nvidia"
    assert provider.base_url == "https://integrate.api.nvidia.com/v1"


def test_settings_never_print_a_secret():
    printed = repr(settings)
    assert "llm_api_key" not in printed
    assert "session_secret" not in printed
    assert "smtp_password" not in printed


def test_a_dead_provider_does_not_take_the_document_with_it():
    """A timeout is a missing flourish, not a missing answer."""
    def dead(claims, question):
        raise FetchError("nvidia request failed: ReadTimeout")

    kept, dropped = write(
        question="What does it mean?",
        claims=[Claim(id="c-1", text="A claim.", source_ids=["s"], spans=[])],
        sources={},
        synthesize=dead,
        sufficiency=Sufficiency.SUFFICIENT,
    )
    assert kept == [] and dropped == []


def test_the_adapter_output_still_passes_the_span_gate():
    """A provider that invents a year is a provider the gate drops."""
    source = Source(
        id="wiki", work_id="w", type=SourceType.SECONDARY,
        subtype="encyclopedia_article", title="Clair de lune",
        author="Wikipedia contributors", date_document=day(2024, 1, 1, display="2024-01-01"),
        text=TEXT, rights=RightsInfo.cc_by_sa(), authority=AuthorityTier.REFERENCE,
    )
    start = TEXT.index("The third movement")
    claim = Claim(id="c-1", text=TEXT[start:], source_ids=["wiki"],
                  spans=[Span(start=start, end=len(TEXT), text=TEXT[start:])])

    def handler(request: httpx.Request) -> httpx.Response:
        body = (
            '{"sentences": ['
            '{"text": "It sets Verlaine.", "claims": ["c-1"]},'
            '{"text": "It was written in 1802.", "claims": ["c-1"]}'
            "]}"
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": body}}]})

    kept, dropped = write(
        question="What does it set?",
        claims=[claim],
        sources={"wiki": source},
        synthesize=synthesizer(_provider("openai"), client=_client(handler)),
        sufficiency=Sufficiency.SUFFICIENT,
    )
    assert [p.text for p in kept] == ["It sets Verlaine."]
    assert dropped and "number" in dropped[0].reason


def test_a_chain_falls_through_to_the_provider_that_has_a_key(monkeypatch):
    """Production may name a hosted model first and a local one second."""
    monkeypatch.setattr(settings, "llm_provider", "nvidia, ollama")
    monkeypatch.setattr(settings, "llm_api_key", None)
    provider = provider_from_settings()
    assert provider is not None and provider.name == "ollama"


def test_a_fallback_keeps_its_own_defaults(monkeypatch):
    """A NIM model id is not a model Ollama has, nor its base URL its address."""
    monkeypatch.setattr(settings, "llm_provider", "nvidia,ollama")
    monkeypatch.setattr(settings, "llm_api_key", None)
    monkeypatch.setattr(settings, "llm_model", "minimaxai/minimax-m3.1-flash")
    monkeypatch.setattr(settings, "llm_base_url", "https://integrate.api.nvidia.com/v1")
    provider = provider_from_settings()
    assert provider is not None
    assert provider.model == _DEFAULT_MODEL["ollama"]
    assert provider.base_url == _DEFAULT_BASE["ollama"]


def test_a_typo_in_the_chain_is_an_error_not_a_quiet_fallback(monkeypatch):
    """Falling back to deterministic writing would hide the misspelling."""
    monkeypatch.setattr(settings, "llm_provider", "nvidia,nvidai")
    monkeypatch.setattr(settings, "llm_api_key", None)
    with pytest.raises(FetchError):
        provider_from_settings()


def test_off_anywhere_in_the_chain_means_no_model(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "off")
    assert provider_from_settings() is None


@pytest.mark.parametrize(
    "value, secret, expected",
    [
        ("off", None, "deterministic writer"),
        ("nvidia", "sk-test", "nvidia:minimaxai/minimax-m3.1-flash"),
        ("nvidia", None, "no key for any of them"),
        ("nvidia,ollama", None, "ollama:llama3.1"),
        # Only the first provider that can answer is resolved, so the typo is
        # reached only when nothing earlier in the chain has a key.
        ("nvidia,nvidai", None, "unknown LLM provider"),
    ],
)
def test_the_boot_line_says_which_writer_this_environment_uses(
    monkeypatch, value, secret, expected
):
    monkeypatch.setattr(settings, "llm_provider", value)
    monkeypatch.setattr(settings, "llm_api_key", secret)
    monkeypatch.setattr(settings, "llm_model", "")
    line = llm_status()
    assert expected in line
    assert "sk-test" not in line
    assert "llm:" in line
