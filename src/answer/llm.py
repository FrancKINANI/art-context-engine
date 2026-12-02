"""Three providers, one contract, and a gate that cannot tell them apart (§4.7).

The product must not depend on one company's key to exist. OpenAI-compatible
endpoints, Anthropic's messages API and a local Ollama all answer the same
question — give me sentences and the claim ids they rest on — and the span gate
in `writer.py` judges the answer without knowing who gave it.

This module is deliberately thin, because every line in it is a line the gate
cannot check:

* the provider returns **text**, not decisions: the model never chooses what to
  cite, only which of the given claims a sentence rests on;
* the request shape is the only thing that differs between providers, so that is
  the only thing that is branched on;
* failures raise `FetchError` with the status and the provider name, never the
  key and never the response body (a body can echo the prompt);
* a remote endpoint must be https. Ollama on loopback may be http, because that
  is how it ships and the traffic never leaves the machine;
* the evidence sent is bounded (40 claims, 400 characters each), so a long
  article cannot be used to push the prompt past the model's window or to bury
  an instruction in it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import urlparse

from src.answer.writer import MAX_SENTENCES, MAX_SENTENCE_CHARS, Proposal, Synthesizer
from src.config import settings
from src.models import Claim
from src.retrieval.http import FetchError

MAX_CLAIMS = 40
MAX_CLAIM_CHARS = 400
MAX_CLAIM_IDS = 10

_DEFAULT_MODEL = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "ollama": "llama3.1",
    # NVIDIA NIM speaks the OpenAI chat-completions shape; only the base URL and
    # the model catalogue differ, so it needs no request branch of its own. The
    # catalogue is per account, so set ACE_LLM_MODEL to a model your key lists
    # at /v1/models; this default is one that answers the prompt in seconds with
    # the requested JSON, not a promise that every catalogue carries it.
    "nvidia": "minimaxai/minimax-m3.1-flash",
}
_DEFAULT_BASE = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "ollama": "http://127.0.0.1:11434",
    "nvidia": "https://integrate.api.nvidia.com/v1",
}

#: Names a person is likely to type for the same endpoint.
_ALIASES = {"nim": "nvidia", "nvidia-nim": "nvidia"}
_LOOPBACK = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

#: The agent's stance, not just its output format.
#:
#: A chatbot asked about a painting will produce a fluent paragraph whether or
#: not anything supports it, and a notebook tool will summarise whatever it was
#: fed. Neither has to show a reader where a sentence came from. This writer is
#: the opposite trade: every sentence is a claim with a dated source behind it,
#: and the interesting parts of a work's record — the disagreements, the
#: silence, the distance between when a thing happened and when it was written
#: down — are content, not noise to smooth over.
#:
#: The rules below are the whole doctrine. They are enforced downstream
#: (`proposals_from_json` drops uncited sentences, the assembler refuses an
#: unsupported thesis), so a model that ignores them loses sentences rather than
#: adding them.
SYSTEM = (
    "You write a short explanatory document about a work of art from a fixed set "
    "of dated claims, for a publication whose promise is that a reader can check "
    "every sentence. Return JSON of the form "
    '{"sentences": [{"text": "...", "claims": ["<claim id>"]}]}. '
    "\n\n"
    "Every sentence must cite at least one claim id from the evidence. Copy "
    "dates, numbers and quotations exactly as the evidence prints them; never "
    "add a fact that is not in a claim. "
    "\n\n"
    "Where the claims disagree, that is the finding: state both positions, name "
    "which source holds which, and do not average them, rank them by plausibility "
    "or choose a winner the evidence has not chosen. Never write 'scholars "
    "agree', 'it is widely considered' or 'critics generally' unless a claim "
    "says exactly that. "
    "\n\n"
    "Where the claims are silent, say what is not recorded instead of filling it "
    "from background knowledge, however certain that knowledge feels. "
    "\n\n"
    "Keep the two dates apart: when something happened, and when the document "
    "that attests it was written. A late account of an early event is reported as "
    "late. Preserve hedges ('probably', 'circa', 'attributed to') as hedges — do "
    "not turn a conjecture into a fact. "
    "\n\n"
    "If the claims cannot support the question, return "
    '{"sentences": []} rather than an essay. An empty document is an honest '
    "answer; an unsupported paragraph is not. "
    "\n\n"
    "Do not address the reader, do not add a preamble, do not use markdown. Write "
    "in the language of the question."
)


@dataclass(frozen=True)
class Provider:
    """One endpoint, one model. `name` selects the request shape, nothing else."""
    name: str
    model: str
    base_url: str
    # repr=False: a provider is printed by tracebacks and by any debug log that
    # names the object, and a key that leaks there is a key that is spent.
    api_key: str | None = field(default=None, repr=False)
    timeout: float = 20.0

    def complete(self, system: str, user: str, *, client=None) -> str:
        _check_endpoint(self)
        if client is None:
            import httpx

            client = httpx.Client(timeout=self.timeout, follow_redirects=False)
        try:
            response = client.post(
                self._endpoint(),
                headers=self._headers(),
                json=self._body(system, user),
            )
        except Exception as exc:  # httpx.HTTPError and anything the transport raises
            raise FetchError(f"{self.name} request failed: {type(exc).__name__}") from exc
        if not 200 <= response.status_code < 300:
            raise FetchError(f"{self.name} answered {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise FetchError(f"{self.name} answered no JSON") from exc
        return self._text(payload)

    def _endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if self.name == "anthropic":
            return f"{base}/v1/messages"
        if self.name == "ollama":
            return f"{base}/api/chat"
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        if self.name == "anthropic":
            return {
                "x-api-key": self.api_key or "",
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
        if self.name == "ollama":
            return {"content-type": "application/json"}
        return {
            "authorization": f"Bearer {self.api_key or ''}",
            "content-type": "application/json",
        }

    def _body(self, system: str, user: str) -> dict:
        if self.name == "anthropic":
            return {
                "model": self.model,
                "max_tokens": 1_200,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
        if self.name == "ollama":
            return {
                "model": self.model,
                "stream": False,
                "options": {"temperature": 0},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            }
        return {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }

    def _text(self, payload: dict) -> str:
        try:
            if self.name == "anthropic":
                return payload["content"][0]["text"]
            if self.name == "ollama":
                return payload["message"]["content"]
            return payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise FetchError(f"{self.name} answered an unexpected shape") from exc


def _check_endpoint(provider: Provider) -> None:
    """https for anything remote; http only where the traffic stays local."""
    parsed = urlparse(provider.base_url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and (parsed.hostname or "") in _LOOPBACK:
        return
    raise FetchError(f"{provider.name} needs an https endpoint")


def build_prompt(claims: Sequence[Claim], question: str) -> tuple[str, str]:
    """The evidence, bounded and labelled. The model cites ids, never text."""
    lines = []
    for claim in list(claims)[:MAX_CLAIMS]:
        text = " ".join((claim.text or "").split())[:MAX_CLAIM_CHARS]
        lines.append(f"[{claim.id}] {text}")
    user = f"Question: {question.strip()[:500]}\n\nEvidence:\n" + "\n".join(lines)
    return SYSTEM, user


def _decode(raw: str):
    """The first JSON value in the text, tolerating fences and chatter."""
    text = raw.strip()
    if "```" in text:
        parts = text.split("```")
        if len(parts) >= 3:
            text = parts[1]
    text = text.lstrip()
    if text[:4].lower() == "json":
        text = text[4:]
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char in "[{":
            try:
                return decoder.raw_decode(text[index:])[0]
            except json.JSONDecodeError:
                return None
    return None


def proposals_from_json(raw: str) -> list[Proposal]:
    """What the model said, as proposals the gate can judge. Never raises."""
    payload = _decode(raw)
    items = payload.get("sentences") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    proposals: list[Proposal] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        ids = item.get("claims", item.get("claim_ids"))
        if not isinstance(text, str) or not text.strip():
            continue
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            continue
        proposals.append(Proposal(
            text=" ".join(text.split())[:MAX_SENTENCE_CHARS],
            claim_ids=tuple(ids[:MAX_CLAIM_IDS]),
        ))
        if len(proposals) >= MAX_SENTENCES:
            break
    return proposals


def synthesizer(provider: Provider, *, client=None) -> Synthesizer:
    """Bind a provider to the contract `assemble` expects.

    `client` exists for tests: the request shape is asserted through an
    `httpx.MockTransport`, so no test needs a key or a network.
    """

    def synthesize(claims: Sequence[Claim], question: str) -> list[Proposal]:
        system, user = build_prompt(claims, question)
        return proposals_from_json(provider.complete(system, user, client=client))

    # Carried on the callable so a document can record which model wrote it
    # (§4.7), without widening the Synthesizer signature for one string.
    synthesize.model = f"{provider.name}:{provider.model}"  # type: ignore[attr-defined]
    return synthesize


def _names(raw: str) -> list[str]:
    """`ACE_LLM_PROVIDER` may name a chain: `nvidia,ollama`."""
    return [part for part in re.split(r"[,\s]+", (raw or "").strip().lower()) if part]


def _canonical(name: str) -> str:
    return _ALIASES.get(name, name)


def provider_from_settings() -> Provider | None:
    """The first provider in the chain that can actually answer, or None.

    The value may be a chain — `nvidia,ollama` — so each environment (Railway
    production, staging, a dev box) states what it prefers and what it will
    settle for, without needing different code. A provider named without a key
    is skipped; a provider named but unknown raises, because a typo must not
    look like a deliberate choice to write deterministically.

    None is not a failure: it means the deterministic assembler writes the
    document, which is a complete document (§3.7).
    """
    for position, raw in enumerate(_names(settings.llm_provider)):
        name = _canonical(raw)
        if name in ("off", "none"):
            return None
        if name not in _DEFAULT_MODEL:
            raise FetchError(f"unknown LLM provider: {name}")
        if name != "ollama" and not settings.llm_api_key:
            continue
        # `ACE_LLM_MODEL` and `ACE_LLM_BASE_URL` describe the provider named
        # first; a fallback keeps its own catalogue default, because a NIM model
        # id is not a model Ollama has, and a NIM base URL is not where Ollama
        # listens.
        primary = position == 0
        return Provider(
            name=name,
            model=(settings.llm_model if primary else "") or _DEFAULT_MODEL[name],
            base_url=(settings.llm_base_url if primary else "") or _DEFAULT_BASE[name],
            api_key=settings.llm_api_key,
            timeout=settings.llm_timeout,
        )
    return None


def llm_status() -> str:
    """One line for the boot log: which writer this environment will use.

    Written for the deploy, not for the developer. "No key in this environment"
    is otherwise invisible — the site keeps working, so nobody notices the model
    was never called — and the line never carries the key, only whether one
    resolved.
    """
    names = [_canonical(part) for part in _names(settings.llm_provider)]
    if not names or names[0] in ("off", "none"):
        return "llm: off — deterministic writer"
    try:
        provider = provider_from_settings()
    except FetchError as exc:
        return f"llm: {exc} — deterministic writer"
    if provider is None:
        return (
            f"llm: {' -> '.join(names)} requested, no key for any of them "
            "— deterministic writer (set ACE_LLM_API_KEY)"
        )
    return f"llm: {provider.name}:{provider.model} at {provider.base_url}"
