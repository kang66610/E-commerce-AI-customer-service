from hashlib import sha256
from pathlib import Path
import re

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Order, Product
from test_foundation import client, login


ROOT = Path(__file__).resolve().parents[2]
GOODS = ROOT / "frontend/public/goods"
PLACEHOLDER = ("千姬轻风", "千姬远山", "千姬晨雾", "千姬星河", "千姬墨白",
               "千姬云杉", "千姬青岚", "千姬拾光", "千姬微澜", "千姬北辰")
PRICE_BANDS = {
    "键盘": (9900, 129900),
    "耳机": (7900, 249900),
    "手表": (12900, 299900),
    "音箱": (6900, 199900),
    "配件": (1900, 49900),
}


def catalog_photo(sku):
    if sku.startswith("QJ-M"):
        return GOODS / f"{int(sku[4:])}.webp"
    return GOODS / f"{sku.lower()}.webp"


def test_seeded_3c_catalog_has_realistic_copy_prices_and_photos(client):
    listing = client.get("/api/v1/store/products?limit=48")
    assert listing.status_code == 200
    assert listing.json["total"] >= 250

    names = set()
    offset = 0
    while True:
        page = client.get(f"/api/v1/store/products?limit=48&offset={offset}").json
        for item in page["items"]:
            if item["sku"].startswith("QJ-M"):
                continue
            names.add(item["name"])
            assert not any(item["name"].startswith(prefix) for prefix in PLACEHOLDER)
            low, high = PRICE_BANDS[item["category"]]
            assert low <= item["price_cents"] <= high
            assert len(item["description"]) >= 24
            assert "选购时请确认桌面空间" not in item["description"]
            photo = catalog_photo(item["sku"])
            assert photo.is_file(), photo
            with Image.open(photo) as image:
                image.verify()
        if not page["has_more"]:
            break
        offset = page["next_offset"]

    assert len(names) >= 250
    hero = client.get("/api/v1/store/products/QJ-001").json["product"]
    assert hero["sku"] == "QJ-001" and "键盘" in hero["name"]
    assert "潮汐无线机械键盘" == hero["name"] or "机械" in hero["name"]
    watch = client.get("/api/v1/store/products?q=方舟智能手表").json["items"]
    assert [row["sku"] for row in watch] == ["QJ-003"]


def test_enrich_catalog_updates_legacy_rows_and_adds_repeatable_sales(client):
    with Session(client.application.extensions["db_engine"]) as db:
        product = db.scalar(select(Product).where(Product.sku == "QJ-1001"))
        product.name = "千姬轻风手表 1"
        product.price_cents = 19900
        db.commit()

    runner = client.application.test_cli_runner()
    first = runner.invoke(args=["enrich-catalog"])
    assert first.exit_code == 0, (first.output, first.exception)
    second = runner.invoke(args=["enrich-catalog"])
    assert second.exit_code == 0, (second.output, second.exception)

    restored = client.get("/api/v1/store/products/QJ-1001").json["product"]
    assert restored["name"] != "千姬轻风手表 1"
    assert restored["description"]
    sales = client.get("/api/v1/store/products?sort=sales&limit=5").json["items"]
    assert sales[0]["sold_units"] > 0
    assert [row["sold_units"] for row in sales] == sorted((row["sold_units"] for row in sales), reverse=True)

    login(client, "customer1")
    orders = client.get("/api/v1/customer/orders").json["items"]
    assert len(orders) == 2

    with Session(client.application.extensions["db_engine"]) as db:
        catalog_orders = db.scalar(select(func.count()).select_from(Order).where(Order.order_no.like("ORD3C%")))
        assert catalog_orders >= 180
        again = db.scalar(select(func.count()).select_from(Order).where(Order.order_no.like("ORD3C%")))
        assert again == catalog_orders


HERO_COPY = {
    "QJ-001": {"category": "键盘", "traits": ("深灰", "无线", "机械")},
    "QJ-002": {"category": "耳机", "traits": ("白色", "头戴", "降噪")},
    "QJ-003": {"category": "手表", "traits": ("黑色", "硅胶", "46mm")},
    "QJ-004": {"category": "配件", "traits": ("白色", "充电", "USB-C")},
    "QJ-005": {"category": "音箱", "traits": ("灰色", "便携", "蓝牙")},
    "QJ-006": {"category": "手表", "traits": ("银色", "金属", "40mm")},
}
FEATURED_HEROES = ["QJ-001", "QJ-002", "QJ-003", "QJ-005"]


def photo_digest(sku):
    path = catalog_photo(sku)
    assert path.is_file(), path
    return sha256(path.read_bytes()).hexdigest()


def catalog_products(client):
    with Session(client.application.extensions["db_engine"]) as db:
        return list(db.scalars(select(Product).where(Product.sku.like("QJ-%"), ~Product.sku.like("QJ-M%"))
                               .order_by(Product.sku)))


def test_hero_photos_are_dedicated_and_match_flagship_copy(client):
    products = {row.sku: row for row in catalog_products(client)}
    hero_hashes = {sku: photo_digest(sku) for sku in HERO_COPY}
    assert len(set(hero_hashes.values())) == len(HERO_COPY)
    reused = [row.sku for row in products.values()
              if row.sku not in HERO_COPY and photo_digest(row.sku) in hero_hashes.values()]
    assert reused == []

    for sku, expected in HERO_COPY.items():
        row = products[sku]
        text = " ".join([row.name, row.description or "", *(row.attributes_json or {}).values()])
        assert row.category == expected["category"]
        assert all(trait in text for trait in expected["traits"])


def test_generated_3c_names_drop_serial_suffixes_and_stay_searchable(client):
    names = []
    for row in catalog_products(client):
        if row.sku in HERO_COPY:
            continue
        names.append(row.name)
        assert not re.search(r"\s\d+$", row.name), row.name
        assert "QJ-" not in row.name, row.name
        nouns = {"手表": ("手表",), "耳机": ("耳机",), "键盘": ("键盘",), "音箱": ("音箱",),
                 "配件": ("充电", "支架", "扩展", "收纳", "配件")}[row.category]
        assert any(noun in row.name for noun in nouns), row.name
        assert row.brand and row.brand in row.name
    assert len(names) == len(set(names))
    assert len(names) >= 240


def test_store_search_matches_color_feature_and_form_factor(client):
    white = client.get("/api/v1/store/products?q=白色耳机&limit=48").json
    assert white["total"] >= 1
    assert all(row["category"] == "耳机" and row["attributes"]["颜色"] == "白色" for row in white["items"])

    anc = client.get("/api/v1/store/products?q=降噪&limit=48").json
    assert anc["total"] > 1
    assert all("降噪" in (row["name"] + row["description"] + "".join(row["attributes"].values()))
               for row in anc["items"])

    mechanical = client.get("/api/v1/store/products?q=机械键盘&limit=48").json
    assert mechanical["total"] > 1
    assert all(row["category"] == "键盘" for row in mechanical["items"])
    assert any("机械" in (row["name"] + row["description"] + "".join(row["attributes"].values()))
               for row in mechanical["items"])

    over_ear = client.get("/api/v1/store/products?q=头戴&limit=48").json
    assert any(row["sku"] == "QJ-002" for row in over_ear["items"])

    watch = client.get("/api/v1/store/products?q=方舟智能手表").json["items"]
    assert [row["sku"] for row in watch] == ["QJ-003"]


def test_recommend_finds_flagship_by_description_term(client):
    from app.catalog import recommend_products

    with client.application.app_context():
        rows = recommend_products(term="头戴")
    assert any(row["sku"] == "QJ-002" for row in rows)


def test_store_featured_listing_returns_3c_heroes(client):
    page = client.get("/api/v1/store/products?featured=1&limit=4")
    assert page.status_code == 200, page.json
    assert [row["sku"] for row in page.json["items"]] == FEATURED_HEROES
    assert all(row["category"] in {"键盘", "耳机", "手表", "音箱"} for row in page.json["items"])
