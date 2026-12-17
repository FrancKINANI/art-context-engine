# Subtext

*What a work means, and who said so.*

Ask a question about a work of art and get a **sourced document**, not a summary:
what the dated documents say, when they said it, where they disagree, and what
nobody recorded. Every sentence is tied to a verified span in a stored source;
unknown rights means citation and link, never text.

The full design is in [`specs/SPEC.md`](specs/SPEC.md). This file is the operator's
view: how to run it, test it, and deploy it without giving away the store.

---

## Quick start

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev]'

cp .env.example .env
# development without SMTP: set ACE_REQUIRE_EMAIL_VERIFICATION=0 in .env
set -a && . ./.env && set +a

.venv/bin/uvicorn src.api.app:app --reload
# open http://localhost:8000  (API docs at /api/docs in development)
```

The app runs without Stripe and without SMTP: billing disabled means every
feature is free and no quota applies. Sign-in is the only thing that needs mail
(or the development switch).

### Turning the model on

The deterministic assembler is a complete document, so no key is required.
With a key, a model writes the thesis and every sentence still has to pass the
span gate in `src/answer/writer.py` — a proposal that cites no claim, invents an
id, states a number no span contains, or quotes text no span contains is
dropped with the reason recorded.

```bash
# in .env
ACE_LLM_PROVIDER=nvidia          # or openai, anthropic, ollama, nim
ACE_LLM_MODEL=                   # empty = the provider's default
ACE_LLM_TIMEOUT=60               # writing is slower than a page fetch
```

`ACE_LLM_API_KEY` is read from the environment; if it is unset the app reads
`./ap_key` instead (whitespace stripped), which is how a dev box keeps a test
key out of its shell history. `ap_key` is gitignored. For NVIDIA NIM the base
URL is `https://integrate.api.nvidia.com/v1` and the catalogue is per account —
`curl -H "authorization: Bearer $KEY" https://integrate.api.nvidia.com/v1/models`
lists the model ids your key may call.

### The model, per environment

`ACE_LLM_PROVIDER` accepts a chain, so each environment names its own: on
Railway that is one variable per environment (`production`, `staging`), set on
the service. Railway injects them at boot; `.env` is gitignored and only fills
variables the environment does not already define, so a local file can never
shadow a deployed one.

| Environment | `ACE_LLM_PROVIDER` | What it gets |
|---|---|---|
| production | `nvidia, ollama` | the hosted model while its key exists, the local one otherwise |
| staging | `nvidia` | the deterministic writer whenever staging holds no key — which is what staging is for |
| a laptop | `off` | no call, no spend |

Fallback rules, in order:

1. Names are tried left to right; `nim` and `nvidia-nim` are aliases for `nvidia`.
2. A provider with no `ACE_LLM_API_KEY` is skipped — `ollama` is exempt, it needs none.
3. `off` anywhere in the chain ends it: no model, deterministic document.
4. An unknown name raises instead of falling back, so a typo cannot disguise itself as a choice.
5. If nothing in the chain can answer, the deterministic assembler writes. The site is unchanged; only the thesis is ours instead of a model's.

Every boot prints one line saying which of those happened, and never the key:

```
INFO ace llm: nvidia:minimaxai/minimax-m3.1-flash at https://integrate.api.nvidia.com/v1
INFO ace llm: nvidia requested, no key for any of them — deterministic writer (set ACE_LLM_API_KEY)
```

On Railway that line is in the deploy log, so a missing key is visible in
seconds rather than as prose that reads a little flatter. `ACE_LLM_MODEL`,
`ACE_LLM_BASE_URL` and `ACE_LLM_TIMEOUT` are per environment for the same
reason. The startup command and health check live in `railway.json`;
`ACE_LLM_API_KEY` belongs in the Variables tab, never in the repo.

### Try it

```bash
curl -s localhost:8000/api/v1/works/search?q='op 111' | head
curl -s -X POST localhost:8000/api/v1/answers \
  -H 'content-type: application/json' \
  -d '{"question":"Why does the second movement sound so plain?","work_id":"beethoven-op111"}' \
  | .venv/bin/python -m json.tool | head -40
```

### Check the evidence

A document is a dated state of the evidence, not a fact. `POST /a/{id}/verify`
re-reads the cited pages (a bounded pass: at most 12 sources, 20 seconds) and
records, per claim, whether the source still contains the quoted sentence:

| Status | Meaning |
|---|---|
| `HOLDS` | the quote is on the page, word for word |
| `REWORDED` | the sentence survives a copyedit |
| `CHANGED` | the page is reachable and the quote is gone — listed under *Corrections* |
| `UNREACHABLE` | the page could not be read |
| `CITATION_ONLY` | named, not quoted, so there is no fingerprint to check |

The check reads the representation the text came from — the OpenAlex API, the
MediaWiki extract API, or the page itself — because a client-rendered landing
page would mark every scholarly claim as changed. Only public addresses are
fetched. Results are stored per document and shown on the page, with a matrix of
claims against sources where an empty cell means that source said nothing.

```bash
curl -s -X POST localhost:8000/a/<document-id>/verify -o /dev/null -w '%{http_code}\n'
```

### The record, and what a reader adds to it

Every document carries a short *On the record* strip: how many sources it cites,
how many are dated, whether it has been re-checked, and how many margin notes
readers have added. It links to `/w/<work-id>/registre`, the sheet behind the
documents, which lists in three columns what **holds** (every cited source with
its date and authority), what is still **contested** (disagreements left
standing, not averaged away) and what **nobody recorded** (the gaps). The
register is public: an audit behind a login is not an audit.

The contribution form at the foot of that page is the preservation half. A
reader quotes one sentence from a public page and gives the page's address; the
server fetches it and looks for the sentence. If it is there the note is printed
in the document's margin, attributed; if it is not, the note says so. No model
is asked whether the reading is good — a model agreeing is not evidence.

The writer's stance lives in `src/answer/llm.py::SYSTEM`: disagreements are
reported rather than resolved, silence is named rather than filled, when an
event happened is kept apart from when it was written down, and a question the
claims cannot support gets an empty document, not a paragraph.

## Tests and evaluation

```bash
.venv/bin/python -m pytest -q                 # the full suite, offline, ~1 min
.venv/bin/python -m tests.evaluation.harness  # golden set, hard gates, exit 1 on failure
```

The evaluation suite runs against **recorded HTTP fixtures** by default so the
numbers are reproducible; `--live` is available and deliberately noisy. Hard
gates (§10.2) are citation coverage, unsupported claims, hallucinations, temporal
fidelity, rights violations and refusal correctness. A change that breaks one is
reverted, not tuned.

## What is where

| Path | Responsibility |
|---|---|
| `src/models/` | The contract: `Temporal`, `RightsInfo`, `Answer`, `Block`, `Claim`, `Span` |
| `src/temporal.py`, `src/rights.py` | Precision-preserving dates; the single render/export gate |
| `src/retrieval/` | Adapters, entity resolution, claim extraction, conflict detection, ranking |
| `src/answer/` | Deterministic assembly, citation verification, deepening, export |
| `src/api/` | FastAPI routes, server-rendered reader, hardening middleware |
| `src/billing/` | Plans, entitlements, magic links, Stripe gateway |
| `src/store.py` | SQLite persistence (answers, sources, accounts, usage) |
| `tests/` | Unit, integration, evaluation and adversarial fixtures |
| `src/evidence.py`, `src/nightly.py` | Claim re-verification, and the nightly pass that diffs two ledgers into a digest |
| `deploy/` | systemd units (app + nightly timer) and Caddy config |

---

## Deploying

One uvicorn process. SQLite is the database, so do not scale workers until the
store moves to Postgres — the store serializes writes and would fight itself.

```bash
sudo useradd -r -s /usr/sbin/nologin ace
sudo mkdir -p /srv/ace && sudo chown ace: /srv/ace
sudo -u ace git clone <repo> /srv/ace
cd /srv/ace && sudo -u ace python -m venv .venv && sudo -u ace .venv/bin/pip install .
sudo cp deploy/ace.service /etc/systemd/system/ && sudo systemctl enable --now ace
sudo cp deploy/ace-nightly.service deploy/ace-nightly.timer /etc/systemd/system/
sudo systemctl enable --now ace-nightly.timer
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

`ace-nightly.timer` runs at 03:17 with a random delay and catches up a missed
night on boot. It executes `python -m src.nightly`, which is also what to run by
hand after changing an adapter:

```bash
sudo -u ace /srv/ace/.venv/bin/python -m src.nightly --limit 20 --budget 60
sudo -u ace /srv/ace/.venv/bin/python -m src.nightly --work beethoven-op111
```

The pass writes one *digest* per work and the page `/w/<work-id>` shows it: the
claims whose standing changed since the previous pass, and the documents they
came from. A claim that held yesterday and holds today is not in the digest.

Caddy terminates TLS and forwards to `127.0.0.1:8000`, so set
`ACE_TRUST_PROXY=1` and `ACE_BASE_URL=https://your.domain`.

### Configuration that must be right

| Variable | Why it matters |
|---|---|
| `ACE_ENV=production` | Enables fail-fast checks; a bad deploy refuses to boot |
| `ACE_SESSION_SECRET` | Signs session cookies. Without it, sessions are forgeable |
| `ACE_BASE_URL=https://…` | Sets the cookie `Secure` flag, HSTS, Stripe return URLs and sign-in links |
| `ACE_ALLOWED_HOSTS` | Host header allowlist; never `*` |
| `ACE_SMTP_*` | Required for sign-in links when Stripe is enabled |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_PRO` | Payments |

`python -c "from src.config import production_problems; print(production_problems())"`
prints what is still missing for this install.

### Stripe

1. Create a recurring Price (monthly) and copy its `price_...` id to `STRIPE_PRICE_PRO`.
2. Add a webhook endpoint: `https://your.domain/api/v1/webhooks/stripe`.
3. Subscribe to `checkout.session.completed`, `customer.subscription.created`,
   `customer.subscription.updated`, `customer.subscription.deleted`,
   `invoice.payment_failed`.
4. Copy the signing secret to `STRIPE_WEBHOOK_SECRET`.

The webhook is the only thing that grants Pro. The browser redirect after
checkout just says "thanks"; the plan moves when the signed event lands. Replays
are ignored by event id, so a retry cannot resurrect a cancelled plan.

### Backups

`data/runtime/ace.sqlite3` is the whole state: answers, sources, accounts, usage.
Back it up with `sqlite3 ace.sqlite3 ".backup /backups/ace-$(date +%F).sqlite3"`;
copying the file while the process writes is not a backup.

---

## Security model

What is enforced in code, and where:

| Control | Implementation |
|---|---|
| Sign-in proves the address | One-time link (32-byte token, SHA-256 at rest, 15 min, single use) |
| Sessions are signed, not guessable | HMAC-SHA256 cookie; random opaque user ids |
| No account enumeration | Sign-in answers identically for known and unknown addresses |
| Cookie theft is limited | `HttpOnly`, `SameSite=Lax`, `Secure` when `ACE_BASE_URL` is https |
| Sign-in links are not cached | `Cache-Control: no-store` on account/auth responses |
| Private annotations stay private | Every row carries an owner; every read filters on it |
| Per-browser free quota | Server-issued anonymous id, so one visitor cannot drain another's |
| Scraping / quota farming | Per-IP sliding window; tighter on sign-in |
| Request body flood | `ACE_MAX_BODY_BYTES`, rejected with 413 before the pipeline |
| Stored XSS from cited sources | Everything HTML-escaped; only `http(s)` URLs become links |
| Script injection | CSP without `unsafe-inline`; CSS and JS are `/static` files |
| Clickjacking, sniffing, referer leak | `frame-ancestors 'none'`, `nosniff`, `no-referrer` |
| Webhook forgery | Stripe signature verification; unsigned events are rejected |
| Webhook replay | Processed event ids are recorded and skipped |
| Host header tricks | `TrustedHostMiddleware` allowlist |
| Error leakage | Unhandled errors return `{"error":"internal_error"}` and are logged |

Known limitations, stated rather than hidden:

- **Rate limits are per process.** Run one worker (which SQLite wants anyway) or
  move the counters to Redis/the database.
- **Anonymous identity is a cookie.** Clearing it is a new trial; the IP limit is
  what bounds that.
- **A leaked sign-in email is a leaked link** for fifteen minutes. That is the
  trade of passwordless auth; the token is single-use.
- **No CSRF tokens**, because session cookies are `SameSite=Lax` and every
  state-changing route is a POST. Revisit if a cross-site integration appears.
- **Answers are public permalinks.** Anyone with an answer id can read the
  document. That is deliberate; it is how a reader shares an explanation.

If you change something in that table, change the test that guards it in
`tests/integration/test_security.py` in the same commit.

## Licence and rights posture

The engine is a context tool; it does not redistribute text it has no right to
display. Rights are determined at ingest, and the render/export gates are the
only path to output (`src/rights.py`). A source with unknown rights appears as
metadata and a link — never as text.
