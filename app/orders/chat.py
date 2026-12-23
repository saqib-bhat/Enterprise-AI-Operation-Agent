"""Answer chat messages about low stock, such as "Reorder anything low in WH-B".

This happens outside the agent graph. The graph can only read, and its tools may be cut off by a timeout, so a
step that writes does not belong there. A message must match completely: one word too many, such as "except",
and it is treated as a normal question instead.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.auth.store import CurrentUser
from app.orders import store

REQUESTERS = ("requester", "admin")

_PLACE = r"(?: (?:in|at|for)(?: the)? (?P<place>wh[- ]?\w+|warehouse \w+|(?:all|every|any|our) warehouses?))?"
_THINGS = r"(?:anything|everything|whatever|all|any|the|all the|our)?(?: ?(?:products?|items?|goods|stock))?"
_LOW = r"(?:running |getting )?low(?: (?:on|in) stock)?"
_POLITE = r"(?:please |can you |could you |can you please |could you please )?"
_REORDER = re.compile(
    rf"{_POLITE}(?:re-?order|re-?stock|replenish|order|draft (?:an? |the )?(?:purchase )?orders? for|"
    rf"create (?:an? |the )?(?:purchase )?orders? for)"
    rf" (?:{_THINGS}(?: ?(?:that|which))?(?: ?(?:is|are|'s))? ?{_LOW}|(?:the |all |all the )?low(?: |-)stock(?: items| products)?)"
    rf"{_PLACE}(?: please)?")
_ASK = re.compile(
    rf"{_POLITE}(?:(?:what|which)(?: (?:products?|items?|stock|goods))? (?:is|are) {_LOW}|what's {_LOW}|"
    rf"(?:show|list)(?: me)? (?:the |all |all the )?low(?: |-)stock(?: items| products)?|"
    rf"(?:what|which)(?: (?:products?|items?))? (?:is|are) (?:at or )?below (?:the|their|its) reorder (?:point|threshold|level)s?)"
    rf"{_PLACE}(?: please)?")


@dataclass(frozen=True)
class StockRequest:
    reorder: bool
    # None means every warehouse.
    place: str | None


def read(message: str) -> StockRequest | None:
    text = re.sub(r"\s+", " ", message.lower().replace("’", "'")).strip(" .!?")
    for pattern, reorder in ((_REORDER, True), (_ASK, False)):
        if match := pattern.fullmatch(text):
            place = match["place"]
            if place and re.search(r"warehouses?$", place):
                place = None
            return StockRequest(reorder, "WH-" + re.sub(r"^(?:wh[- ]?|warehouse )", "", place).upper() if place else None)
    return None


def _table(items: list[store.Position]) -> dict[str, Any]:
    columns = ["product", "warehouse", "on_hand", "on_order", "reorder_point", "max_stock"]
    return {
        "source": "stock", "summary": "Stock at or below the reorder point", "view": "table", "columns": columns,
        "rows": [[i.product_name, i.warehouse, i.on_hand, i.on_order, i.reorder_point, i.max_stock] for i in items]}


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _draft_answer(result: dict[str, Any], where: str) -> tuple[str, list[dict[str, Any]]]:
    orders = result["orders"]
    parts = []
    if orders:
        parts.append(f"I drafted {_count(len(orders), 'purchase order')} for {where}. "
                     "Nothing is ordered until someone else approves it.")
        parts.append("\n".join(
            f"- **Order {o['id']}** for {o['warehouse']} from {o['vendor']['name']}, ${o['total']:,.2f}: "
            + ", ".join(f"{line['quantity']} {line['product_name']}" for line in o["lines"])
            + "".join(f". Cannot be approved yet: {rule['rule'].lower()}" for rule in o["rules"] if not rule["met"])
            for o in orders))
    if result["skipped"]:
        parts.append("Not drafted:\n\n" + "\n".join(
            f"- {item['product_name']} in {item['warehouse']}: {item['reason']}" for item in result["skipped"]))
    quoted = {rule["quote"]: rule for order in orders for rule in order["rules"] if rule["applies"] and rule["quote"]}
    sources = [{"source": "rag", "document": rule["document"], "section": rule["section"], "page": rule["page"],
                "excerpt": quote} for quote, rule in quoted.items()]
    return "\n\n".join(parts), sources


def answer(request: StockRequest, user: CurrentUser) -> dict[str, Any]:
    """Carry out the request and describe it in the form of a chat reply."""
    known = store.warehouses()
    orders: list[int] = []
    evidence: list[dict[str, Any]] = []
    ok = True
    where = request.place or "all warehouses"
    if request.place and request.place not in known:
        text, ok = f"There is no warehouse {request.place}. The warehouses are {', '.join(known)}.", False
    else:
        low = store.low_stock(user.username, request.place)
        evidence = [_table(low)] if low else []
        if request.reorder and user.role in REQUESTERS:
            result = store.draft_low_stock(user.username, request.place)
            orders = [order["id"] for order in result["orders"]]
            text, sources = _draft_answer(result, where)
            text = text or f"Nothing needs an order in {where}. Low stock is already covered by open orders."
            evidence += sources
        elif not low:
            text = f"Nothing is low in {where}, counting stock that is already on order."
        else:
            text = f"{_count(len(low), 'product')} at or below the reorder point in {where}, " \
                   "counting stock that is already on order."
            if request.reorder:
                text += " Your role cannot request orders, so I did not draft any."
    return {"answer": text, "tools_used": ["purchase_orders"] if orders else ["stock"], "evidence": evidence,
            "verification": {"ok": ok, "reasons": [], "attempts": 1}, "errors": [], "latency": {}, "order_ids": orders}
