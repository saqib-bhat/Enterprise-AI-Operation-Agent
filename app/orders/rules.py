"""The written purchasing policies, as code. Every number on an order comes from here or from the database."""
from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import settings
from app.rag.passages import split_sentences

QUOTES_ABOVE = Decimal(5000)
QUOTES_NEEDED = 3
RECORD_ABOVE = Decimal(10000)
LOWEST_RATING = Decimal("3.5")
# Vendors this close to the lowest price compete on rating, because the policy forbids choosing on price alone.
PRICE_BAND = Decimal("1.05")


@lru_cache
def _policy(document: str, section: str, start: str) -> dict[str, Any]:
    """Find the policy sentence that starts with these words, with its page."""
    sections = json.loads((Path(settings.vector_store_path) / "metadata.json").read_text(encoding="utf-8"))
    for item in sections:
        if item["source"] == document and item["section"] == section:
            for sentence in split_sentences(item["text"]):
                if sentence.startswith(start):
                    return {"document": document, "section": section, "page": item["page"], "quote": sentence}
    # The documents were changed. The rule still holds, but there is no sentence to show for it.
    return {"document": document, "section": section, "page": None, "quote": None}


def assess_quotes(quotes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mark which vendors may receive an order, cheapest first."""
    return [{**quote, "eligible": quote["rating"] is not None and Decimal(str(quote["rating"])) >= LOWEST_RATING}
            for quote in sorted(quotes, key=lambda quote: (Decimal(quote["unit_price"]), quote["vendor_id"]))]


def choose_vendor(quotes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Of the eligible vendors within 5% of the lowest price, take the one with the best rating."""
    eligible = [quote for quote in quotes if quote["eligible"]]
    if not eligible:
        return None
    limit = min(Decimal(quote["unit_price"]) for quote in eligible) * PRICE_BAND
    close = [quote for quote in eligible if Decimal(quote["unit_price"]) <= limit]
    return min(close, key=lambda q: (-Decimal(str(q["rating"])), Decimal(q["unit_price"]), q["vendor_id"]))


def check(total: Decimal, quote_counts: list[int]) -> list[dict[str, Any]]:
    """List the policy rules for an order. An order that breaks one cannot be approved."""
    needs_quotes = total > QUOTES_ABOVE
    return [
        {"rule": "Reorder at or below the approved threshold", "applies": True, "met": True,
         **_policy("inventory_policy.pdf", "Reorder Thresholds", "When available stock")},
        {"rule": "Stay within maximum stock", "applies": True, "met": True,
         **_policy("inventory_policy.pdf", "Maximum Stock Control", "Do not exceed")},
        {"rule": "No orders to vendors rated below 3.5", "applies": True, "met": True,
         **_policy("vendor_onboarding.pdf", "Suspension and Removal", "Suspend a vendor")},
        {"rule": "Three vendor quotes above $5,000", "applies": needs_quotes,
         "met": not needs_quotes or min(quote_counts) >= QUOTES_NEEDED,
         **_policy("vendor_policy.pdf", "Quotation Rule", "For purchases over")},
        {"rule": "Approval record above $10,000", "applies": total > RECORD_ABOVE, "met": True,
         **_policy("inventory_policy.pdf", "Purchase Approval", "The approval record")},
    ]
