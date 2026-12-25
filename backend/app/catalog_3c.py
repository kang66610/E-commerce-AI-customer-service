"""Deterministic 3C demo catalog with domestic-style prices and copy."""
from datetime import UTC, datetime, timedelta
import random

import click
from flask.cli import with_appcontext
from sqlalchemy import select, text

from .db import get_db
from .models import Order, OrderItem, Product, Shipment, User


HEROES = (
    dict(sku="QJ-001", name="潮汐无线机械键盘", category="键盘", brand="千姬", price_cents=29900,
         attributes_json={"颜色": "深灰", "连接": "无线", "轴体": "机械"},
         description="深灰机身搭配机械轴体，支持无线连接。适合日常码字和轻度游戏，桌面请预留全尺寸键盘空间。"),
    dict(sku="QJ-002", name="云朵降噪耳机", category="耳机", brand="千姬", price_cents=38900,
         attributes_json={"颜色": "白色", "连接": "蓝牙", "降噪": "主动降噪"},
         description="白色头戴造型，蓝牙连接并支持主动降噪。通勤和办公时可隔开环境噪声，充电盒或线材以包装清单为准。"),
    dict(sku="QJ-003", name="方舟智能手表", category="手表", brand="千姬", price_cents=44900,
         attributes_json={"颜色": "黑色", "表带": "硅胶", "表盘": "46mm"},
         description="黑色硅胶表带搭配 46mm 表盘，适合运动记录和消息提醒。腕围偏细时可改选更小表盘款。"),
    dict(sku="QJ-004", name="栖木桌面充电座", category="配件", brand="千姬", price_cents=12900,
         attributes_json={"颜色": "白色", "接口": "USB-C"},
         description="白色桌面无线充电座，USB-C 供电。适合放在床头或工位，为手机补电，请核对设备是否支持无线充电。"),
    dict(sku="QJ-005", name="晴川便携音箱", category="音箱", brand="千姬", price_cents=23900,
         attributes_json={"颜色": "灰色", "连接": "蓝牙", "防水": "IPX7"},
         description="灰色便携音箱支持蓝牙连接和 IPX7 防水。适合书桌和短途出行，摆放时请为出音孔留出空间。"),
    dict(sku="QJ-006", name="留白经典手表", category="手表", brand="千姬", price_cents=19900,
         attributes_json={"颜色": "银色", "表带": "金属", "表盘": "40mm"},
         description="银色金属表带搭配 40mm 表盘，风格偏通勤。当前演示库中该款为下架状态，仅用于后台维护验证。"),
)

SERIES = {
    "手表": ("时简", "北辰", "澄川", "野径", "薄暮", "青石"),
    "耳机": ("声屿", "云听", "夜航", "轻壳", "远场", "沐音"),
    "键盘": ("键川", "青轴", "墨白", "薄雾", "岩点", "渡口"),
    "音箱": ("晴川", "谷响", "岸歌", "木野", "潮声", "岚音"),
    "配件": ("栖木", "简充", "途伴", "桌伴", "线集", "能方"),
}
MODELS = {
    "手表": ("S2", "S3", "Lite", "Move", "Classic", "Active"),
    "耳机": ("Air", "Buds", "Max", "Neo", "Flex", "Pro"),
    "键盘": ("K68", "K75", "K87", "K98", "K104", "Air"),
    "音箱": ("Mini", "Go", "Home", "Beat", "Cube", "Wave"),
    "配件": ("C20", "C30", "Hub", "Dock", "Stand", "Pack"),
}
SPECS = (
    ("手表", 60, 19900, 129900, {"颜色": ("黑色", "白色", "银色", "灰色", "蓝色", "金色"),
                             "表带": ("硅胶", "金属", "皮革", "尼龙"),
                             "表盘": ("40mm", "42mm", "44mm", "46mm")}),
    ("耳机", 60, 9900, 199900, {"颜色": ("黑色", "白色", "银色", "灰色"),
                            "连接": ("蓝牙", "无线", "有线"), "降噪": ("主动降噪",)}),
    ("键盘", 60, 12900, 89900, {"颜色": ("黑色", "白色", "深灰", "灰色"),
                             "连接": ("无线", "有线", "蓝牙"), "轴体": ("机械", "静音", "薄膜")}),
    ("音箱", 60, 8900, 129900, {"颜色": ("黑色", "白色", "灰色", "蓝色"),
                            "连接": ("蓝牙", "无线"), "防水": ("IPX7",)}),
    ("配件", 60, 2900, 39900, {"颜色": ("黑色", "白色", "原木色", "灰色"), "接口": ("USB-C",)}),
)
FEATURED_HEROES = ("QJ-001", "QJ-002", "QJ-003", "QJ-005")
ACCESSORY_KIND = {"C20": "充电座", "C30": "充电线", "Hub": "扩展坞", "Dock": "充电座", "Stand": "支架", "Pack": "收纳包"}
HEADPHONE_FORMS = ("头戴", "入耳", "颈挂")
NAME_VARIANTS = ("标准款", "轻享款", "升级款", "通勤款", "桌面款", "便携款")
CITIES = ("广州", "深圳", "佛山", "杭州", "南京", "成都", "武汉", "上海", "重庆", "厦门")
CARRIERS = ("顺丰速运", "中通快递", "圆通速递", "韵达快递", "京东物流")


def product_kind(category, model, attributes):
    if category == "手表":
        return "智能手表"
    if category == "耳机":
        return f"{attributes['款式']}耳机"
    if category == "键盘":
        return f"{attributes['轴体']}键盘"
    if category == "音箱":
        return "便携音箱"
    return ACCESSORY_KIND[model]


def product_name(category, series, model, attributes, index, used):
    color = attributes["颜色"]
    kind = product_kind(category, model, attributes)
    base = f"{series} {model} {color}{kind}"
    extras = [value for key, value in attributes.items() if key != "颜色" and value not in base]
    candidates = [base, *[f"{base} {' '.join(extras[:count])}" for count in range(1, len(extras) + 1)]]
    candidates.extend(f"{candidates[-1]} {variant}" for variant in NAME_VARIANTS)
    candidates.extend(f"{base} {variant}" for variant in NAME_VARIANTS)
    for candidate in candidates:
        if candidate not in used:
            used.add(candidate)
            return candidate
    fallback = f"{base} {NAME_VARIANTS[index % len(NAME_VARIANTS)]} {index}"
    used.add(fallback)
    return fallback


def describe(category, attributes, model=""):
    if category == "手表":
        return (f"{attributes['颜色']}{attributes['表带']}表带，{attributes['表盘']}表盘。"
                "适合日常看时、运动记录和消息提醒。下单前请对照腕围确认表盘大小。")
    if category == "耳机":
        return (f"{attributes['颜色']}{attributes['款式']}耳机，{attributes['连接']}连接，{attributes['降噪']}。"
                "适合通勤和办公听音。请先核对播放设备是否支持该连接方式。")
    if category == "键盘":
        return (f"{attributes['颜色']}{attributes['轴体']}键盘，{attributes['连接']}连接。"
                "适合办公码字和日常输入。请确认桌面空间和轴体手感。")
    if category == "音箱":
        return (f"{attributes['颜色']}便携音箱，{attributes['连接']}连接，{attributes['防水']}。"
                "适合书桌、卧室和短途出行。摆放时请为出音孔留出空间。")
    kind = ACCESSORY_KIND.get(model, "配件")
    return (f"{attributes['颜色']}{kind}，{attributes['接口']}接口。"
            "用于充电、支架或桌面扩展。下单前请核对设备接口与所需功率。")


def catalog_rows():
    rng = random.Random(20261211)
    rows = []
    used_names = {hero["name"] for hero in HEROES}
    for hero in HEROES:
        rows.append({**hero, "stock_qty": 18 if hero["sku"] != "QJ-006" else 9,
                     "status": "inactive" if hero["sku"] == "QJ-006" else "active"})
    index = 0
    for category, count, low, high, pools in SPECS:
        for _ in range(count):
            index += 1
            attributes = {key: rng.choice(values) for key, values in pools.items()}
            if category == "耳机":
                attributes = {"款式": HEADPHONE_FORMS[index % len(HEADPHONE_FORMS)], **attributes}
            series = SERIES[category][index % len(SERIES[category])]
            model = MODELS[category][(index // len(SERIES[category])) % len(MODELS[category])]
            sku = f"QJ-{1000 + index}"
            price = rng.randrange(low // 100, high // 100 + 1) * 100
            rows.append({
                "sku": sku,
                "name": product_name(category, series, model, attributes, index, used_names),
                "category": category, "brand": series, "price_cents": price,
                "stock_qty": 0 if rng.random() < 0.05 else rng.randrange(6, 120),
                "status": "inactive" if rng.random() < 0.04 else "active",
                "attributes_json": attributes, "description": describe(category, attributes, model),
            })
    return rows


CATALOG_SKUS = tuple(row["sku"] for row in catalog_rows())


def apply_catalog(db, overwrite=False):
    changed = 0
    for entry in catalog_rows():
        product = db.scalar(select(Product).where(Product.sku == entry["sku"]))
        if product is None:
            db.add(Product(**entry))
            changed += 1
            continue
        if overwrite or not product.description:
            product.name = entry["name"]
            product.category = entry["category"]
            product.brand = entry["brand"]
            product.price_cents = entry["price_cents"]
            product.attributes_json = entry["attributes_json"]
            product.description = entry["description"]
            if overwrite:
                product.stock_qty = entry["stock_qty"]
                product.status = entry["status"]
            changed += 1
        elif not product.attributes_json:
            product.attributes_json = entry["attributes_json"]
    return changed


def shipment_for(rng, placed, now, city, number):
    pickup = placed + timedelta(hours=rng.randint(4, 18))
    if pickup > now:
        return None
    events = [(pickup, "in_transit", "东莞仓 · 已揽收")]
    arrival = pickup + timedelta(hours=rng.randint(10, 36))
    delivery = arrival + timedelta(hours=rng.randint(4, 14))
    if arrival <= now:
        events.append((arrival, "in_transit", city + "分拨中心"))
    if delivery <= now:
        events.append((delivery, "delivered", city + "驿站 · 已签收"))
    at, status, location = events[-1]
    return Shipment(carrier=rng.choice(CARRIERS), tracking_no=f"QJ3C{number:08d}",
                    source="simulated", status=status, last_location=location, last_event_at=at,
                    synced_at=now, created_at=pickup,
                    eta_at=delivery if status == "in_transit" else None,
                    delivered_at=delivery if status == "delivered" else None,
                    timeline_json=[dict(at=t.isoformat(), status=s, location=l) for t, s, l in events])


def populate_sales(db, now, count=240):
    if db.scalar(select(Order.id).where(Order.order_no.like("ORD3C%")).limit(1)):
        click.echo("已存在 ORD3C 演示订单，跳过销量补齐。")
        return 0
    rng = random.Random(20261224)
    shoppers = list(db.scalars(select(User).where(User.login_name.like("catalog-demo-%"))))
    if not shoppers:
        shoppers = [User(login_name=f"catalog-demo-{i:03d}", display_name=f"目录模拟顾客 {i:03d}",
                         role="customer", is_active=False, password_hash="!",
                         created_at=now - timedelta(days=100)) for i in range(80)]
        db.add_all(shoppers)
        db.flush()
    goods = list(db.scalars(select(Product).where(Product.sku.in_(CATALOG_SKUS), Product.status == "active",
                                                  Product.stock_qty > 0).order_by(Product.sku)))
    if len(goods) < 20:
        raise click.ClickException("请先执行 seed-demo 或 enrich-catalog 以准备 3C 商品。")
    weights = [1.8 / max(1, product.price_cents / 18000) ** 0.55 for product in goods]
    for index in range(count):
        placed = now - timedelta(hours=rng.randrange(6, 90 * 24), minutes=rng.randrange(60))
        buyer = rng.choice(shoppers)
        city = CITIES[index % len(CITIES)]
        first = rng.choices(goods, weights)[0]
        peers = [row for row in goods if row.category == first.category and row != first]
        basket = [first]
        if peers and rng.random() < 0.22:
            basket.append(rng.choice(peers))
        items = [OrderItem(product_id=product.id, sku_snapshot=product.sku, name_snapshot=product.name,
                           category_snapshot=product.category, unit_price_cents=product.price_cents,
                           created_at=placed, quantity=1 if product.price_cents >= 19900 else rng.choice([1, 1, 2]))
                 for product in basket]
        total = sum(item.quantity * item.unit_price_cents for item in items)
        cancelled = rng.random() < 0.05
        shipment = None if cancelled else shipment_for(rng, placed, now, city, index)
        status = "cancelled" if cancelled else "processing" if not shipment else (
            "delivered" if shipment.delivered_at else "shipped")
        discount = 3000 if total >= 29900 and rng.random() < 0.45 else 0
        db.add(Order(order_no=f"ORD3C{placed:%y%m%d%H%M}{index:04d}", customer_id=buyer.id,
                     items=items, shipment=shipment, status=status, placed_at=placed, created_at=placed,
                     updated_at=shipment.last_event_at if shipment else placed + timedelta(minutes=8),
                     shipping_address=f"{city}市 · 演示社区 {buyer.login_name[-1]} 号",
                     total_cents=total, discount_cents=0 if cancelled else discount,
                     paid_cents=0 if cancelled else total - discount, payment_live=False))
    db.flush()
    return count


@click.command("enrich-catalog")
@with_appcontext
def enrich_catalog():
    """Refresh 3C names, prices, descriptions and simulated sales on a demo database."""
    db = get_db()
    now = datetime.now(UTC).replace(microsecond=0)
    with db.begin():
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(52161001)"))
        updated = apply_catalog(db, overwrite=True)
        added = populate_sales(db, now)
    click.echo(f"已更新 {updated} 款 3C 商品，新增 {added} 笔目录演示订单。")
