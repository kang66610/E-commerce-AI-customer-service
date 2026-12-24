from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .db import get_db
from .knowledge import evidence_reference, return_policy
from .models import Order, OrderItem, Product
from .orders import cancellation_message, utc_time


def return_eligibility(customer_id, order_no, sku=None, *, db=None):
    db = get_db() if db is None else db
    order = db.scalar(select(Order).options(selectinload(Order.shipment), selectinload(Order.items)).where(
        Order.customer_id == customer_id, Order.order_no == order_no.strip().upper()
    ))
    if order is None:
        return None
    if order.status == "cancelled":
        return {"decision": "ineligible", "message": cancellation_message(order.cancel_refund_status), "policy": None}
    items = [item for item in order.items if sku is None or item.sku_snapshot.upper() == sku.upper()]
    if sku and not items:
        return {"decision": "manual_review", "message": "订单内没有该商品，请核对 SKU。", "policy": None}
    categories = {item.category_snapshot for item in items} or {None}
    policies = [return_policy(order.placed_at, category) for category in categories]
    if len({policy[1].id if policy else None for policy in policies}) > 1:
        return {"decision": "manual_review", "message": "该订单商品适用的退货政策不同，请提供要查询的商品 SKU。",
                "policy": None}
    policy = policies[0]
    rule = policy[1].return_rule_json if policy else None
    reference = evidence_reference(*policy) if policy else None

    if not rule:
        return {"decision": "manual_review", "message": "暂时无法确认该订单适用的政策。", "policy": reference}
    if order.status not in rule["eligible_order_statuses"]:
        return {"decision": "ineligible", "message": "当前订单状态未进入签收后退货流程。", "policy": reference}
    delivered = order.shipment.delivered_at if order.shipment else None
    now = datetime.now(UTC)
    if delivered is None or (start := utc_time(delivered)) > now:
        return {"decision": "manual_review", "message": "暂时无法确认包裹的签收时间。", "policy": reference}
    if now > start + timedelta(hours=rule["window_hours_after_delivery"]):
        return {"decision": "ineligible", "message": "订单已超过适用政策的退货申请窗口。", "policy": reference}
    return {"decision": "eligible", "message": "订单在退货申请窗口内。", "policy": reference}


def exchange_eligibility(customer_id, order_no, sku, *, db=None, lock_stock=False):
    db = get_db() if db is None else db
    matched = db.execute(select(Order.status, OrderItem.product_id).join(OrderItem).where(
        Order.customer_id == customer_id, Order.order_no == order_no, OrderItem.sku_snapshot == sku,
    )).one_or_none()
    if matched is None:
        return {"decision": "manual_review", "message": "无法核实订单商品归属。"}
    if matched.status != "delivered":
        return {"decision": "ineligible", "message": "订单尚未记录签收。"}
    query = select(Product).where(Product.id == matched.product_id)
    product = db.scalar(query.with_for_update() if lock_stock else query)
    if product is None:
        return {"decision": "manual_review", "message": "无法核实同款商品库存。"}
    if product.status != "active" or product.stock_qty < 1:
        return {"decision": "ineligible", "message": "同款商品当前不可供应。"}
    return {"decision": "eligible", "message": "订单已签收且同款有货，可提交换货审核。"}
