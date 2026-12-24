from test_foundation import change, chat_turn, client, login


def test_private_turn_drilldown_and_previous_period(client):
    path = "/api/v1/admin/analytics/insights"
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    turn = chat_turn(client, conversation, "帮我查 ORD001 物流")
    assert client.get(path).status_code == 403
    login(client, "staff1")
    assert client.get(path).status_code == 403
    login(client, "admin")
    data = client.get(path).json
    row = next(r for r in data["turns"] if r["id"] == turn["turn_id"])
    assert "order_tracking" in row["intents"]
    assert row["status"] == "completed" and row["elapsed"] >= 0
    assert row["tools"] and "ORD001" not in str(row)
    assert data["to"] < row["date"] and not data["limited"]
    history = client.get("/api/v1/admin/quality/" + row["id"]).json["history"]
    assert [r["role"] for r in history if r["current"]] == ["customer", "assistant"]
    assert "ORD001" not in str(history)


def test_draft_requires_assignment_and_never_sends(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    turn = chat_turn(client, conversation, "请帮我转人工客服")
    number = turn["payload"]["blocks"][-1]["ticket_no"]
    path = "/staff/tickets/" + number
    assert change(client, "POST", path + "/assist", {}).status_code == 403
    login(client, "staff1")
    pending = client.get("/api/v1" + path).json
    assert not pending["context"] and not pending["messages"]
    assert change(client, "POST", path + "/assist", {}).status_code == 403
    assert change(client, "POST", path + "/actions", {
        "action": "claim", "expected_version": pending["version"]
    }).status_code == 200
    before = client.get("/api/v1" + path).json
    assert before["context"]["customer"] and not before["context"]["preferences"]
    draft = change(client, "POST", path + "/assist", {}).json
    assert draft["source"] == "local" and draft["draft"] and draft["summary"]
    after = client.get("/api/v1" + path).json
    assert before["messages"] == after["messages"] and before["version"] == after["version"]
    login(client, "staff2")
    assert change(client, "POST", path + "/assist", {}).status_code == 404
