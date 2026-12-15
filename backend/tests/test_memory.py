from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from test_foundation import change, chat_turn, client, login


def converse(client, text):
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    return chat_turn(client, chat, text)


def test_customer_controls_cross_conversation_preferences(client):
    endpoint = "/customer/preferences"
    prompt = "我平时运动比较多，喜欢轻一点的耳机，预算五百左右。"
    login(client, "customer1")
    assert client.get("/api/v1" + endpoint).json["enabled"] is False
    converse(client, prompt)
    assert not client.get("/api/v1" + endpoint).json["items"]
    assert change(client, "PATCH", endpoint + "/settings", {"enabled": True}).status_code == 200
    converse(client, prompt)
    items = client.get("/api/v1" + endpoint).json["items"]
    assert {row["key"]: row["value"] for row in items} == {"budget_cents": 50000, "fit": "轻便", "usage": "运动"}
    assert all(row["source"] == "conversation" and row["expires_at"] and row["confidence"] for row in items)
    budget = next(row for row in items if row["key"] == "budget_cents")
    login(client, "customer2")
    assert not client.get("/api/v1" + endpoint).json["items"]
    assert change(client, "DELETE", endpoint + "/" + budget["id"]).status_code == 404
    login(client, "staff1")
    assert client.get("/api/v1" + endpoint).status_code == 403
    login(client, "customer1")
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        product = db.scalar(select(Product).where(Product.category == "耳机", Product.status == "active",
                                                 Product.stock_qty > 0, Product.price_cents <= 50000))
        product.attributes_json = {**product.attributes_json, "防汗": "支持", "佩戴": "轻便"}
        sku = product.sku
    reply = converse(client, "再给我推荐一款耳机。")
    assert "之前" in reply["text"] and "500" in reply["text"]
    assert reply["payload"]["blocks"][0]["sku"] == sku
    assert all(row["price_cents"] <= 50000 for row in reply["payload"]["blocks"])
    assert change(client, "PUT", endpoint, {"category": "耳机", "key": "budget_cents", "value": 32000}).status_code == 200
    reply = converse(client, "推荐耳机，预算六百以内。")
    assert "320" not in reply["text"]
    assert change(client, "PATCH", endpoint + "/settings", {"enabled": False}).status_code == 200
    assert "之前" not in converse(client, "再推荐一款耳机")["text"]
    converse(client, "我平时喜欢轻便耳机，我的预算七百。")
    summary = client.get("/api/v1" + endpoint).json
    assert next(row for row in summary["items"] if row["key"] == "budget_cents")["value"] == 32000
    assert change(client, "DELETE", endpoint + "/" + budget["id"]).status_code == 204
    assert all(row["key"] != "budget_cents" for row in client.get("/api/v1" + endpoint).json["items"])
