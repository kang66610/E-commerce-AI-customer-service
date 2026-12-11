from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .db import get_db
from .knowledge import get_policy
from .models import Order
from .orders import date_json


def return_eligibility(customer_id, order_no):
    order = get_db().scalar(select(Order).options(selectinload(Order.shipment)).where(
        Order.customer_id == customer_id, Order.order_no == order_no.strip().upper()
    ))
    if order is None:
        return None
    policy = get_policy("return-policy", order.placed_at)
    rule = policy.return_rule_json if policy else None
    reference = {"article_key": "return-policy", "title": policy.title, "version_no": policy.version_no,
                 "effective_from": date_json(policy.effective_from)} if policy else None

    if not rule:
        return {"decision": "manual_review", "message": "暂时无法确认该订单适用的政策。", "policy": reference}
    if order.status not in rule["eligible_order_statuses"]:
        return {"decision": "ineligible", "message": "当前订单状态未进入签收后退货流程。", "policy": reference}
    delivered = order.shipment.delivered_at if order.shipment else None
    now = datetime.now(UTC)
    if delivered is None or (start := delivered.replace(tzinfo=delivered.tzinfo or UTC)) > now:
        return {"decision": "manual_review", "message": "暂时无法确认包裹的签收时间。", "policy": reference}
    if now > start + timedelta(hours=rule["window_hours_after_delivery"]):
        return {"decision": "ineligible", "message": "订单已超过适用政策的退货申请窗口。", "policy": reference}
    return {"decision": "eligible", "message": "订单在退货申请窗口内。", "policy": reference}
