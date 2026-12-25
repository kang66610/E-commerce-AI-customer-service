from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
import os
from threading import Barrier, Event
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import create_app
from app.chat import worker
from app.conversation_graph.graph import build_graph
from app.models import ChatTurn, Message, Ticket, TicketEvent
from test_foundation import change, login, return_order_skus


@pytest.fixture(scope="module")
def pg_app():
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated, migrated and seeded PostgreSQL database")
    application = create_app({"TESTING": True, "DATABASE_URL": url, "SECRET_KEY": "postgres-acceptance-key",
                              "CHAT_MODEL": None, "CHAT_MODEL_API_KEY": None, "RAG_ENABLED": False})
    engine = application.extensions["db_engine"]
    assert engine.dialect.name == "postgresql"
    yield application
    engine.dispose()


def signed_in(application, name):
    client = application.test_client()
    response = login(client, name, application.config["DEMO_PASSWORD"])
    assert response.status_code == 200, response.json
    return client


def conversation(client):
    response = change(client, "POST", "/conversations")
    assert response.status_code == 201
    return f"/conversations/{response.json['conversation_id']}"


def submit(client, path, content):
    response = change(client, "POST", f"{path}/turns", {"client_message_id": str(uuid4()), "text": content})
    assert response.status_code == 202, response.json
    return f"{path}/turns/{response.json['turn_id']}", UUID(response.json["turn_id"])


def execute(application):
    with worker.checkpoint_store(application) as store:
        assert worker.process_one(application, build_graph(store))


def status(client, turn_path):
    response = client.get(f"/api/v1{turn_path}")
    assert response.status_code == 200
    return response.json


def timeline(client, path):
    return client.get(f"/api/v1{path}/messages").json["items"]


def test_queue_parallelism_backpressure_and_conversation_order(pg_app):
    owner = signed_in(pg_app, "customer1")
    paths = [conversation(owner) for _ in range(3)]
    first = [submit(owner, path, f"查 {number} 的物流")[0]
             for path, number in zip(paths, ["ORD001", "ORD002", "ORD001"])]
    ready, release, stop = Barrier(3), Event(), Event()

    def gated_classifier(*args, **kwargs):
        from app.conversation_graph.router import ModelRoute
        if not release.is_set():
            ready.wait(timeout=10)
            assert release.wait(10)
        return ModelRoute(intents=["order_tracking"])

    def completed(turn):
        deadline = monotonic() + 10
        while monotonic() < deadline:
            if status(owner, turn)["status"] == "completed":
                return
            sleep(.05)
        pytest.fail(f"No completed turn: {turn}")

    with ExitStack() as stack:
        graphs = [build_graph(stack.enter_context(worker.checkpoint_store(pg_app)), classify=gated_classifier)
                  for _ in range(2)]
        pool = stack.enter_context(ThreadPoolExecutor(1))
        loop = pool.submit(worker.run_queue, pg_app, graphs, .05, stop)
        try:
            ready.wait(timeout=15)
            assert [status(owner, t)["status"] for t in first] == ["running", "running", "queued"]
            conflict = change(owner, "POST", paths[0] + "/turns", {
                "client_message_id": str(uuid4()), "text": "这单能退吗？"})
            assert conflict.status_code == 409 and conflict.json["error"]["code"] == "TURN_IN_PROGRESS"
            release.set()
            for turn in first:
                completed(turn)
            followups = [submit(owner, path, "这单能退吗？")[0] for path in paths[:2]]
            for i, turn in enumerate(followups):
                completed(turn)
                rows = timeline(owner, paths[i])
                assert [r["role"] for r in rows] == ["customer", "assistant"] * 2
                assert [r["seq"] for r in rows] == [1, 2, 3, 4]
                assert f"ORD00{i + 1} 的退货资格" in rows[-1]["text"]
        finally:
            release.set()
            stop.set()
            loop.result(timeout=15)


def test_postgres_planner_reads_purchase_evidence_and_reports_tool_steps(pg_app):
    from app.models import Order, OrderItem

    engine = pg_app.extensions["db_engine"]
    with Session(engine) as db:
        category = db.scalar(select(OrderItem.category_snapshot).join(Order).where(
            Order.order_no == "ORD003"
        ).order_by(OrderItem.sku_snapshot).limit(1))
    owner = signed_in(pg_app, "customer2")
    path = conversation(owner)
    turn_path, _ = submit(owner, path, f"之前买的{category}如果能换货就帮我换，不能换的话看看能不能退，另外推荐一款。")
    execute(pg_app)
    assert status(owner, turn_path)["status"] == "completed"
    reply = timeline(owner, path)[-1]
    assert "已定位" in reply["text"] or "找到多件" in reply["text"]
    assert reply["payload"]["trace"]["planning"]["executed"][0] == "purchase"
    assert all(block["type"] != "ticket" for block in reply["payload"]["blocks"])


def test_postgres_concurrent_submit_keeps_one_turn_message_and_ticket(pg_app):
    owner = signed_in(pg_app, "customer1")
    path = conversation(owner)
    payload = {"client_message_id": str(uuid4()), "text": "请帮我转人工"}
    ready = Barrier(2)

    def simultaneous_submit():
        client = signed_in(pg_app, "customer1")
        csrf = client.get("/api/v1/auth/csrf").json["csrf_token"]
        ready.wait(timeout=10)
        return client.post(f"/api/v1{path}/turns", json=payload, headers={"X-CSRF-Token": csrf})

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(simultaneous_submit) for _ in range(2)]
        responses = [item.result(timeout=20) for item in futures]
    assert sorted(response.status_code for response in responses) == [200, 202]
    assert len({response.json["turn_id"] for response in responses}) == 1
    changed = change(owner, "POST", f"{path}/turns", {**payload, "text": "换一条消息"})
    assert changed.status_code == 409 and changed.json["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    distinct = change(owner, "POST", f"{path}/turns", {**payload, "client_message_id": str(uuid4())})
    assert distinct.status_code == 409 and distinct.json["error"]["code"] == "TURN_IN_PROGRESS"
    execute(pg_app)
    rows = timeline(owner, path)
    assert [row["role"] for row in rows] == ["customer", "assistant"]
    assert len([item for item in rows[-1]["payload"]["blocks"] if item["type"] == "ticket"]) == 1


def test_postgres_forbids_cross_customer_and_cross_role_access(pg_app):
    owner = signed_in(pg_app, "customer2")
    path = conversation(owner)
    turn_path, _ = submit(owner, path, "转人工")
    execute(pg_app)
    number = timeline(owner, path)[-1]["payload"]["blocks"][0]["ticket_no"]
    stranger = signed_in(pg_app, "customer1")
    for private_path in (path, path + "/messages", turn_path, f"/tickets/{number}", "/customer/orders/ORD003/tracking"):
        assert stranger.get("/api/v1" + private_path).status_code == 404
    assert change(stranger, "POST", f"/tickets/{number}/replies", {"request_id": str(uuid4()), "text": "补充"}).status_code == 404
    assert change(stranger, "POST", f"/staff/tickets/{number}/actions", {"action": "claim", "expected_version": 1}).status_code == 403
    staff = signed_in(pg_app, "staff1")
    assert staff.get("/api/v1/admin/products").status_code == 403
    assert change(staff, "POST", "/admin/kb/articles", {"article_key": "forbidden", "topic": "general"}).status_code == 403


def test_postgres_recovers_interrupted_lease_and_fences_late_ticket_write(pg_app):
    owner = signed_in(pg_app, "customer1")
    path = conversation(owner)
    turn_path, turn_id = submit(owner, path, "请帮我转人工")
    engine = pg_app.extensions["db_engine"]

    abandoned = worker.claim_one(engine)
    assert abandoned.turn_id == turn_id and abandoned.attempt_no == 1
    assert status(owner, turn_path)["status"] == "running"
    publish = worker.event_publisher(engine, abandoned)
    assert publish("plan", {"intents": ["abandoned-attempt"]})
    with Session(engine) as db, db.begin():
        db.get(ChatTurn, turn_id).lease_until = datetime.now(UTC) - timedelta(seconds=1)

    execute(pg_app)
    assert not publish("delta", {"text": "stale-worker"})
    recovered = owner.get("/api/v1" + turn_path + "/events", headers={"Last-Event-ID": "1"}).get_data(as_text=True)
    assert '"attempt": 2' in recovered and "abandoned-attempt" not in recovered and "stale-worker" not in recovered
    stale = {"answer": "迟到的答复", "payload": {"blocks": [], "citations": []}, "context": {},
             "ticket_proposal": {"kind": "general", "summary": "迟到的建单提议"}}
    assert not worker.finalize(engine, abandoned, answer=stale)
    assert status(owner, turn_path)["status"] == "completed"
    assert [row["role"] for row in timeline(owner, path)] == ["customer", "assistant"]
    with Session(engine) as db:
        assert db.get(ChatTurn, turn_id).attempt_no == 2
        ticket_id = db.scalar(select(Ticket.id).where(Ticket.source_turn_id == turn_id))
        assert ticket_id is not None
        assert db.scalar(select(func.count(TicketEvent.id)).where(TicketEvent.ticket_id == ticket_id)) == 1
        assert db.scalar(text("SELECT count(*) FROM support_graph.checkpoints WHERE thread_id = :thread"),
                         {"thread": f"{turn_id}:2"}) > 0


@pytest.mark.parametrize(("service_kind", "item_index"), [("return", 0), ("exchange", 1)])
def test_postgres_concurrent_after_sale_merges_two_conversations(pg_app, service_kind, item_index):
    engine = pg_app.extensions["db_engine"]
    owner = signed_in(pg_app, "customer2")
    sku = return_order_skus(owner)[item_index]
    action = "换货" if service_kind == "exchange" else "退货"
    paths = [conversation(owner), conversation(owner)]
    for path in paths:
        submit(owner, path, f"帮我给 ORD003 的 {sku} 申请{action}")
    claims = [worker.claim_one(engine), worker.claim_one(engine)]
    assert len({claim.turn_id for claim in claims}) == 2
    ready = Barrier(2)
    answer = {"answer": "", "payload": {"blocks": [], "citations": []}, "context": {},
              "ticket_proposal": {"kind": "after_sale", "order_no": "ORD003", "item_sku": sku,
                                  "service_kind": service_kind, "summary": f"商品{action}"}}

    def finish(claim):
        ready.wait(timeout=10)
        return worker.finalize(engine, claim, answer=answer)

    with ThreadPoolExecutor(2) as pool:
        assert all(pool.map(finish, claims))
    numbers = [timeline(owner, path)[-1]["payload"]["blocks"][0]["ticket_no"] for path in paths]
    assert numbers[0] == numbers[1]
    assert owner.get(f"/api/v1/tickets/{numbers[0]}").json["return_case"]["service_kind"] == service_kind


def test_postgres_rolls_back_ticket_when_writing_the_reply_fails(pg_app, monkeypatch):
    owner = signed_in(pg_app, "customer1")
    path = conversation(owner)
    turn_path, turn_id = submit(owner, path, "转人工")
    engine = pg_app.extensions["db_engine"]

    def fail_after_ticket_insert(*_args, ticket_id=None, **_kwargs):
        assert ticket_id is not None
        raise RuntimeError("Injected reply write failure")

    with monkeypatch.context() as fault:
        fault.setattr(worker, "append_message", fail_after_ticket_insert)
        execute(pg_app)
    assert status(owner, turn_path)["status"] == "queued"
    with Session(engine) as db:
        assert db.scalar(select(Ticket.id).where(Ticket.source_turn_id == turn_id)) is None
        assert db.scalar(select(Message.id).where(Message.turn_id == turn_id, Message.role == "assistant")) is None
    execute(pg_app)
    assert status(owner, turn_path)["status"] == "completed"
    with Session(engine) as db:
        assert db.scalar(select(func.count(Ticket.id)).where(Ticket.source_turn_id == turn_id)) == 1
        assert db.get(ChatTurn, turn_id).attempt_no == 2


def test_postgres_failed_turn_releases_conversation_for_a_fresh_attempt(pg_app):
    owner = signed_in(pg_app, "customer1")
    path = conversation(owner)
    failed_path, failed_id = submit(owner, path, "转人工")

    class UnavailableGraph:
        def stream(self, *_args, **_kwargs):
            raise RuntimeError("Injected graph failure")

        def invoke(self, *_args, **_kwargs):
            raise RuntimeError("Injected graph failure")

    assert worker.process_one(pg_app, UnavailableGraph())
    assert status(owner, failed_path)["status"] == "queued"
    assert worker.process_one(pg_app, UnavailableGraph())
    failed = status(owner, failed_path)
    assert failed["status"] == "failed" and failed["error_code"] == "TURN_EXECUTION_FAILED"
    retry_path, retry_id = submit(owner, path, "转人工")
    execute(pg_app)
    assert status(owner, retry_path)["status"] == "completed"
    with Session(pg_app.extensions["db_engine"]) as db:
        assert db.scalar(select(Ticket.id).where(Ticket.source_turn_id == failed_id)) is None
        assert db.scalar(select(Ticket.id).where(Ticket.source_turn_id == retry_id)) is not None


def test_postgres_vector_hit_beyond_2000_chunks(pg_app, monkeypatch):
    from app import rag
    from app.db import get_db
    from app.models import ArticleVersion, KbChunk

    vector = [1.0] + [0.0] * (rag.EMBEDDING_DIM - 1)
    monkeypatch.setitem(pg_app.config, "RAG_ENABLED", True)
    monkeypatch.setattr(rag, "embed_query", lambda _: vector)
    monkeypatch.setattr(rag, "rerank", lambda q, docs: [float("target2050" in d) for d in docs])
    with pg_app.app_context():
        db = get_db()
        version = db.scalar(select(ArticleVersion.id).where(*rag.current_versions(datetime.now(UTC))))
        db.add_all(KbChunk(version_id=version, chunk_no=n+5000, body="target2050" if n == 2050 else "noise",
                           embedding=vector if n == 2050 else None) for n in range(1, 2051))
        db.flush()
        items, meta = rag.retrieve_knowledge("unrelated", log=False)
        assert meta["mode"] == "hybrid" and items[0]["body"] == "target2050"
        db.rollback()


def test_postgres_direct_handoff_excludes_late_write(pg_app):
    owner = signed_in(pg_app, "customer1")
    path = conversation(owner)
    _, turn_id = submit(owner, path, "请查订单")
    engine = pg_app.extensions["db_engine"]
    lease = worker.claim_one(engine)
    assert lease.turn_id == turn_id
    body = {"client_message_id": str(uuid4())}
    first = change(owner, "POST", path+"/handoff", body)
    assert first.status_code == 200
    assert change(owner, "POST", path+"/handoff", body).json == first.json
    assert not worker.finalize(engine, lease, answer={})
    assert len(owner.get("/api/v1"+path+"/tickets").json["items"]) == 1


def test_postgres_timed_out_cancel_is_rolled_back(pg_app, monkeypatch):
    from dataclasses import replace
    from app import tools
    from app.models import Order, ToolCall

    owner = signed_in(pg_app, "customer1")
    path = conversation(owner)
    submit(owner, path, "帮我取消 ORD002")
    execute(pg_app)
    assert timeline(owner, path)[-1]["payload"]["confirmation"]["expected"] == "确认取消"
    spec = tools.TOOLS["cancel_order"]
    clock = tools.monotonic

    def slow(*args):
        value = spec.handler(*args)
        monkeypatch.setattr(tools, "monotonic", lambda: clock() + 100)
        return value

    monkeypatch.setitem(tools.TOOLS, "cancel_order", replace(spec, handler=slow))
    _, tid = submit(owner, path, "确认取消")
    execute(pg_app)
    assert "超时" in timeline(owner, path)[-1]["text"]
    with Session(pg_app.extensions["db_engine"]) as db:
        assert db.scalar(select(Order.status).where(Order.order_no == "ORD002")) == "processing"
        assert db.scalar(select(ToolCall.status).where(ToolCall.turn_id == tid,
                                                       ToolCall.tool_name == "cancel_order")) == "timeout"
