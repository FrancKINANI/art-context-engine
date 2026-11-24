"""Marketing and account pages: pricing, account, small messages.

Deliberately spare. The pitch is one sentence — "what a work means, and who said
so" — and the rate card says what the free tier gives you and what Pro removes.
No feature grid that implies the free tier is dishonest, because it is not: the
citations, the conflicts and the refusals are the same on both plans.

These pages are set as pages of the paper, not as a product page: a headline and
a deck, two columns divided by a vertical rule, and the small print at the foot
in three columns. Nothing is a card and nothing floats — the sheet draws no
horizontal rules, so division is done by space and a single vertical mark, the
same way the document page divides its text from its rail.

The pages share the reader's shell (`reader.shell`) so the masthead, the theme
toggle and the type scale never drift between a document and the page that sells
it.
"""

from __future__ import annotations

import html
from datetime import datetime

from src.api.reader import BRAND, shell


def esc(value: object) -> str:
    return html.escape(str(value or ""))


#: What each plan is for, in one sentence. The feature lists come from
#: `src.billing.plans`, so this dict never restates them.
_PITCH = {
    "free": "Enough to test whether the evidence holds up. No card, no account.",
    "pro": "For readers who come back: the same document, without the monthly ceiling.",
}

_SMALLPRINT = (
    (
        "How answers are counted",
        "One document per answer, counted in the calendar month it was written. "
        "A question that refuses for lack of evidence still counts: it cost the "
        "same corpus work, and it is a real result, not a failure.",
    ),
    (
        "What is never paywalled",
        "Citations, disagreements, gaps and refusals are identical on both plans. "
        "Pro removes a monthly ceiling and nothing else — the free document is "
        "not a worse document.",
    ),
    (
        "Quotation and licence",
        "Quoted text appears only where the source's licence allows it. Where it "
        "does not, you get the link and the date. A link is not a downgrade.",
    ),
)


_ALLOWANCE = (
    (
        "When the count resets",
        "The allowance is counted per calendar month and starts again on the "
        "first of the next one, in UTC. There is no rolling window and no "
        "carry-over.",
    ),
    (
        "What counts as an answer",
        "One assembled document, whether it argues a reading, reports a gap or "
        "refuses for lack of evidence. A refusal is a result: it cost the same "
        "corpus work.",
    ),
    (
        "When the allowance runs out",
        "Writing stops until the month turns. Nothing is deleted, no document "
        "becomes private, and every link you already have keeps working.",
    ),
)


def _price_parts(display: str) -> tuple[str, str]:
    """`"€9 / month"` → `("€9", "/ month")`; `"€0"` → `("€0", "")`.

    The display string is configuration, so it is split rather than parsed for
    a number: a currency or a cadence can change without touching the view.
    """
    amount, slash, cadence = display.partition("/")
    cadence = ("/" + cadence).strip() if slash else ""
    return amount.strip(), cadence


def _rate(plan, *, featured: bool, billing_enabled: bool, number: str) -> str:
    amount, cadence = _price_parts(plan.price_display)
    features = "".join(f"<li>{esc(f)}</li>" for f in plan.features)
    stamp = '<span class="rate-stamp">Unlimited</span>' if plan.is_unlimited else ""

    if featured and billing_enabled:
        foot = f"""
      <form class="rate-form" method="post" action="/billing/subscribe">
        <label class="sr-only" for="plan-email">Email for your receipt</label>
        <input id="plan-email" type="email" name="email"
               placeholder="you@example.com" required autocomplete="email">
        <button type="submit">Subscribe</button>
      </form>
      <p class="rate-note">Billed by Stripe. Cancel any time from your account.</p>"""
    elif featured:
        foot = (
            '<p class="rate-note">Payments are not configured on this install — '
            "every feature is free.</p>"
        )
    else:
        foot = (
            '<p class="rate-note">No account needed to try it.</p>'
            '<a class="rate-cta" href="/">Ask about a work <span aria-hidden="true">→</span></a>'
        )

    cadence_html = (
        f'<span class="rate-cadence">{esc(cadence)}</span>' if cadence else ""
    )
    return f"""  <article class="rate{' rate-pro' if featured else ''}">
    <p class="rate-no">{esc(number)}</p>
    <div class="rate-head"><h2 class="rate-name">{esc(plan.name)}</h2>{stamp}</div>
    <p class="rate-price"><b>{esc(amount)}</b>{cadence_html}</p>
    <p class="rate-pitch">{esc(_PITCH.get(plan.id, ''))}</p>
    <ul class="rate-list">{features}</ul>
    <div class="rate-foot">{foot}
    </div>
  </article>"""


def pricing_page(plans, *, billing_enabled: bool) -> str:
    cards = "".join(
        _rate(
            plan,
            featured=plan.id == "pro",
            billing_enabled=billing_enabled,
            number=f"{i:02d}",
        )
        for i, plan in enumerate(plans, start=1)
    )
    smallprint = "".join(
        f'<div class="smallprint-item"><h3>{esc(title)}</h3><p>{esc(text)}</p></div>'
        for title, text in _SMALLPRINT
    )
    dateline = datetime.now().strftime("%B %Y")

    body = f"""<main id="main"><div class="wrap">
<header class="page-head rates-head">
  <p class="kicker">Plans &amp; rates</p>
  <h1>Two ways to read.</h1>
  <p class="rates-deck">Every answer is a document: what the dated sources say,
    where they disagree, and what nobody recorded. The citations, the conflicts
    and the refusals are identical on every plan — Pro only removes the monthly
    ceiling.</p>
  <p class="rates-dateline">
    <span>Rates</span><span>No card to start</span><span>{esc(dateline)}</span>
  </p>
</header>

<section class="rates" aria-label="Plans">
{cards}
</section>

<section class="smallprint" aria-labelledby="smallprint-title">
  <h2 class="smallprint-title" id="smallprint-title">The small print</h2>
  <div class="smallprint-grid">{smallprint}</div>
</section>
</div></main>"""

    return shell(
        f"Plans & pricing · {BRAND}",
        body,
        description=(
            "Free to try, Pro to keep reading. The same sourced document — "
            "citations, conflicts and gaps — on every plan."
        ),
        path="/pricing",
        active="pricing",
        jsonld=_pricing_jsonld(),
    )


def _pricing_jsonld() -> dict:
    from src.api.reader import _canonical

    page = _canonical("/pricing")
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebPage",
                "@id": page,
                "url": page,
                "name": f"Plans & pricing · {BRAND}",
                "description": (
                    "What the free plan gives you, what Pro removes, and what is "
                    "never behind a paywall."
                ),
                "inLanguage": "en",
                "isPartOf": {"@type": "WebSite", "@id": f"{_canonical('/')}#website"},
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": BRAND,
                     "item": _canonical("/")},
                    {"@type": "ListItem", "position": 2, "name": "Plans & pricing",
                     "item": page},
                ],
            },
        ],
    }


def account_page(account: dict, *, billing_enabled: bool) -> str:
    usage = int(account.get("used_this_month", 0) or 0)
    limit = account.get("limit")
    # Billing switched off means nothing is metered, whatever the plan's
    # configured ceiling is; showing "4 of 5 left" on an install that refuses
    # nothing would be a lie told in the name of a limit.
    unlimited = limit is None or not billing_enabled
    remaining = "Unlimited" if unlimited else max(0, int(limit) - usage)

    if unlimited:
        meter = (
            '<p class="account-note">No monthly ceiling here — every document '
            "this install writes is free.</p>"
            if not billing_enabled else
            '<p class="account-note">No monthly ceiling on this plan.</p>'
        )
        allowance = '<span class="fact-unit">no ceiling</span>'
    else:
        limit = int(limit)
        meter = (
            f'<progress class="meter" max="{limit}" value="{min(usage, limit)}">'
            f"{usage} of {limit} answers used</progress>"
            f'<p class="account-note">{usage} of {limit} used this month.</p>'
        )
        allowance = f'<span class="fact-unit">of {limit}</span>'

    manage = ""
    if billing_enabled and account.get("has_customer"):
        manage = """
    <form method="post" action="/api/v1/billing/portal" id="portal">
      <button class="btn btn-ghost" type="submit">Manage subscription</button>
    </form>"""

    status = (account.get("subscription_status") or "no subscription").replace("_", " ")
    status = status[:1].upper() + status[1:]
    renews = ""
    if account.get("current_period_end"):
        try:
            renews = (
                '<p class="account-note">Current period ends '
                f"{datetime.fromisoformat(account['current_period_end']):%d %B %Y}.</p>"
            )
        except ValueError:
            renews = ""

    allowance_print = "".join(
        f'<div class="smallprint-item"><h3>{esc(title)}</h3><p>{esc(text)}</p></div>'
        for title, text in _ALLOWANCE
    )

    body = f"""<main id="main"><div class="wrap">
<section class="account">
  <header class="account-head">
    <p class="kicker">Account</p>
    <h1>Your reading room.</h1>
    <p class="account-who">Signed in as <b>{esc(account['email'])}</b></p>
  </header>
  <div class="account-grid">
    <div class="account-main">
      <dl class="facts">
        <div class="fact"><dt>Plan</dt><dd>{esc(account['plan_name'])}</dd></div>
        <div class="fact"><dt>Remaining this month</dt>
          <dd>{esc(remaining)}{allowance}</dd></div>
        <div class="fact"><dt>Subscription</dt><dd>{esc(status)}</dd></div>
      </dl>
      {meter}
      {renews}
    </div>
    <aside class="account-side" aria-label="Actions">
      <h2>What now</h2>
      {manage}
      <a class="btn" href="/">Ask a question <span aria-hidden="true">→</span></a>
      <p class="account-note">The citations, conflicts and gaps are the same on
        every plan.</p>
      <p class="account-note"><a href="/pricing">Plans &amp; limits</a></p>
    </aside>
  </div>
</section>
<section class="account-foot" aria-labelledby="allowance-title">
  <h2 class="smallprint-title" id="allowance-title">About your allowance</h2>
  <div class="smallprint-grid">{allowance_print}</div>
</section>
</div></main>"""

    return shell(
        f"Account · {BRAND}",
        body,
        description="Your plan, your monthly allowance and your subscription.",
        path="/account",
        noindex=True,
        active="account",
    )


def message_page(title: str, body: str, *, form_action: str | None = None,
                 form_field: str | None = None, cta: str | None = None,
                 href: str | None = None, href_label: str = "Continue",
                 status: int = 200) -> str:
    form = ""
    if form_action and form_field:
        label = "Email address" if form_field == "email" else "Your question"
        field_type = "email" if form_field == "email" else "text"
        placeholder = "you@example.com" if form_field == "email" else "Name the work"
        form = f"""
  <form class="ask" method="post" action="{esc(form_action)}">
    <label class="sr-only" for="msg-field">{esc(label)}</label>
    <input id="msg-field" type="{field_type}" name="{esc(form_field)}"
           placeholder="{placeholder}" required maxlength="500"
           {'autocomplete="email"' if form_field == 'email' else 'autocomplete="off"'}>
    <button type="submit">{esc(cta or 'Continue')}</button>
  </form>"""

    link = (
        f'\n  <a class="btn" href="{esc(href)}">{esc(href_label)} '
        '<span aria-hidden="true">→</span></a>'
        if href else ""
    )

    page = f"""<main id="main"><div class="wrap">
<section class="message">
  <p class="kicker">Notice</p>
  <h1>{esc(title)}</h1>
  <p class="question">{esc(body)}</p>{link}
  {form}
</section>
</div></main>"""

    return shell(f"{title} · {BRAND}", page, path="/message", noindex=True)
