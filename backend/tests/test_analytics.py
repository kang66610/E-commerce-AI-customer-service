from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Order
from test_foundation import client, login


def test_analytics_is_admin_only_and_includes_inclusive_days_and_csv(client):
    path = "/api/v1/admin/analytics"
    assert client.get(path).status_code == 401
    for account in ("customer1", "staff1"):
        login(client, account)
        assert client.get(path).status_code == 403
        assert client.get(path + "/report").status_code == 403
    login(client, "admin")
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        order = db.scalar(select(Order).where(Order.order_no == "ORD001"))
        order.placed_at = datetime(2026, 5, 30, 16, tzinfo=UTC)
        amount = order.total_cents
    path += "?start=2026-05-31&end=2026-06-01"
    response = client.get(path)
    assert response.status_code == 200
    snapshot = response.json
    assert snapshot["summary"]["orders"] == 1
    assert [row["orders"] for row in snapshot["daily"]] == [1, 0]
    assert snapshot["summary"]["order_value_cents"] == amount
    report = client.get(path.replace("?", "/report?"))
    assert report.mimetype == "text/csv" and report.data.startswith(b"\xef\xbb\xbf")
    assert str(Decimal(amount) / 100) in report.get_data(as_text=True)
    assert client.get("/api/v1/admin/analytics?start=2026-06-01&end=2026-05-31").status_code == 400


def test_operational_seed_covers_business_states_without_duplicating_data(client):
    runner = client.application.test_cli_runner()
    for _ in range(2):
        result = runner.invoke(args=["seed-operations"])
        assert result.exit_code == 0, result.output
    login(client, "admin")
    today = datetime.now(timezone(timedelta(hours=8))).date()
    response = client.get(f"/api/v1/admin/analytics?start={today - timedelta(days=29)}&end={today}")
    assert response.status_code == 200
    data = response.json
    with Session(client.application.extensions["db_engine"]) as db:
        assert db.scalar(select(func.count(Order.id)).where(Order.order_no.startswith("ORDOPS"))) == 90
    assert data["summary"]["orders"] >= 90
    assert data["summary"]["refund_cents"] > 0 and data["summary"]["image_turns"] > 0
    assert all(item["count"] > 0 for item in data["breakdown"]["returns"])
    assert data["quality"]["business_accuracy"]["total"] >= 40
    assert data["release_gate"]["reviewed_samples"] == 0 and not data["release_gate"]["passed"]
