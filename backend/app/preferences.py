"""Explicit, customer-controlled preferences with bounded lifetime."""

from datetime import UTC, datetime, timedelta
import re
from typing import Literal

from flask import Blueprint, abort, g
from pydantic import Field, StrictBool, StrictInt, StrictStr, model_validator
from sqlalchemy import select

from .auth import require_roles
from .conversation_graph.router import BUDGET, CATEGORY_ATTRIBUTES, price_cents
from .db import get_db
from .http import Input, read_input
from .models import CustomerPreference, User
from .orders import date_json, utc_time


preferences = Blueprint("preferences", __name__, url_prefix="/api/v1/customer/preferences")
LIFETIME = timedelta(days=180)
SIZE = re.compile(r"(?:XXS|XS|S|M|L|XL|XXL|XXXL|[1-9]\d{0,2}(?:\.5)?(?:mm|cm)?)", re.IGNORECASE)


class PreferenceInput(Input):
    category: str = Field(min_length=1, max_length=64)
    key: Literal["budget_cents", "usage", "fit", "size"]
    value: StrictInt | StrictStr

    @model_validator(mode="after")
    def validate_value(self):
        if self.key == "budget_cents":
            valid = type(self.value) is int and 0 <= self.value <= 100_000_000
        elif self.key == "usage":
            valid = self.value in ("运动", "通勤", "游戏", "办公")
        elif self.key == "fit":
            valid = self.value == "轻便"
        else:
            valid = isinstance(self.value, str) and SIZE.fullmatch(self.value)
        if not valid:
            raise ValueError("Invalid preference value")
        return self


class PreferenceSettings(Input):
    enabled: StrictBool


def extract_preferences(content):
    """Capture explicit durable statements, never model guesses or shopping examples."""
    if not any(marker in content for marker in ("平时", "平常", "通常", "长期", "一直", "喜欢", "偏好", "记住", "我的预算")):
        return []
    if any(marker in content for marker in ("不是我", "送朋友", "送人", "替别人", "这次", "临时", "如果", "不喜欢", "不要记", "忘掉")):
        return []
    categories = [name for name in CATEGORY_ATTRIBUTES if name in content]
    if len(categories) != 1:
        return []
    values = {}
    budget = BUDGET.search(content)
    if budget:
        values["budget_cents"] = price_cents(budget[1] or budget[2])
    usages = [name for name in ("运动", "通勤", "游戏", "办公") if name in content]
    if len(usages) == 1 and f"不{usages[0]}" not in content:
        values["usage"] = usages[0]
    if re.search(r"(?:喜欢|偏好|希望|要)\s*(?:戴起来)?(?:轻便|轻一点|轻一些|轻量)", content):
        values["fit"] = "轻便"
    size = re.search(r"(?:尺码|表盘)\s*(?:是|为|用)?\s*[:：]?\s*([0-9A-Za-z.]+)", content)
    if size and SIZE.fullmatch(size[1]):
        values["size"] = size[1]
    return [PreferenceInput(category=categories[0], key=key, value=value) for key, value in values.items()]


def active_preferences(customer_id, category):
    db = get_db()
    rows = db.scalars(select(CustomerPreference).join(User).where(
        User.id == customer_id, User.personalization_enabled.is_(True),
        CustomerPreference.category == category, CustomerPreference.expires_at > datetime.now(UTC),
    ))
    return {row.key: row.value for row in rows}


def store_preference(db, customer_id, item, now, *, turn_id=None, observed_at=None):
    row = db.scalar(select(CustomerPreference).where(CustomerPreference.customer_id == customer_id,
        CustomerPreference.category == item.category, CustomerPreference.key == item.key))
    if row and observed_at and utc_time(row.updated_at) > utc_time(observed_at):
        return
    if row is None:
        row = CustomerPreference(customer_id=customer_id, category=item.category, key=item.key)
        db.add(row)
    row.value = item.value
    row.source = "conversation" if turn_id else "customer"
    row.source_turn_id = turn_id
    row.confidence = 95 if turn_id else 100
    row.updated_at = utc_time(observed_at) if observed_at else now
    row.expires_at = now + LIFETIME
    return row


def preference_json(row, now):
    return {"id": str(row.id), "category": row.category, "key": row.key, "value": row.value,
            "source": row.source, "confidence": row.confidence,
            "source_turn_id": str(row.source_turn_id) if row.source_turn_id else None,
            "updated_at": date_json(row.updated_at), "expires_at": date_json(row.expires_at),
            "expired": utc_time(row.expires_at) <= now}


@preferences.get("")
@require_roles("customer")
def list_preferences():
    now = datetime.now(UTC)
    rows = get_db().scalars(select(CustomerPreference).where(CustomerPreference.customer_id == g.user.id)
                           .order_by(CustomerPreference.category, CustomerPreference.key))
    return {"enabled": g.user.personalization_enabled, "items": [preference_json(row, now) for row in rows]}


@preferences.patch("/settings")
@require_roles("customer")
def update_settings():
    value = read_input(PreferenceSettings)
    db = get_db()
    user = db.get(User, g.user.id, with_for_update=True, populate_existing=True)
    user.personalization_enabled = value.enabled
    user.preference_revision += 1
    db.commit()
    return {"enabled": value.enabled}


@preferences.put("")
@require_roles("customer")
def save_preference():
    item = read_input(PreferenceInput)
    db = get_db()
    user = db.get(User, g.user.id, with_for_update=True, populate_existing=True)
    user.preference_revision += 1
    now = datetime.now(UTC)
    row = store_preference(db, user.id, item, now)
    db.commit()
    return preference_json(row, now)


@preferences.delete("/<uuid:preference_id>")
@require_roles("customer")
def delete_preference(preference_id):
    db = get_db()
    user = db.get(User, g.user.id, with_for_update=True, populate_existing=True)
    row = db.scalar(select(CustomerPreference).where(CustomerPreference.id == preference_id,
                                                      CustomerPreference.customer_id == user.id))
    if row is None:
        abort(404, description="未找到该偏好。")
    user.preference_revision += 1
    db.delete(row)
    db.commit()
    return "", 204
