from flask import Blueprint, abort, g, request
from sqlalchemy import text

from .after_sales import return_eligibility
from .auth import require_roles
from .catalog import catalog_page
from .db import get_db
from .knowledge import visible_faq
from .orders import get_tracking, list_orders

api = Blueprint("api", __name__, url_prefix="/api/v1")


@api.get("/health")
def health():
    get_db().execute(text("SELECT 1"))
    return {"status": "ok"}


@api.get("/customer/orders")
@require_roles("customer")
def customer_orders():
    return list_orders(g.user.id)


@api.get("/customer/orders/<order_no>/tracking")
@require_roles("customer")
def tracking(order_no):
    result = get_tracking(g.user.id, order_no)
    if result is None:
        abort(404, description="未找到该订单。")
    return result


@api.get("/customer/orders/<order_no>/return-eligibility")
@require_roles("customer")
def eligibility(order_no):
    result = return_eligibility(g.user.id, order_no, request.args.get("sku", "")[:40] or None)
    if result is None:
        abort(404, description="未找到该订单。")
    return result


@api.get("/staff/workspace")
@require_roles("staff", "admin")
def staff_workspace():
    return {"display_name": g.user.display_name, "capabilities": ["ticket_workspace"]}


@api.get("/customer/products")
@require_roles("customer")
def products():
    return catalog_page()


@api.get("/customer/faq")
@require_roles("customer")
def faq():
    return visible_faq()
