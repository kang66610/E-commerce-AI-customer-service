import base64
from datetime import UTC
import json
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import abort, current_app
from pydantic import AwareDatetime, BaseModel, ValidationError


TRACKER_URL = "https://api.easypost.com/v2/trackers/"
STRIPE_URL = "https://api.stripe.com/v1/"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TRACKER_STATES = {
    "unknown": "pending", "pre_transit": "pending", "in_transit": "in_transit",
    "out_for_delivery": "in_transit", "available_for_pickup": "in_transit",
    "delivered": "delivered", "return_to_sender": "exception", "failure": "exception",
    "cancelled": "exception", "error": "exception",
}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(url, key):
    token = base64.b64encode(f"{key}:".encode()).decode("ascii")
    request = Request(url, headers={"Authorization": f"Basic {token}", "Accept": "application/json"})
    with build_opener(NoRedirects()).open(request, timeout=5) as response:
        data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("Provider response too large")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Invalid provider response")
    return value


def provider_get(url, setting, name):
    key = current_app.config.get(setting)
    if not key:
        abort(503, description=f"{name}尚未配置。")
    try:
        return get_json(url, key)
    except (OSError, ValueError) as error:
        current_app.logger.warning("%s lookup failed (%s)", name, type(error).__name__)
        abort(502, description=f"{name}暂时无法读取，请稍后重试。")


class TrackingDetail(BaseModel):
    status: str
    datetime: AwareDatetime
    tracking_location: dict | None = None


class Tracker(BaseModel):
    id: str
    mode: str
    tracking_code: str
    carrier: str
    status: str
    updated_at: AwareDatetime
    est_delivery_date: AwareDatetime | None = None
    tracking_details: list[TrackingDetail] | None = None


def tracker_snapshot(tracker_id, tracking_no):
    payload = provider_get(TRACKER_URL + tracker_id, "EASYPOST_API_KEY", "EasyPost")
    try:
        tracker = Tracker.model_validate(payload)
    except ValidationError:
        abort(502, description="物流平台返回了无法读取的数据。")
    if tracker.id != tracker_id or tracker.tracking_code.casefold() != tracking_no.casefold():
        abort(409, description="物流平台的运单号与订单记录不一致。")
    if tracker.mode not in ("production", "test") or not tracker.carrier or len(tracker.carrier) > 100:
        abort(502, description="物流平台返回了无效的轨迹来源。")
    status = TRACKER_STATES.get(tracker.status)
    if status is None:
        abort(502, description="物流平台返回了暂不支持的运输状态。")
    scans = sorted(tracker.tracking_details or [], key=lambda row: row.datetime, reverse=True)
    timeline = []
    for scan in scans[:30]:
        location = scan.tracking_location or {}
        city = "、".join(dict.fromkeys(location[key] for key in ("city", "state", "country")
                                      if isinstance(location.get(key), str) and location[key]))[:150]
        timeline.append({"at": scan.datetime.astimezone(UTC).isoformat(), "location": city or None,
                         "status": TRACKER_STATES.get(scan.status)})
    delivered = next((row.datetime for row in scans if row.status == "delivered"), None)
    if status == "delivered" and delivered is None:
        abort(502, description="物流平台尚未提供可核实的签收时间。")
    return {"carrier": tracker.carrier, "status": status, "provider_mode": tracker.mode,
            "provider_updated_at": tracker.updated_at, "timeline_json": timeline,
            "last_location": timeline[0]["location"] if timeline else None,
            "last_event_at": scans[0].datetime if scans else None, "delivered_at": delivered if status == "delivered" else None,
            "eta_at": tracker.est_delivery_date if status != "delivered" else None}


def stripe_payment(reference):
    return provider_get(STRIPE_URL + "payment_intents/" + reference, "STRIPE_API_KEY", "Stripe")


def stripe_refund(reference):
    return provider_get(STRIPE_URL + "refunds/" + reference, "STRIPE_API_KEY", "Stripe")
