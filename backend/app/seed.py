from datetime import UTC, datetime, timedelta
import random

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import select, text
from werkzeug.security import generate_password_hash

from .catalog_3c import catalog_rows
from .db import get_db
from .models import Article, ArticleVersion, Order, OrderItem, Product, Shipment, User


ACCOUNTS = (
    ("customer1", "顾客 · 林晓", "customer"),
    ("customer2", "顾客 · 陈雨", "customer"),
    ("staff1", "客服 · 周宁", "staff"),
    ("staff2", "客服 · 许然", "staff"),
    ("admin", "店铺管理员", "admin"),
)
KNOWLEDGE = (
    ("return-policy", "return", "签收后如何申请退货？",
     "签收后 7 天内可在订单页查询退货资格。申请时请准备订单号，并保留商品、配件及包装。",
     ["退货", "售后", "签收"], {"eligible_order_statuses": ["delivered"], "window_hours_after_delivery": 168}),
    ("member-offer", "promotion", "会员积分和满减如何使用？",
     "已登录会员可参与满 299 元减 30 元的活动。部分商品不参加，最终优惠以结算页显示为准。",
     ["优惠", "满减", "积分"], None),
    ("tracking-guide", "delivery", "下单后在哪里查物流？",
     "打开「我的订单」，选择对应订单的「查看物流」，可查询承运商、运单号和最新节点。刚发货的包裹可能需要等待揽收更新。",
     ["包裹", "快递", "物流"], None),
    ("account-orders", "account", "为什么没有看到我的订单？",
     "请确认当前登录的是下单时使用的账号。切换到正确账号后，在「我的订单」查看已提交的订单。",
     ["账号", "登录", "订单归属"], None),
)


def seed_knowledge(db, editor_id, now):
    from .rag import sync_chunks

    for key, topic, title, body, aliases, rule in KNOWLEDGE:
        if db.scalar(select(Article.id).where(Article.article_key == key)) is not None:
            continue
        article = Article(article_key=key, topic=topic)
        db.add(article)
        db.flush()
        effective = now - timedelta(days=90)
        version = ArticleVersion(article_id=article.id, version_no=1, title=title, body=body,
                                 aliases_json=aliases, scope_json={}, return_rule_json=rule, status="published",
                                 editor_id=editor_id, published_at=effective, effective_from=effective)
        db.add(version)
        db.flush()
        sync_chunks(db, article, version)
    expired_key = "winter-offer"
    if db.scalar(select(Article.id).where(Article.article_key == expired_key)) is None:
        article = Article(article_key=expired_key, topic="promotion")
        db.add(article)
        db.flush()
        start = now - timedelta(days=180)
        version = ArticleVersion(article_id=article.id, version_no=1, title="年货节满 500 减 80",
                                 body="活动已结束，当前下单不再享受该优惠，最终优惠以结算页为准。",
                                 aliases_json=["年货节", "过期优惠"], scope_json={}, return_rule_json=None,
                                 status="published", editor_id=editor_id, published_at=start,
                                 effective_from=start, effective_to=now - timedelta(days=30))
        db.add(version)
        db.flush()
        sync_chunks(db, article, version)


@click.command("seed-demo")
@with_appcontext
def seed_demo():
    """Insert fictional shop data without overwriting existing records."""
    password = current_app.config.get("DEMO_PASSWORD")
    if not password or len(password) < 12:
        raise click.ClickException("Set DEMO_PASSWORD to at least 12 characters before seeding.")

    db = get_db()
    rng = random.Random(20261210)
    now = datetime.now(UTC).replace(microsecond=0)
    with db.begin():
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(52161001)"))
        users = {}
        for name, display_name, role in ACCOUNTS:
            user = db.scalar(select(User).where(User.login_name == name))
            if user is None:
                user = User(login_name=name, display_name=display_name, role=role,
                            password_hash=generate_password_hash(password))
                db.add(user)
            elif user.role != role:
                raise click.ClickException(f"Existing account {name} has a different role.")
            users[name] = user

        products = []
        for entry in catalog_rows():
            product = db.scalar(select(Product).where(Product.sku == entry["sku"]))
            if product is None:
                product = Product(**entry)
                db.add(product)
            elif not product.attributes_json:
                product.attributes_json = entry["attributes_json"]
            if not product.description:
                product.description = entry["description"]
            products.append(product)
        db.flush()
        available = [product for product in products if product.status == "active"]

        scenarios = (
            ("customer1", "shipped", "in_transit"),
            ("customer1", "processing", None),
            ("customer2", "delivered", "delivered"),
            ("customer2", "shipped", "exception"),
        )
        for position, (customer, order_status, shipment_status) in enumerate(scenarios, start=1):
            order_no = f"ORD{position:03d}"
            selected = rng.sample(available, k=2 if order_no == "ORD003" else rng.randint(1, 2))
            placed_at = now - timedelta(days=position + 1, hours=rng.randint(1, 18))
            event_at = now - timedelta(hours=rng.randint(2, 24))
            location = rng.choice(("广州转运中心", "佛山配送站", "深圳分拣中心"))
            eta_at = now + timedelta(hours=rng.randint(18, 42))
            if db.scalar(select(Order.id).where(Order.order_no == order_no)) is not None:
                continue
            order = Order(order_no=order_no, customer_id=users[customer].id, status=order_status,
                          total_cents=sum(product.price_cents for product in selected), placed_at=placed_at)
            order.items = [
                OrderItem(product_id=product.id, sku_snapshot=product.sku, name_snapshot=product.name, category_snapshot=product.category,
                          quantity=1, unit_price_cents=product.price_cents)
                for product in selected
            ]
            if shipment_status:
                order.shipment = Shipment(
                    carrier="千姬快运", tracking_no=f"QJ2026{position:04d}", status=shipment_status,
                    last_location=location, last_event_at=event_at,
                    eta_at=eta_at if shipment_status == "in_transit" else None,
                    delivered_at=event_at if shipment_status == "delivered" else None,
                    source="simulated", synced_at=now,
                )
            db.add(order)
        seed_knowledge(db, users["admin"].id, now)
    click.echo("Store data ready: accounts, catalog, orders, shipments, and help articles.")
