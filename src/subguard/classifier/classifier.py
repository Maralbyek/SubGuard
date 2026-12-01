"""Rule-based first-pass classification for Malaysian subscription services."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from playwright.sync_api import sync_playwright

from subguard.flow_capture.capturer import validate_public_url

_PRESCRIBED_TERMS = {
    "fitness_health": ("fitness", "gym", "personal trainer", "health club"),
    "body_treatment_beauty": ("beauty salon", "beauty treatment", "spa", "body treatment"),
    "education_tuition": ("tuition", "tuition centre", "school", "education provider"),
    "personal_skill_development": (
        "skill development",
        "skills training",
        "vocational training",
        "personal development course",
    ),
    "recreation_lodging": ("hotel", "lodging", "accommodation", "holiday resort"),
    "maintenance": ("maintenance service", "repair service", "water filter maintenance"),
    "matchmaking": ("matchmaking", "dating agency"),
    "memorial_management": ("memorial management", "memorial service"),
    "water_filtration": (
        "water filtration",
        "water purification",
        "water purifier",
        "water filter",
    ),
}
_NON_PRESCRIBED_TERMS = {
    "digital_entertainment": (
        "streaming",
        "tv shows",
        "video on demand",
        "movies",
        "live sports",
        "music streaming",
    ),
    "telecommunications": (
        "telecommunications",
        "mobile plan",
        "broadband",
        "fibre internet",
        "fiber internet",
    ),
}


@dataclass(frozen=True)
class ServiceClassification:
    """Category and tier decision, with uncertainty surfaced for human review."""

    categories: tuple[str, ...]
    tier1_applicable: bool | None
    applicable_tiers: tuple[str, ...]
    confidence: float
    needs_manual_review: bool
    matched_terms: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _find_terms(text: str, terms: tuple[str, ...]) -> tuple[str, ...]:
    matches = []
    for term in terms:
        pattern = r"(?<!\w)" + re.escape(term).replace(r"\ ", r"\s+") + r"(?!\w)"
        if re.search(pattern, text, flags=re.IGNORECASE):
            matches.append(term)
    return tuple(matches)


def classify_service(
    *,
    page_text: str,
    title: str = "",
    description: str = "",
) -> ServiceClassification:
    """Classify provided landing-page text without browsing or an external model.

    This conservative keyword baseline only decides Tier 1 when the captured
    metadata clearly matches the draft's prescribed-category list. Unknown or
    conflicting matches require human review rather than silently dropping Tier 1.
    """
    text = " ".join((title, description, page_text)).casefold()
    prescribed = {
        category: _find_terms(text, terms)
        for category, terms in _PRESCRIBED_TERMS.items()
    }
    ordinary = {
        category: _find_terms(text, terms)
        for category, terms in _NON_PRESCRIBED_TERMS.items()
    }
    matches = {
        **{category: terms for category, terms in prescribed.items() if terms},
        **{category: terms for category, terms in ordinary.items() if terms},
    }

    categories = tuple(sorted(matches))
    matched_terms = tuple(sorted({term for terms in matches.values() for term in terms}))
    tier1_categories = set(matches).intersection(_PRESCRIBED_TERMS)
    ordinary_categories = set(matches).intersection(_NON_PRESCRIBED_TERMS)

    if tier1_categories and ordinary_categories:
        tier1_applicable = None
        needs_manual_review = True
        confidence = 0.4
    elif tier1_categories:
        tier1_applicable = True
        needs_manual_review = len(tier1_categories) > 1
        confidence = min(0.9, 0.65 + 0.1 * len(matched_terms))
    elif ordinary_categories:
        tier1_applicable = False
        needs_manual_review = len(ordinary_categories) > 1
        confidence = min(0.85, 0.55 + 0.1 * len(matched_terms))
    else:
        tier1_applicable = None
        needs_manual_review = True
        confidence = 0.0

    applicable_tiers = ("tier-1", "tier-2") if tier1_applicable else ("tier-2",)
    return ServiceClassification(
        categories=categories or ("unclassified",),
        tier1_applicable=tier1_applicable,
        applicable_tiers=applicable_tiers,
        confidence=confidence,
        needs_manual_review=needs_manual_review,
        matched_terms=matched_terms,
    )


def classify_public_page(
    url: str, *, timeout_ms: int = 20_000
) -> ServiceClassification:
    """Read public landing-page metadata and text, then apply the local classifier."""
    public_url = validate_public_url(url)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_default_timeout(timeout_ms)
            response = page.goto(public_url, wait_until="domcontentloaded")
            if response is None:
                raise RuntimeError("The landing page did not return a navigation response.")
            if response.status >= 400:
                raise RuntimeError(
                    f"The landing page returned HTTP {response.status}: {public_url}"
                )
            title = page.title()
            description_locator = page.locator('meta[name="description"]')
            description = (
                description_locator.get_attribute("content")
                if description_locator.count()
                else ""
            )
            page_text = page.locator("body").inner_text()
        finally:
            browser.close()

    return classify_service(
        title=title,
        description=description,
        page_text=page_text,
    )
