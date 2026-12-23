"""Draft, change and decide purchase orders.

Every change writes a line to order_events in the same transaction, so the log and the order cannot disagree.

Demo visitors and real users never meet. Each side sees and decides only its own orders, and counts only those as
stock on order. The name of the requester tells which side an order belongs to.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import ColumnElement, and_, func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from app.auth.store import DEMO_PREFIX
from app.database.connection import get_session
from app.database.models import (
    OrderEvent, OrderLine, Product, PurchaseOrder, Sale, Stock, Vendor, VendorQuote,
)
from app.orders import rules

# Stock on these orders is on its way or may be. A failed order counts, because the vendor may have received it.
OPEN = ("pending", "approved", "created", "failed")
DEMAND_DAYS = 90
# Not a valid username, so no person can ever be this requester.
SCHEDULE = "system:schedule"
_DRAFTING_LOCK = 730_001


class OrderError(Exception):
    """A change that is not allowed. `status` is the HTTP status that fits."""
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Position:
    """The stock of one product in one warehouse."""
    product_id: str
    product_name: str
    warehouse: str
    on_hand: int
    on_order: int
    reorder_point: int
    max_stock: int

    @property
    def low(self) -> bool:
        return self.on_hand + self.on_order <= self.reorder_point

    @property
    def room(self) -> int:
        """How many units fit until the maximum stock is reached."""
        return self.max_stock - self.on_hand - self.on_order


def now() -> datetime:
    return datetime.now(timezone.utc)


def log(session: Session, order: PurchaseOrder, actor: str, event: str, **detail: Any) -> None:
    session.add(OrderEvent(order_id=order.id, at=now(), actor=actor, event=event, detail=detail))


def _same_side(user: str) -> ColumnElement[bool]:
    demo = PurchaseOrder.requested_by.startswith(DEMO_PREFIX)
    return demo if user.startswith(DEMO_PREFIX) else ~demo


def lock_stock(session: Session) -> None:
    """Let one transaction at a time decide what is still to be ordered."""
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _DRAFTING_LOCK})


def positions(session: Session, user: str, warehouse: str | None = None,
              without_order: int | None = None) -> list[Position]:
    """Read the stock as the side of this user sees it."""
    on_order = (
        select(OrderLine.product_id, PurchaseOrder.warehouse, func.sum(OrderLine.quantity).label("units"))
        .join(PurchaseOrder, PurchaseOrder.id == OrderLine.order_id)
        .where(PurchaseOrder.status.in_(OPEN), PurchaseOrder.id != (without_order or 0), _same_side(user))
        .group_by(OrderLine.product_id, PurchaseOrder.warehouse)
        .subquery())
    query: Any = (
        select(Stock.product_id, Product.product_name, Stock.warehouse, Stock.on_hand,
               func.coalesce(on_order.c.units, 0), Product.reorder_point, Product.max_stock)
        .join(Product, Product.product_id == Stock.product_id)
        .outerjoin(on_order, (on_order.c.product_id == Stock.product_id) & (on_order.c.warehouse == Stock.warehouse))
        .order_by(Stock.warehouse, Stock.product_id))
    if warehouse:
        query = query.where(Stock.warehouse == warehouse)
    return [Position(*row) for row in session.execute(query)]


def warehouses() -> list[str]:
    with get_session() as session:
        return list(session.scalars(select(Stock.warehouse).distinct().order_by(Stock.warehouse)))


def low_stock(user: str, warehouse: str | None = None) -> list[Position]:
    with get_session() as session:
        return [item for item in positions(session, user, warehouse) if item.low]


def _quotes(session: Session, products: set[str]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {product: [] for product in products}
    query: Any = (select(VendorQuote.product_id, VendorQuote.unit_price, Vendor.vendor_id, Vendor.vendor_name,
                    Vendor.rating, Vendor.payment_terms)
             .join(Vendor, Vendor.vendor_id == VendorQuote.vendor_id)
             .where(VendorQuote.product_id.in_(products)))
    for product, price, vendor_id, name, rating, terms in session.execute(query):
        found[product].append({
            "vendor_id": vendor_id, "vendor_name": name, "unit_price": str(price),
            "rating": None if rating is None else float(rating), "payment_terms": terms})
    return {product: rules.assess_quotes(quotes) for product, quotes in found.items()}


def _demand(session: Session, products: set[str]) -> dict[str, int]:
    """Units sold in the last 90 days, in all regions. Sales are not recorded per warehouse."""
    today = date.today()
    rows = session.execute(
        select(Sale.product_id, func.sum(Sale.quantity))
        .where(Sale.product_id.in_(products), Sale.date > today - timedelta(days=DEMAND_DAYS), Sale.date <= today)
        .group_by(Sale.product_id))
    return {product: int(units) for product, units in rows}


def _recently_refused(session: Session) -> set[tuple[str, str]]:
    week_ago = now() - timedelta(days=7)
    rows = session.execute(
        select(OrderLine.product_id, PurchaseOrder.warehouse)
        .join(PurchaseOrder, PurchaseOrder.id == OrderLine.order_id)
        .where(_same_side(SCHEDULE), or_(
            and_(PurchaseOrder.status == "rejected", PurchaseOrder.decided_at > week_ago),
            PurchaseOrder.events.any(and_(OrderEvent.event == "deleted", OrderEvent.at > week_ago)))))
    return {(product, warehouse) for product, warehouse in rows}


def draft_low_stock(requested_by: str, warehouse: str | None = None) -> dict[str, Any]:
    """Draft one order per vendor and warehouse for everything that is low. Repeating it drafts nothing twice."""
    with get_session() as session, session.begin():
        lock_stock(session)
        low = [item for item in positions(session, requested_by, warehouse) if item.low and item.room > 0]
        if requested_by == SCHEDULE:
            # A person may ask again at once. The schedule must not bring back what was just refused.
            refused = _recently_refused(session)
            low = [item for item in low if (item.product_id, item.warehouse) not in refused]
        products = {item.product_id for item in low}
        quotes, demand = _quotes(session, products), _demand(session, products)

        skipped, groups = [], dict[tuple[str, str], list[OrderLine]]()
        for item in low:
            vendor = rules.choose_vendor(quotes[item.product_id])
            if vendor is None:
                skipped.append({"product_name": item.product_name, "warehouse": item.warehouse,
                                "reason": "no vendor rated 3.5 or higher has quoted a price"})
                continue
            groups.setdefault((item.warehouse, vendor["vendor_id"]), []).append(OrderLine(
                product_id=item.product_id, quantity=item.room, unit_price=Decimal(vendor["unit_price"]),
                on_hand=item.on_hand, on_order=item.on_order, reorder_point=item.reorder_point,
                max_stock=item.max_stock, units_sold=demand.get(item.product_id, 0),
                quotes=quotes[item.product_id]))

        created = []
        for (place, vendor_id), lines in groups.items():
            order = PurchaseOrder(
                request_key=str(uuid4()), status="pending", version=1, warehouse=place, vendor_id=vendor_id,
                requested_by=requested_by, created_at=now(), attempts=0, lines=lines)
            session.add(order)
            session.flush()
            log(session, order, requested_by, "drafted", total=str(order.total),
                quantities={line.product_id: line.quantity for line in lines})
            created.append(order.id)
        session.flush()
        session.expire_all()
        return {"orders": [describe(_load(session, number, requested_by)) for number in created], "skipped": skipped}


def _load(session: Session, order_id: int, user: str, for_update: bool = False) -> PurchaseOrder:
    """Load an order. For the other side it does not exist, and a deleted one exists for nobody."""
    query = select(PurchaseOrder).where(
        PurchaseOrder.id == order_id, PurchaseOrder.status != "deleted", _same_side(user))
    if for_update:
        query = query.with_for_update()
    order = session.scalar(query)
    if order is None:
        raise OrderError(404, "Order not found")
    return order


def policy_rules(order: PurchaseOrder) -> list[dict[str, Any]]:
    return rules.check(order.total, [sum(q["eligible"] for q in line.quotes) for line in order.lines])


def describe(order: PurchaseOrder, events: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": order.id, "status": order.status, "version": order.version, "warehouse": order.warehouse,
        "vendor": {"id": order.vendor.vendor_id, "name": order.vendor.vendor_name,
                   "payment_terms": order.vendor.payment_terms},
        "total": float(order.total), "requested_by": order.requested_by, "created_at": order.created_at,
        "decided_by": order.decided_by, "decided_at": order.decided_at, "decision_reason": order.decision_reason,
        "order_number": order.order_number, "note": order.note,
        "rules": policy_rules(order),
        "lines": [{
            "product_id": line.product_id, "product_name": line.product.product_name, "quantity": line.quantity,
            "unit_price": float(line.unit_price), "cost": float(line.quantity * line.unit_price),
            "on_hand": line.on_hand, "on_order": line.on_order, "reorder_point": line.reorder_point,
            "max_stock": line.max_stock, "expected_stock": line.on_hand + line.on_order + line.quantity,
            "units_sold_90_days": line.units_sold,
            "quotes": [{**quote, "unit_price": float(quote["unit_price"])} for quote in line.quotes],
        } for line in order.lines],
    }
    if events:
        result["events"] = [{"at": e.at, "actor": e.actor, "event": e.event, "detail": e.detail}
                            for e in order.events]
    return result


def get_order(order_id: int, user: str, own_only: bool = False) -> dict[str, Any]:
    """Read one order. With `own_only`, someone else's order does not exist."""
    with get_session() as session:
        order = _load(session, order_id, user)
        if own_only and order.requested_by != user:
            raise OrderError(404, "Order not found")
        return describe(order, events=True)


def list_orders(user: str, status: str | None = None, own_only: bool = False) -> list[dict[str, Any]]:
    # shortcut: shows the newest 200 orders, add pages when there are more
    query = (select(PurchaseOrder).where(PurchaseOrder.status != "deleted", _same_side(user))
             .order_by(PurchaseOrder.id.desc()).limit(200)
             .options(selectinload(PurchaseOrder.lines).selectinload(OrderLine.product),
                      selectinload(PurchaseOrder.vendor)))
    if status == "decided":
        query = query.where(PurchaseOrder.decided_by.is_not(None)).order_by(None).order_by(
            PurchaseOrder.decided_at.desc(), PurchaseOrder.id.desc())
    elif status:
        query = query.where(PurchaseOrder.status == status)
    if own_only:
        query = query.where(PurchaseOrder.requested_by == user)
    with get_session() as session:
        return [describe(order) for order in session.scalars(query)]


def _check_open(order: PurchaseOrder, version: int) -> None:
    if order.status != "pending":
        raise OrderError(409, f"This order is already {order.status}")
    if order.version != version:
        raise OrderError(409, "This order was changed after you opened it. Load it again and check the new figures")


def edit_order(order_id: int, user: str, version: int, quantities: dict[str, int]) -> dict[str, Any]:
    """Change quantities before the decision. Zero removes a line."""
    with get_session() as session, session.begin():
        lock_stock(session)
        order = _load(session, order_id, user, for_update=True)
        if order.requested_by != user:
            raise OrderError(403, "Only the person who requested an order can change it")
        _check_open(order, version)
        lines = {line.product_id: line for line in order.lines}
        if unknown := quantities.keys() - lines.keys():
            raise OrderError(422, f"Not on this order: {', '.join(sorted(unknown))}")
        stock = {item.product_id: item for item in positions(session, user, order.warehouse, without_order=order.id)}
        changes = {}
        for product, quantity in quantities.items():
            line = lines[product]
            if quantity == line.quantity:
                continue
            if quantity > stock[product].room:
                raise OrderError(422, f"At most {max(stock[product].room, 0)} units of {line.product.product_name} "
                                      "fit below the maximum stock")
            changes[product] = [line.quantity, quantity]
            if quantity == 0:
                order.lines.remove(line)
            else:
                line.quantity = quantity
        if not order.lines:
            raise OrderError(422, "An order needs at least one line")
        if changes:
            order.version += 1
            log(session, order, user, "edited", changes=changes, total=str(order.total))
        session.flush()
        return describe(order, events=True)


def delete_order(order_id: int, user: str, version: int, own_only: bool = False) -> None:
    """Take a draft out of every list. The row and its log stay, and its stock can be ordered again."""
    with get_session() as session, session.begin():
        order = _load(session, order_id, user, for_update=True)
        if own_only and order.requested_by != user:
            raise OrderError(404, "Order not found")
        _check_open(order, version)
        order.status = "deleted"
        log(session, order, user, "deleted", version=version, total=str(order.total))


def decide_order(order_id: int, user: str, version: int, decision: str, reason: str) -> dict[str, Any]:
    """Approve or reject the exact version that the approver saw."""
    with get_session() as session, session.begin():
        order = _load(session, order_id, user, for_update=True)
        if order.requested_by == user:
            raise OrderError(403, "You cannot decide your own request")
        _check_open(order, version)
        broken = [rule["rule"] for rule in policy_rules(order) if not rule["met"]]
        if decision == "approved" and broken:
            raise OrderError(409, f"This order breaks a policy rule: {'; '.join(broken)}")
        order.status, order.decided_by, order.decided_at, order.decision_reason = decision, user, now(), reason
        if decision == "approved":
            order.next_attempt_at = now()
        log(session, order, user, decision, reason=reason, version=version, total=str(order.total))
        session.flush()
        return describe(order, events=True)


def retry_order(order_id: int, user: str) -> dict[str, Any]:
    """Send a failed order again. It keeps its key, so the vendor side still creates it only once."""
    with get_session() as session, session.begin():
        order = _load(session, order_id, user, for_update=True)
        if order.status != "failed":
            raise OrderError(409, "Only a failed order can be sent again")
        order.status, order.attempts, order.next_attempt_at, order.note = "approved", 0, now(), None
        log(session, order, user, "retried")
        session.flush()
        return describe(order, events=True)
