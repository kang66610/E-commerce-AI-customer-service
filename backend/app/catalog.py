from typing import Annotated, Literal

from flask import abort
from pydantic import Field, field_validator, model_validator
from sqlalchemy import case, select

from .db import get_db
from .http import Input, filter_value, matching_text, page, search_pattern
from .models import Product


Name = Annotated[str, Field(min_length=1, max_length=150)]
Category = Annotated[str, Field(min_length=1, max_length=64)]
Brand = Annotated[str, Field(min_length=1, max_length=80)]
Amount = Annotated[int, Field(ge=0, le=100_000_000, strict=True)]
Stock = Annotated[int, Field(ge=0, le=10_000_000, strict=True)]
AttributeValue = Annotated[str, Field(min_length=1, max_length=40)]
ProductStatus = Literal["active", "inactive"]


def valid_attributes(value):
    if value is None:
        return value
    if len(value) > 12 or any(not key.strip() or len(key) > 20 for key in value):
        raise ValueError("Invalid SKU attributes")
    return value


class ProductCreate(Input):
    sku: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")]
    name: Name
    category: Category
    brand: Brand | None = None
    price_cents: Amount
    stock_qty: Stock
    status: ProductStatus = "active"
    attributes: dict[str, AttributeValue] = Field(default_factory=dict)

    _attributes = field_validator("attributes")(valid_attributes)


class ProductPatch(Input):
    name: Name | None = None
    category: Category | None = None
    brand: Brand | None = None
    price_cents: Amount | None = None
    stock_qty: Stock | None = None
    status: ProductStatus | None = None
    attributes: dict[str, AttributeValue] | None = None

    _attributes = field_validator("attributes")(valid_attributes)

    @model_validator(mode="after")
    def require_values(self):
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set - {"brand", "attributes"}
        ):
            raise ValueError("Missing product fields")
        return self


def product_json(row, admin=False):
    data = {
        "sku": row.sku, "name": row.name, "category": row.category, "brand": row.brand,
        "price_cents": row.price_cents, "in_stock": row.stock_qty > 0,
    }
    if admin:
        data.update(id=str(row.id), stock_qty=row.stock_qty, status=row.status,
                    attributes=row.attributes_json or {})
    return data


def available_products():
    return select(Product).where(Product.status == "active", Product.stock_qty > 0)


def available_categories():
    query = available_products().with_only_columns(Product.category).distinct().order_by(Product.category)
    return list(get_db().scalars(query))


def recommend_products(category=None, term=None, max_price_cents=None, *, brand=None, attributes=None, preferred=None, limit=5):
    query = available_products()
    if category:
        query = query.where(Product.category == category)
    if term:
        query = query.where(matching_text(term, Product.name, Product.sku, Product.brand))
    if brand:
        query = query.where(matching_text(brand, Product.brand))
    if max_price_cents is not None:
        query = query.where(Product.price_cents <= max_price_cents)
    for key, value in (attributes or {}).items():
        query = query.where(Product.attributes_json[key].as_string() == value)
    preferred = preferred or {}
    score = sum(case((Product.attributes_json[key].as_string().in_(options), 1), else_=0)
                for key, options in preferred.items())
    order = [score.desc()] if preferred else []
    rows = get_db().scalars(query.order_by(*order, Product.price_cents, Product.sku).limit(limit))
    return [product_json(row) | ({"matched_preferences": [
        key for key, options in preferred.items() if (row.attributes_json or {}).get(key) in options
    ]} if preferred else {}) for row in rows]


def catalog_page(admin=False):
    base = select(Product) if admin else available_products()
    query = base.where(search_pattern(Product.name, Product.sku, Product.category, Product.brand))
    if admin:
        status = filter_value("status", {"active", "inactive"})
        if status:
            query = query.where(Product.status == status)
    rows, cursor = page(query, Product.sku)
    return {"items": [product_json(row, admin) for row in rows], "next_cursor": cursor}
