from flask import Blueprint, abort, g, request
from datetime import UTC, datetime, timedelta
from sqlalchemy import text, func, select
from .models import ChatTurn, WorkerHeartbeat
from .orders import utc_time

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


@api.get("/health/workers")
def workers():
    now = datetime.now(UTC)
    db = get_db()
    online = db.scalar(select(func.count()).select_from(WorkerHeartbeat).where(
        WorkerHeartbeat.last_seen >= now - timedelta(seconds=70)))
    count, oldest = db.execute(select(func.count(), func.min(ChatTurn.created_at)).where(
        ChatTurn.status == "queued")).one()
    expired = db.scalar(select(func.count()).select_from(ChatTurn).where(
        ChatTurn.status == "running", ChatTurn.lease_until <= now))
    wait = max(0, int((now - utc_time(oldest)).total_seconds())) if oldest else 0
    alerts = []
    if not online:
        alerts.append("NO_WORKERS")
    if wait >= 60:
        alerts.append("QUEUE_STALLED")
    if expired:
        alerts.append("EXPIRED_LEASES")
    return {"status": "degraded" if alerts else "ok", "online": online, "queued": count,
            "oldest_wait_seconds": wait, "expired_leases": expired, "alerts": alerts}, 503 if alerts else 200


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
