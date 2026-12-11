from flask import abort, request
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, or_

from .db import get_db


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


def read_input(schema):
    return validate_input(schema, request.get_json(silent=True))


def validate_input(schema, data):
    try:
        return schema.model_validate(data)
    except ValidationError as error:
        issue = error.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(part) for part in issue["loc"])
        abort(400, description=f"请检查表单字段 {field}。" if field else "请检查表单中的字段组合。")


def search_pattern(*columns):
    return matching_text(request.args.get("q", ""), *columns)


def matching_text(text_query, *columns):
    term = text_query.strip().lower()[:120]
    if not term:
        return True
    return or_(*(func.lower(column).contains(term, autoescape=True) for column in columns))


def filter_value(name, allowed):
    value = request.args.get(name, "")
    if value and value not in allowed:
        abort(400, description=f"无效的筛选项 {name}。")
    return value


def page(query, key, descending=False):
    limit = request.args.get("limit", 20, type=int)
    if not 1 <= limit <= 100:
        abort(400, description="每页数量应在 1 至 100 之间。")
    cursor = request.args.get("cursor", "")
    if len(cursor) > 120:
        abort(400, description="无效的分页游标。")
    if cursor:
        query = query.where(key < cursor if descending else key > cursor)
    rows = list(get_db().scalars(query.order_by(key.desc() if descending else key.asc()).limit(limit + 1)))
    next_cursor = getattr(rows[limit - 1], key.key) if len(rows) > limit else None
    return rows[:limit], next_cursor
