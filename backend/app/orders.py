from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .db import get_db
from .http import page, search_pattern
from .models import Order, Shipment


def date_json(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=value.tzinfo or UTC).isoformat()


def list_orders(customer_id: UUID):
    query = (select(Order).options(selectinload(Order.items))
             .where(Order.customer_id == customer_id, search_pattern(Order.order_no)))
    rows, cursor = page(query, Order.order_no, descending=True)
    return {"items": [serialize_order(order) for order in rows], "next_cursor": cursor}


def serialize_order(order: Order) -> dict:
    return {
        "order_no": order.order_no,
        "status": order.status,
        "placed_at": date_json(order.placed_at),
        "total_cents": order.total_cents,
        "items": [
            {"sku": item.sku_snapshot, "name": item.name_snapshot, "quantity": item.quantity,
             "unit_price_cents": item.unit_price_cents}
            for item in order.items
        ],
    }


def serialize_shipment(shipment: Shipment | None) -> dict | None:
    if shipment is None:
        return None
    return {
        "carrier": shipment.carrier,
        "tracking_no": shipment.tracking_no,
        "status": shipment.status,
        "last_location": shipment.last_location,
        "last_event_at": date_json(shipment.last_event_at),
        "eta_at": date_json(shipment.eta_at),
        "delivered_at": date_json(shipment.delivered_at),
        "source": shipment.source,
        "synced_at": date_json(shipment.synced_at),
    }


def get_tracking(customer_id: UUID, order_no: str) -> dict | None:
    order = get_db().scalar(
        select(Order).options(selectinload(Order.shipment))
        .where(Order.customer_id == customer_id, Order.order_no == order_no.strip().upper())
    )
    if order is None:
        return None
    shipment = serialize_shipment(order.shipment) if order.status != "cancelled" else None
    return {"order_no": order.order_no, "status": order.status, "shipment": shipment}


def owned_order_id(customer_id: UUID, order_no: str) -> UUID | None:
    return get_db().scalar(select(Order.id).where(
        Order.customer_id == customer_id, Order.order_no == order_no.strip().upper()))


def owned_order_number(customer_id: UUID, order_id: UUID) -> str | None:
    return get_db().scalar(select(Order.order_no).where(
        Order.customer_id == customer_id, Order.id == order_id))
