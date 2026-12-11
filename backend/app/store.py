from flask import Blueprint, abort, request
from sqlalchemy import func, select

from .db import get_db
from .http import matching_text
from .models import Product


store = Blueprint("store", __name__, url_prefix="/api/v1/store")
SORTS = {"recommended", "price_asc", "price_desc", "new"}


def store_product(row):
    return {
        "sku": row.sku, "name": row.name, "category": row.category, "brand": row.brand,
        "price_cents": row.price_cents, "in_stock": row.stock_qty > 0,
        "stock_qty": row.stock_qty, "attributes": row.attributes_json or {},
    }


def active_products():
    return select(Product).where(Product.status == "active")


@store.get("/categories")
def categories():
    rows = get_db().execute(
        select(Product.category, func.count()).where(Product.status == "active")
        .group_by(Product.category).order_by(Product.category)
    ).all()
    return {"items": [{"category": category, "count": count} for category, count in rows]}


@store.get("/products")
def products():
    sort = request.args.get("sort", "recommended")
    if sort not in SORTS:
        abort(400, description="无效的排序方式。")
    limit = request.args.get("limit", 24, type=int)
    offset = request.args.get("offset", 0, type=int)
    if not 1 <= limit <= 48 or offset < 0:
        abort(400, description="无效的分页参数。")
    query = active_products()
    category = request.args.get("category", "").strip()[:64]
    if category:
        query = query.where(Product.category == category)
    term = request.args.get("q", "")
    if term.strip():
        query = query.where(matching_text(term, Product.name, Product.sku, Product.category, Product.brand))
    min_price = request.args.get("min_price_cents", type=int)
    max_price = request.args.get("max_price_cents", type=int)
    if any(value is not None and value < 0 for value in (min_price, max_price)):
        abort(400, description="无效的价格区间。")
    if min_price is not None:
        query = query.where(Product.price_cents >= min_price)
    if max_price is not None:
        query = query.where(Product.price_cents <= max_price)
    total = get_db().scalar(select(func.count()).select_from(query.subquery()))
    if sort == "price_asc":
        query = query.order_by(Product.price_cents, Product.sku)
    elif sort == "price_desc":
        query = query.order_by(Product.price_cents.desc(), Product.sku)
    elif sort == "new":
        query = query.order_by(Product.created_at.desc(), Product.sku)
    else:
        query = query.order_by(Product.sku)
    rows = list(get_db().scalars(query.offset(offset).limit(limit + 1)))
    return {"items": [store_product(row) for row in rows[:limit]], "total": total,
            "next_offset": offset + limit if len(rows) > limit else None, "has_more": len(rows) > limit}


@store.get("/products/<sku>")
def product_detail(sku):
    db = get_db()
    row = db.scalar(select(Product).where(Product.sku == sku.upper(), Product.status == "active"))
    if row is None:
        abort(404, description="未找到该商品。")
    related = list(db.scalars(active_products().where(Product.category == row.category, Product.id != row.id)
                              .order_by(Product.sku).limit(4)))
    return {"product": store_product(row), "related": [store_product(item) for item in related]}
