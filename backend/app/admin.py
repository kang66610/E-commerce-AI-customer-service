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
from .orders import serialize_order, serialize_shipment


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


def order_json(order):
    data = serialize_order(order)
    data.update(id=str(order.id), customer_name=order.customer.display_name, shipment=serialize_shipment(order.shipment))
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
    rows, cursor = page(query, Order.order_no, descending=True)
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
                                     quantity=item.quantity, unit_price_cents=product.price_cents))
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
        order.status = status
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
    if payload.status in {"in_transit", "exception"}:
        order.status = "shipped"
    elif payload.status == "delivered":
        order.status = "delivered"
        order.shipment.eta_at = None
    get_db().commit()
    return order_json(order)
