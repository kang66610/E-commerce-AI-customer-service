"""Opt-in, additive local demo catalog and historical orders."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import random

import click
from flask.cli import with_appcontext
from sqlalchemy import select, text

from .db import get_db
from .models import Order, OrderItem, Product, Shipment, User


def load_market():
    result = {}
    for line in Path(__file__).with_suffix(".txt").read_text(encoding="utf8").splitlines():
        number, category, brand, name, price, style, spec, description = line.split()
        sku = f"QJ-M{int(number):03d}"
        result[sku] = (dict(sku=sku, category=category, brand=brand.replace("_", " "),
                            name=name.replace("_", " "), price_cents=int(Decimal(price) * 100),
                            attributes_json={"款式": style, "规格": spec}), description)
    return result


MARKET = load_market()
CITIES = ("广州", "深圳", "佛山", "杭州", "南京", "成都", "武汉", "上海", "重庆", "厦门", "长沙", "苏州")
CARRIERS = ("顺丰速运", "中通快递", "圆通速递", "韵达快递", "京东物流")


def shipment_for(rng, placed, now, city, number):
    pickup = placed + timedelta(hours=rng.randint(3, 20))
    if pickup > now:
        return None
    events = [(pickup, "in_transit", "东莞仓 · 已揽收")]
    arrival = pickup + timedelta(hours=rng.randint(9, 40))
    delivery = arrival + timedelta(hours=rng.randint(3, 16))
    if arrival <= now:
        events.append((arrival, "in_transit", city + "分拨中心"))
    if delivery <= now:
        events.append((delivery, "delivered", city + "社区驿站 · 已签收"))
    elif arrival <= now and rng.random() < .12:
        events.append((arrival, "exception", city + "配送站 · 地址待核对"))
    at, status, location = events[-1]
    return Shipment(carrier=rng.choice(CARRIERS), tracking_no=f"QJDEMO{number:08d}",
                    source="simulated", status=status, last_location=location, last_event_at=at,
                    synced_at=now, created_at=pickup,
                    eta_at=delivery if status == "in_transit" else None,
                    delivered_at=delivery if status == "delivered" else None,
                    timeline_json=[dict(at=t.isoformat(), status=s, location=l) for t, s, l in events])


def populate(db, now, count=2400):
    rng = random.Random(20261223)
    customers = list(db.scalars(select(User).where(User.login_name.in_(["customer1", "customer2"]),
                                                   User.role == "customer").order_by(User.login_name)))
    if len(customers) != 2:
        raise click.ClickException("请先在演示库执行 seed-demo")
    if db.scalar(select(Order.id).where(Order.order_no.like("ORDZM%")).limit(1)):
        click.echo("已存在 ORDZM 演示订单，跳过整批导入。")
        return
    if (db.scalar(select(User.id).where(User.login_name.like("market-demo-%")).limit(1))
            or db.scalar(select(Product.id).where(Product.sku.in_(MARKET.keys())).limit(1))):
        raise click.ClickException("演示账号或商品编号冲突，已停止导入。")
    old = list(db.scalars(select(Product).where(Product.sku.in_([f"QJ-{i:03d}" for i in [1, 2, 3, 4, 5, *range(1001, 1301)]]), Product.status == "active",
                                                Product.stock_qty > 0).order_by(Product.sku)))
    new = [Product(**fields, stock_qty=rng.randint(5, 185), status="active",
                   created_at=now - timedelta(days=95)) for fields, _ in MARKET.values()]
    shoppers = [User(login_name=f"market-demo-{i:04d}", display_name=f"模拟顾客 {i:04d}",
                     role="customer", is_active=False, password_hash="!", created_at=now - timedelta(days=100))
                for i in range(480)]
    db.add_all(new + shoppers)
    db.flush()
    goods = new + old
    weights = [(rng.uniform(.4, 2.5) if p.sku in MARKET else .13) /
               max(1, p.price_cents / 20000) ** .6 for p in goods]
    for i in range(count):
        hours = [6, 9, 29, 36, 105, 120, 220, 310, 552, 700, 815, 910]
        age = hours[i] if i < len(hours) else rng.randrange(1, 90 * 24)
        placed = now - timedelta(hours=age, minutes=rng.randrange(60))
        buyer = customers[i % 2] if i < len(hours) else rng.choice(shoppers)
        city = CITIES[int(buyer.login_name[-4:]) % len(CITIES)] if i >= len(hours) else ("佛山", "深圳")[i % 2]
        first = rng.choices(goods, weights)[0]
        peers = [p for p in goods if p.category == first.category and p != first]
        basket = [first]
        if peers and rng.random() < .24:
            basket.extend(rng.sample(peers, min(len(peers), rng.choice([1, 1, 2]))))
        items = [OrderItem(product_id=p.id, sku_snapshot=p.sku, name_snapshot=p.name,
                           category_snapshot=p.category, unit_price_cents=p.price_cents, created_at=placed,
                           quantity=rng.choice([1, 1, 1, 2, 3]) if p.price_cents < 7900 else 1)
                 for p in basket]
        total = sum(item.quantity * item.unit_price_cents for item in items)
        cancelled = i == 10 or (i >= len(hours) and rng.random() < .052)
        shipment = None if cancelled else shipment_for(rng, placed, now, city, i)
        status = "cancelled" if cancelled else "processing" if not shipment else (
            "delivered" if shipment.delivered_at else "shipped")
        discount = 3000 if total >= 29900 and rng.random() < .6 else 0
        db.add(Order(order_no=f"ORDZM{placed:%y%m%d%H%M}{i:04d}", customer_id=buyer.id,
                     items=items, shipment=shipment, status=status, placed_at=placed, created_at=placed,
                     updated_at=shipment.last_event_at if shipment else placed + timedelta(minutes=5),
                     shipping_address=f"{city}市 · 演示社区 {buyer.login_name[-1]} 号自提点",
                     total_cents=total, discount_cents=0 if cancelled else discount,
                     paid_cents=0 if cancelled else total - discount, payment_live=False))
    db.flush()
    click.echo(f"新增 {len(new)} 款商品、{len(shoppers)} 位模拟顾客、{count} 笔演示订单。")


@click.command("seed-market")
@with_appcontext
def seed_market():
    """Append a simulated 90-day order history to a demo database only."""
    db = get_db()
    with db.begin():
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(52161001)"))
        populate(db, datetime.now(UTC).replace(microsecond=0))

