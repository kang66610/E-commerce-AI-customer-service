from datetime import UTC, datetime, timedelta
from uuid import UUID

from flask import abort, request
from sqlalchemy import select, tuple_
from sqlalchemy.orm import selectinload

from .db import get_db
from .http import search_pattern
from .models import Order, OrderItem, Shipment


def date_json(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=value.tzinfo or UTC).isoformat()


def utc_time(value: datetime) -> datetime:
    return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC)


def order_page(query):
    # Keep the public cursor as an order number, including for legacy records.
    limit = request.args.get("limit", 20, type=int)
    cursor = request.args.get("cursor", "")
    if not 1 <= limit <= 100 or len(cursor) > 40:
        abort(400, description="无效的订单分页参数。")
    if cursor:
        placed = get_db().scalar(query.with_only_columns(Order.placed_at).where(Order.order_no == cursor))
        if placed is None:
            abort(400, description="请刷新订单列表。")
        query = query.where(tuple_(Order.placed_at, Order.order_no) < (placed, cursor))
    rows = list(get_db().scalars(query.order_by(Order.placed_at.desc(), Order.order_no.desc()).limit(limit + 1)))
    return rows[:limit], rows[limit - 1].order_no if len(rows) > limit else None


def list_orders(customer_id: UUID):
    query = (select(Order).options(selectinload(Order.items))
             .where(Order.customer_id == customer_id, search_pattern(Order.order_no)))
    rows, cursor = order_page(query)
    return {"items": [serialize_order(order) for order in rows], "next_cursor": cursor}


def cancellation_message(status):
    return "订单已取消。" + {"pending": "已登记待退款，请在我的订单查看进度。",
                         "processing": "原支付渠道退款处理中。", "refunded": "已核验全额退款成功。",
                         "failed": "退款失败，请联系人工客服复核。"}.get(status, "如已付款，请联系人工核验。")


def record_cancellation(order):
    order.status = "cancelled"
    if (order.paid_cents or 0) > 0 and not order.cancel_refund_status:
        order.cancel_refund_status = "pending"


def serialize_order(order: Order) -> dict:
    return {
        "order_no": order.order_no,
        "status": order.status,
        "cancel_refund_status": order.cancel_refund_status,
        "cancel_refunded_at": date_json(order.cancel_refunded_at),
        "placed_at": date_json(order.placed_at),
        "total_cents": order.total_cents,
        "paid_cents": order.paid_cents,
        "discount_cents": order.discount_cents,
        "payment_verified_at": date_json(order.payment_verified_at),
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
        "provider_updated_at": date_json(shipment.provider_updated_at),
        "provider_mode": shipment.provider_mode,
        "stale": shipment.source == "easypost" and shipment.status != "delivered"
        and datetime.now(UTC) - utc_time(shipment.synced_at) >= timedelta(hours=24),
        "timeline": shipment.timeline_json,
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


def order_payment_evidence(customer_id: UUID, order_no: str):
    order = get_db().scalar(select(Order).where(Order.customer_id == customer_id, Order.order_no == order_no))
    if order is None:
        return None
    return {"order_no": order.order_no, "paid_cents": order.paid_cents, "discount_cents": order.discount_cents,
            "verified_at": date_json(order.payment_verified_at)}


def owned_order_id(customer_id: UUID, order_no: str) -> UUID | None:
    return get_db().scalar(select(Order.id).where(
        Order.customer_id == customer_id, Order.order_no == order_no.strip().upper()))


def owned_order_number(customer_id: UUID, order_id: UUID) -> str | None:
    return get_db().scalar(select(Order.order_no).where(
        Order.customer_id == customer_id, Order.id == order_id))


def owned_order_items(customer_id: UUID, order_id: UUID):
    return list(get_db().scalars(select(OrderItem).join(Order).where(
        Order.customer_id == customer_id, Order.id == order_id
    ).order_by(OrderItem.sku_snapshot, OrderItem.id)))
