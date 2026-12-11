from io import BytesIO
import struct
from uuid import uuid4
import zlib

from test_foundation import change, client, login


def picture(color="darkgreen"):
    rgb = bytes((20, 90, 40) if color == "darkgreen" else (240, 140, 30))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 128, 96, 8, 2, 0, 0, 0)
    raster = zlib.compress((b"\0" + 128 * rgb) * 96)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raster) + chunk(b"IEND", b"")


def upload(client, path, data):
    csrf = client.get("/api/v1/auth/csrf").json["csrf_token"]
    return client.post(f"/api/v1{path}/attachments", data={"image": (BytesIO(data), "upload.png")},
                       headers={"X-CSRF-Token": csrf})


def test_attachment_is_validated_normalized_and_isolated_to_its_conversation(client):
    login(client, "customer1")
    path = "/conversations/" + change(client, "POST", "/conversations").json["conversation_id"]
    other = "/conversations/" + change(client, "POST", "/conversations").json["conversation_id"]
    bad = upload(client, path, b"not an image")
    assert bad.status_code == 400
    saved = upload(client, path, picture())
    assert saved.status_code == 201, saved.json
    attachment = saved.json["attachment_id"]
    retry = upload(client, path, picture())
    assert retry.status_code == 200 and retry.json["attachment_id"] == attachment
    image = client.get(f"/api/v1{path}/attachments/{attachment}")
    assert image.status_code == 200 and image.mimetype == "image/jpeg"
    assert image.headers["X-Content-Type-Options"] == "nosniff"
    assert image.data.startswith(b"\xff\xd8") and (saved.json["width"], saved.json["height"]) == (128, 96)
    message = {"client_message_id": str(uuid4()), "text": "", "attachment_id": attachment}
    assert change(client, "POST", other + "/turns", message).status_code == 404
    login(client, "customer2")
    assert client.get(f"/api/v1{path}/attachments/{attachment}").status_code == 404


def test_image_message_uses_vision_for_in_stock_catalog_matches_and_replays_safely(client, monkeypatch):
    from app.conversation_graph import graph
    from app.vision import Observation

    def recognize(content, categories, _config):
        assert content.startswith(b"\xff\xd8") and "键盘" in categories
        return Observation(category="键盘", feature="机械")

    monkeypatch.setattr(graph, "classify_image", recognize)
    login(client, "customer1")
    path = "/conversations/" + change(client, "POST", "/conversations").json["conversation_id"]
    attachment = upload(client, path, picture()).json["attachment_id"]
    other = upload(client, path, picture("orange")).json["attachment_id"]
    request = {"client_message_id": str(uuid4()), "text": "预算 400 元以内", "attachment_id": attachment}
    sent = change(client, "POST", path + "/turns", request)
    assert sent.status_code == 202, sent.json
    conflict = change(client, "POST", path + "/turns", {**request, "attachment_id": other})
    assert conflict.status_code == 409 and conflict.json["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    executed = client.application.test_cli_runner().invoke(args=["run-worker", "--once"])
    assert executed.exit_code == 0, executed.output
    replay = change(client, "POST", path + "/turns", request)
    assert replay.status_code == 200 and replay.json["status"] == "completed"
    rows = client.get(f"/api/v1{path}/messages").json["items"]
    assert len(rows) == 2 and rows[0]["attachment_id"] == attachment
    products = rows[1]["payload"]["blocks"]
    assert 0 < len(products) <= 3
    assert all(row["category"] == "键盘" and row["in_stock"] and row["price_cents"] <= 40000 for row in products)


def test_image_only_message_with_unrecognized_picture_returns_clarification(client, monkeypatch):
    from app.conversation_graph import graph
    from app.vision import Observation

    monkeypatch.setattr(graph, "classify_image", lambda *_args: Observation())
    login(client, "customer1")
    path = "/conversations/" + change(client, "POST", "/conversations").json["conversation_id"]
    attachment = upload(client, path, picture()).json["attachment_id"]
    response = change(client, "POST", path + "/turns", {"client_message_id": str(uuid4()), "attachment_id": attachment})
    assert response.status_code == 202
    assert client.application.test_cli_runner().invoke(args=["run-worker", "--once"]).exit_code == 0
    reply = client.get(f"/api/v1{path}/messages").json["items"][-1]
    assert "补拍" in reply["text"] and reply["payload"]["blocks"] == []
