import json
from uuid import uuid4

from test_foundation import change, chat_turn, client, login


def test_feedback_review_and_replay(client):
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, chat, "签收后如何申请退货？")
    tid = answer["turn_id"]
    path = f"/conversations/{chat}/turns/{tid}/feedback"
    admin = "/admin/quality/" + tid
    assert client.get("/api/v1" + admin).status_code == 403
    assert change(client, "PUT", path, {"resolved": False}).status_code == 200
    login(client, "customer2")
    assert change(client, "PUT", path, {"resolved": True}).status_code == 404
    login(client, "admin")
    assert client.get("/api/v1/admin/quality?issues=1").json["items"][0]["id"] == tid
    detail = client.get("/api/v1" + admin).json
    names = [s["name"] for s in detail["attempts"][0]["spans"]]
    assert {"queue", "context", "router", "faq", "reply", "commit"} <= set(names)
    case = {"query": "签收后如何申请退货？", "expected": "return-policy"}
    assert change(client, "PUT", admin + "/case", case).status_code == 200
    assert change(client, "POST", admin + "/replay", {}).json["passed"]
    report = client.application.test_cli_runner().invoke(args=["evaluate-rag", "--reviewed", "--gate"])
    assert report.exit_code == 0, report.output
    assert json.loads(report.output)["total"] == 1
    assert change(client, "PUT", admin + "/case", {**case, "expected": None}).status_code == 200
    result = client.application.test_cli_runner().invoke(args=["evaluate-rag", "--reviewed", "--gate"])
    assert result.exit_code == 1
    assert json.loads(result.output)["false_answers"] == 1


def test_failed_attempts_keep_distinct_traces(client):
    from app.chat import worker
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    tid = change(client, "POST", f"/conversations/{chat}/turns",
                 {"client_message_id": str(uuid4()), "text": "电话13800000000"}).json["turn_id"]

    class Broken:
        def stream(self, *args, **kwargs):
            raise TimeoutError("13800000000")

    for _ in range(2):
        assert worker.process_one(client.application, Broken())
    login(client, "admin")
    detail = client.get("/api/v1/admin/quality/" + tid).json
    assert "13800000000" not in str(detail)
    assert [a["attempt"] for a in detail["attempts"]] == [1, 2]
    assert detail["attempts"][-1]["error"] == "TimeoutError"
    assert detail["status"] == "failed"


def test_retrieval_metrics():
    from app.quality import metrics
    rows = [{"expected": "a", "actual": ["b", "a"]}, {"expected": None, "actual": []}]
    report = metrics(rows)
    assert report["recall_at_3"] == 1 and report["mrr"] == .5
    assert report["top1"] == 0 and report["false_answers"] == 0
    assert not report["passed"] and not metrics([])["passed"]


def test_scope_and_miss_diagnostics(client, monkeypatch):
    from app import rag
    from app.db import get_db
    from app.models import KbRetrievalLog
    from sqlalchemy import select
    assert rag.focus_query("最近有什么优惠？", ["promotion"])
    for question in ["怎么退货，运费谁出？", "定制商品怎么退货？", "优惠券过期怎么处理？"]:
        assert rag.focus_query(question, []) is None
    assert not rag.focus_query("最近有什么优惠？", ["account"])
    client.application.config["RAG_ENABLED"] = True
    monkeypatch.setattr(rag, "embed_query", lambda _: None)
    monkeypatch.setattr(rag, "rerank", lambda q, docs: [0.01] * len(docs))
    with client.application.app_context():
        _, meta = rag.retrieve_knowledge("最近有什么优惠？", log=False, remote_rewrite=False)
        assert meta["diagnostics"]["reason"] == "below_threshold"
        assert meta["diagnostics"]["best_article"] == "member-offer"
        _, meta = rag.retrieve_knowledge("zxvu", log=False, remote_rewrite=False)
        assert meta["diagnostics"]["reason"] == "no_candidates"
        assert not get_db().scalar(select(KbRetrievalLog.id))


def test_negative_feedback_and_tool_trace(client):
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    tid = chat_turn(client, chat, "查询 ORD001 物流")["turn_id"]
    path = f"/conversations/{chat}/turns/{tid}/feedback"
    assert change(client, "PUT", path, {"resolved": "false"}).status_code == 400
    for flag in (False, True):
        assert change(client, "PUT", path, {"resolved": flag}).json == {"resolved": flag}
    login(client, "admin")
    info = client.get("/api/v1/admin/quality/" + tid).json
    assert info["feedback"] is True
    assert info["tools"][0]["name"] == "query_logistics"
    assert any(s["name"] == "tool.query_logistics" for s in info["attempts"][0]["spans"])
    assert "ORD001" not in info["question"]


def test_invalid_gate_data(client, tmp_path):
    dataset = tmp_path / "cases.json"
    sample = {"id": "one", "query": "查询物流", "expected": "tracking-guide"}
    for data in ([], [sample, sample], [{"id": "bad"}]):
        dataset.write_text(json.dumps(data), encoding="utf8")
        result = client.application.test_cli_runner().invoke(args=["evaluate-rag", "--dataset", str(dataset), "--gate"])
        assert result.exit_code != 0
