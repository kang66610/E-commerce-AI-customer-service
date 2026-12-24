from datetime import UTC, datetime
import secrets
from typing import Annotated, Literal
from uuid import UUID

from flask import Blueprint, abort
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .auth import require_roles
from .catalog import ProductCreate, ProductPatch, catalog_page, product_json
from .db import get_db
from .http import Input, filter_value, page, read_input, search_pattern
from .models import Order, OrderItem, Product, Shipment, User
from .orders import order_page, record_cancellation, serialize_order, serialize_shipment, utc_time
from .providers import stripe_refund, stripe_payment, tracker_snapshot


admin = Blueprint("admin", __name__, url_prefix="/api/v1/admin")
ORDER_STATUSES = {"processing", "shipped", "delivered", "cancelled"}


@admin.before_request
@require_roles("admin")
def check_admin():
    pass


@admin.get("/products")
def products():
    return catalog_page(admin=True)


@admin.post("/products")
def create_product():
    payload = read_input(ProductCreate)
    values = payload.model_dump(exclude={"attributes"})
    values["sku"] = values["sku"].upper()
    product = Product(**values, attributes_json=payload.attributes)
    db = get_db()
    db.add(product)
    db.commit()
    return product_json(product, admin=True), 201


@admin.patch("/products/<uuid:product_id>")
def update_product(product_id):
    payload = read_input(ProductPatch)
    values = payload.model_dump(exclude_unset=True, exclude={"attributes"})
    db = get_db()
    product = db.get(Product, product_id)
    if product is None:
        abort(404, description="未找到该商品。")
    for key, value in values.items():
        setattr(product, key, value)
    if payload.attributes is not None:
        product.attributes_json = payload.attributes
    db.commit()
    return product_json(product, admin=True)


class ItemInput(Input):
    product_id: UUID
    quantity: Annotated[int, Field(ge=1, le=99, strict=True)]


class OrderCreate(Input):
    customer_id: UUID
    items: Annotated[list[ItemInput], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def unique_items(self):
        if len({item.product_id for item in self.items}) != len(self.items):
            raise ValueError("Duplicate product")
        return self


class OrderPatch(Input):
    status: Literal["processing", "shipped", "delivered", "cancelled"]


class ShipmentInput(Input):
    carrier: Annotated[str, Field(min_length=1, max_length=100)]
    tracking_no: Annotated[str, Field(min_length=1, max_length=60)]
    status: Literal["pending", "in_transit", "delivered", "exception"]
    last_location: Annotated[str, Field(min_length=1, max_length=150)] | None = None
    last_event_at: AwareDatetime | None = None
    eta_at: AwareDatetime | None = None
    delivered_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_times(self):
        if (self.status == "delivered") != (self.delivered_at is not None):
            raise ValueError("Delivered time must match status")
        if self.delivered_at and self.delivered_at > datetime.now(UTC):
            raise ValueError("Delivered time must have occurred")
        if self.status != "delivered" and self.last_event_at and self.eta_at and self.eta_at < self.last_event_at:
            raise ValueError("ETA precedes last event")
        return self


class TrackerInput(Input):
    tracker_id: str | None = Field(default=None, max_length=100, pattern=r"^trk_[A-Za-z0-9]+$")


class PaymentInput(Input):
    payment_reference: str = Field(max_length=100, pattern=r"^pi_[A-Za-z0-9]+$")


def order_json(order):
    data = serialize_order(order)
    data.update(id=str(order.id), customer_name=order.customer.display_name, shipment=serialize_shipment(order.shipment))
    data["cancel_refund_reference"] = order.cancel_refund_reference
    data["stripe_payment_id"] = order.stripe_payment_id
    if order.shipment:
        data["shipment"]["tracker_id"] = order.shipment.tracker_id
    return data


def find_order(order_id, lock=False):
    query = select(Order).where(Order.id == order_id).options(
        selectinload(Order.items), selectinload(Order.shipment), selectinload(Order.customer)
    )
    if lock:
        query = query.with_for_update()
    order = get_db().scalar(query)
    if order is None:
        abort(404, description="未找到该订单。")
    return order


@admin.get("/customers")
def customers():
    rows, cursor = page(select(User).where(User.role == "customer", User.is_active,
                                          search_pattern(User.login_name, User.display_name)), User.login_name)
    return {"items": [{"id": str(row.id), "login_name": row.login_name, "display_name": row.display_name}
                      for row in rows], "next_cursor": cursor}


@admin.get("/orders")
def orders():
    query = (select(Order).join(Order.customer)
             .where(search_pattern(Order.order_no, User.display_name, User.login_name))
             .options(selectinload(Order.items), selectinload(Order.shipment), selectinload(Order.customer)))
    status = filter_value("status", ORDER_STATUSES)
    if status:
        query = query.where(Order.status == status)
    rows, cursor = order_page(query)
    return {"items": [order_json(order) for order in rows], "next_cursor": cursor}


@admin.post("/orders")
def create_order():
    payload = read_input(OrderCreate)
    db = get_db()
    customer = db.get(User, payload.customer_id)
    if customer is None or customer.role != "customer" or not customer.is_active:
        abort(400, description="请选择可用顾客账号。")
    products = {row.id: row for row in db.scalars(select(Product).where(
        Product.id.in_([item.product_id for item in payload.items]), Product.status == "active"
    ))}
    if len(products) != len(payload.items):
        abort(409, description="订单包含已下架或不存在的商品。")
    now = datetime.now(UTC)
    order = Order(order_no=f"ORD{now:%y%m%d%H%M%S}{secrets.token_hex(3).upper()}", customer=customer,
                  status="processing", placed_at=now, total_cents=0)
    for item in payload.items:
        product = products[item.product_id]
        order.items.append(OrderItem(product_id=product.id, sku_snapshot=product.sku, name_snapshot=product.name,
                                     category_snapshot=product.category, quantity=item.quantity, unit_price_cents=product.price_cents))
        order.total_cents += item.quantity * product.price_cents
    if order.total_cents > 2_000_000_000:
        abort(400, description="订单总额超过允许范围。")
    db.add(order)
    db.commit()
    return order_json(order), 201


@admin.get("/orders/<uuid:order_id>")
def order_detail(order_id):
    return order_json(find_order(order_id))


@admin.patch("/orders/<uuid:order_id>")
def update_order(order_id):
    status = read_input(OrderPatch).status
    order = find_order(order_id, lock=True)
    if status != order.status:
        if order.status != "processing" or status != "cancelled":
            abort(409, description="仅待发货订单可以取消。发货和送达状态由物流更新。")
        record_cancellation(order)
        get_db().commit()
    return order_json(order)


@admin.put("/orders/<uuid:order_id>/shipment")
def update_shipment(order_id):
    payload = read_input(ShipmentInput)
    order = find_order(order_id, lock=True)
    if (order.status == "cancelled" or (order.status == "delivered" and payload.status != "delivered")
            or (order.status == "shipped" and payload.status == "pending")):
        abort(409, description="该物流状态与当前订单状态不一致。")
    if order.shipment is None:
        order.shipment = Shipment(source="manual")
    for key, value in payload.model_dump().items():
        setattr(order.shipment, key, value)
    order.shipment.synced_at = datetime.now(UTC)
    order.shipment.source = "manual"
    order.shipment.tracker_id = order.shipment.provider_mode = order.shipment.provider_updated_at = None
    order.shipment.timeline_json = []
    if payload.status in {"in_transit", "exception"}:
        order.status = "shipped"
    elif payload.status == "delivered":
        order.status = "delivered"
        order.shipment.eta_at = None
    get_db().commit()
    return order_json(order)


@admin.post("/orders/<uuid:order_id>/shipment/sync")
def sync_shipment(order_id):
    payload = read_input(TrackerInput)
    db = get_db()
    order = find_order(order_id)
    if order.shipment is None or order.status == "cancelled":
        abort(409, description="请先保存该订单的运单号。")
    tracker_id = payload.tracker_id or order.shipment.tracker_id
    if tracker_id is None:
        abort(400, description="请输入 EasyPost Tracker ID。")
    if order.shipment.tracker_id not in (None, tracker_id):
        abort(409, description="此运单已绑定另一个 Tracker。")
    tracking_no = order.shipment.tracking_no
    previous_sync = order.shipment.synced_at
    db.rollback()
    snapshot = tracker_snapshot(tracker_id, tracking_no)
    order = find_order(order_id, lock=True)
    shipment = order.shipment
    if (not shipment or shipment.tracking_no != tracking_no or shipment.tracker_id not in (None, tracker_id)
            or (shipment.tracker_id is None and shipment.synced_at != previous_sync)
            or order.status == "cancelled"):
        abort(409, description="同步期间订单运单已变更，请刷新后重试。")
    if shipment.provider_mode and shipment.provider_mode != snapshot["provider_mode"]:
        abort(409, description="运单的物流环境与已绑定记录不一致。")
    if shipment.provider_updated_at and utc_time(shipment.provider_updated_at) > snapshot["provider_updated_at"]:
        return order_json(order)
    if shipment.provider_updated_at and utc_time(shipment.provider_updated_at) == snapshot["provider_updated_at"]:
        shipment.synced_at = datetime.now(UTC)
        db.commit()
        return order_json(order)
    status = snapshot["status"]
    if (status != "delivered" and order.status == "delivered") or (status == "pending" and order.status == "shipped"):
        abort(409, description="此轨迹会使已核实的订单状态倒退，请核对运单。")
    if snapshot["delivered_at"] and snapshot["delivered_at"] > datetime.now(UTC):
        abort(502, description="物流平台返回了未来的签收时间。")
    for key, value in snapshot.items():
        setattr(shipment, key, value)
    shipment.source, shipment.tracker_id, shipment.synced_at = "easypost", tracker_id, datetime.now(UTC)
    if status == "delivered":
        order.status = "delivered"
    elif status in ("in_transit", "exception"):
        order.status = "shipped"
    db.commit()
    return order_json(order)


@admin.post("/orders/<uuid:order_id>/payment")
def verify_order_payment(order_id):
    reference = read_input(PaymentInput).payment_reference
    db = get_db()
    find_order(order_id)
    db.rollback()
    payment = stripe_payment(reference)
    order = find_order(order_id, lock=True)
    metadata = payment.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    paid = payment.get("amount_received")
    discount = metadata.get("discount_cents", "0")
    if (payment.get("id") != reference or payment.get("object") != "payment_intent"
            or payment.get("status") != "succeeded" or payment.get("currency") != "cny"
            or type(payment.get("livemode")) is not bool or metadata.get("order_no") != order.order_no
            or type(paid) is not int or paid <= 0 or not isinstance(discount, str)
            or not discount.isascii() or not discount.isdigit() or len(discount) > 10
            or paid + int(discount) != order.total_cents):
        abort(409, description="支付记录的订单、金额或币种与订单不一致。")
    if order.stripe_payment_id and (order.stripe_payment_id != reference or order.paid_cents != paid
                                    or order.discount_cents != int(discount) or order.payment_live != payment["livemode"]):
        abort(409, description="订单已绑定不同的支付凭证。")
    order.stripe_payment_id, order.paid_cents, order.discount_cents = reference, paid, int(discount)
    if order.status == "cancelled":
        record_cancellation(order)
    order.payment_live, order.payment_verified_at = payment["livemode"], datetime.now(UTC)
    db.commit()
    return order_json(order)


class CancelRefundInput(Input):
    refund_reference: str = Field(max_length=100, pattern=r"^re_[A-Za-z0-9]+$")


@admin.post("/orders/<uuid:order_id>/cancel-refund")
def sync_cancel_refund(order_id):
    reference = read_input(CancelRefundInput).refund_reference
    db = get_db()
    order = find_order(order_id)
    if not order.cancel_refund_status:
        abort(409, description="该订单没有取消退款记录。")
    db.rollback()
    receipt = stripe_refund(reference)
    order = find_order(order_id, lock=True)
    states = {"pending": "processing", "requires_action": "processing", "failed": "failed",
              "canceled": "failed", "succeeded": "refunded"}
    status = states.get(str(receipt.get("status")))
    if (order.status != "cancelled" or not order.cancel_refund_status or not status
            or not order.stripe_payment_id or order.payment_live is None
            or receipt.get("id") != reference or receipt.get("object") != "refund"
            or receipt.get("payment_intent") != order.stripe_payment_id
            or receipt.get("currency") != "cny" or receipt.get("livemode") is not order.payment_live
            or type(receipt.get("amount")) is not int or receipt["amount"] != order.paid_cents):
        abort(409, description="退款凭证与原支付记录、环境或实付金额不一致。")
    if order.cancel_refund_reference not in (None, reference) and order.cancel_refund_status != "failed":
        abort(409, description="已有其他退款凭证，不能覆盖。")
    if order.cancel_refund_status == "refunded" and status != "refunded":
        abort(409, description="退款已完成，不能回退。")
    if order.cancel_refund_status == "failed" and order.cancel_refund_reference == reference and status == "processing":
        abort(409, description="退款已失败，请核实最新凭证。")
    order.cancel_refund_status = status
    order.cancel_refund_reference = reference
    if status == "refunded" and not order.cancel_refunded_at:
        order.cancel_refunded_at = datetime.now(UTC)
    db.commit()
    return order_json(order)
