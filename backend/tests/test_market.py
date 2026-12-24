from pathlib import Path

from PIL import Image
from sqlalchemy import select, func

from app.db import get_db
from app.market import MARKET
from app.models import Order, OrderItem, User
from test_foundation import client, login


def test_market(client):
    assets = Path(__file__).resolve().parents[2] / "frontend/public/goods"
    for sku in MARKET:
        with Image.open(assets / f"{int(sku[4:])}.webp") as image:
            image.verify()
    runner = client.application.test_cli_runner()
    for _ in range(2):
        result = runner.invoke(args=["seed-market"])
        assert result.exit_code == 0, (result.output, result.exception)
    page = client.get("/api/v1/store/products?sort=sales").json["items"]
    assert page[0]["sold_units"] > 0
    assert [p["sold_units"] for p in page] == sorted([p["sold_units"] for p in page], reverse=True)
    assert client.get("/api/v1/store/products/QJ-M100").json["product"]["description"]
    with client.application.app_context():
        db = get_db()
        assert db.scalar(select(func.count()).select_from(Order)) == 2404
        assert not db.scalar(select(User.id).where(User.login_name.like("market-demo-%"), User.is_active))
        assert db.scalar(select(func.sum(OrderItem.quantity)).join(Order).where(
            Order.status.in_(["shipped", "delivered"]), OrderItem.sku_snapshot == page[0]["sku"]
        )) == page[0]["sold_units"]
        for order in db.scalars(select(Order).where(Order.order_no.like("ORDZM%")).limit(30)):
            assert order.total_cents == sum(item.quantity * item.unit_price_cents for item in order.items)
            if order.status != "cancelled":
                assert order.paid_cents + order.discount_cents == order.total_cents
            if order.shipment:
                assert order.placed_at < order.shipment.last_event_at <= order.shipment.synced_at

    login(client, "customer1")
    url = "/api/v1/customer/orders?limit=3"
    first = client.get(url).json
    second = client.get(url + "&cursor=" + first["next_cursor"]).json
    rows = first["items"] + second["items"]
    assert len({row["order_no"] for row in rows}) == 6
    assert rows == sorted(rows, key=lambda row: row["placed_at"], reverse=True)
