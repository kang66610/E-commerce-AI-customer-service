from flask import Blueprint, abort, request
from sqlalchemy import case, func, select

from .catalog import catalog_search
from .catalog_3c import FEATURED_HEROES
from .db import get_db
from .models import Order, OrderItem, Product
from .market import MARKET


store = Blueprint("store", __name__, url_prefix="/api/v1/store")
SORTS = {"recommended", "price_asc", "price_desc", "new", "sales"}


def with_sales(query):
    sales = (select(OrderItem.product_id, func.sum(OrderItem.quantity).label("units"))
             .join(Order, Order.id == OrderItem.order_id)
             .where(Order.status.in_(["shipped", "delivered"]))
             .group_by(OrderItem.product_id).subquery())
    units = func.coalesce(sales.c.units, 0)
    return query.outerjoin(sales, Product.id == sales.c.product_id).add_columns(units), units


def store_product(row, units):
    entry = MARKET.get(row.sku)
    specs = "、".join((row.attributes_json or {}).values())
    description = (row.description or "").strip()
    if not description:
        description = entry[1] if entry and row.name == entry[0]["name"] else ""
    if not description:
        tip = {"键盘": "选购时请确认桌面空间和设备连接方式。", "手表": "选购时可对照腕围确认表盘大小。",
               "耳机": "请先核对播放设备的音频接口和连接方式。", "音箱": "摆放时建议为出音孔留出空间。",
               "配件": "下单前请核对设备接口与所需功率。"}.get(row.category, "")
        description = (f"{specs}。" if specs else "") + tip
    return {
        "sku": row.sku, "name": row.name, "category": row.category, "brand": row.brand,
        "price_cents": row.price_cents, "in_stock": row.stock_qty > 0,
        "sold_units": units, "description": description,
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
        query = query.where(catalog_search(term))
    featured = request.args.get("featured", "") == "1"
    if featured:
        query = query.where(Product.sku.in_(FEATURED_HEROES))
    min_price = request.args.get("min_price_cents", type=int)
    max_price = request.args.get("max_price_cents", type=int)
    if any(value is not None and value < 0 for value in (min_price, max_price)):
        abort(400, description="无效的价格区间。")
    if min_price is not None:
        query = query.where(Product.price_cents >= min_price)
    if max_price is not None:
        query = query.where(Product.price_cents <= max_price)
    total = get_db().scalar(select(func.count()).select_from(query.subquery()))
    query, units = with_sales(query)
    if featured:
        query = query.order_by(case(
            *[(Product.sku == sku, index) for index, sku in enumerate(FEATURED_HEROES)],
            else_=len(FEATURED_HEROES),
        ))
    elif sort == "sales":
        query = query.order_by(units.desc(), Product.sku)
    elif sort == "price_asc":
        query = query.order_by(Product.price_cents, Product.sku)
    elif sort == "price_desc":
        query = query.order_by(Product.price_cents.desc(), Product.sku)
    elif sort == "new":
        query = query.order_by(Product.created_at.desc(), Product.sku)
    else:
        query = query.order_by((Product.stock_qty > 0).desc(), units.desc(), Product.sku)
    rows = list(get_db().execute(query.offset(offset).limit(limit + 1)))
    return {"items": [store_product(*row) for row in rows[:limit]], "total": total,
            "next_offset": offset + limit if len(rows) > limit else None, "has_more": len(rows) > limit}


@store.get("/products/<sku>")
def product_detail(sku):
    db = get_db()
    query, units = with_sales(active_products())
    result = db.execute(query.where(Product.sku == sku.upper())).first()
    if result is None:
        abort(404, description="未找到该商品。")
    row, sold = result
    related = db.execute(query.where(Product.category == row.category, Product.id != row.id)
                         .order_by(units.desc(), Product.sku).limit(4))
    return {"product": store_product(row, sold), "related": [store_product(*item) for item in related]}
