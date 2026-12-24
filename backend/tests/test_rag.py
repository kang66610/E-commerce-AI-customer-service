from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import rag
from app.models import Article, ArticleVersion, KbChunk, KbRetrievalLog, User
from test_foundation import change, chat_turn, client, login


@pytest.fixture
def rag_client(tmp_path):
    import app

    from app.db import Base

    application = app.create_app({
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'rag.db').as_posix()}",
        "SECRET_KEY": "rag-test-key",
        "TESTING": True,
        "DEMO_PASSWORD": "DemoShop!2026",
        "CHAT_MODEL": None,
        "CHAT_MODEL_API_KEY": None,
        "RAG_ENABLED": True,
        "RAG_QUERY_REWRITE": False,
        "RAG_EMBEDDING_MODEL_DIR": str(tmp_path / "embedding"),
        "RAG_RERANKER_MODEL_DIR": str(tmp_path / "reranker"),
        "RAG_MIN_RERANK_SCORE": 0.2,
        "RAG_MIN_VECTOR_SCORE": 0.1,
    })
    engine = application.extensions["db_engine"]
    Base.metadata.create_all(engine)
    runner = application.test_cli_runner()
    for _ in range(2):
        assert runner.invoke(args=["seed-demo"]).exit_code == 0
    with application.test_client() as test_client:
        yield test_client
    engine.dispose()


def vector_for(key):
    vector = [0.0] * 1024
    vector[0 if key == "return-policy" else 1] = 1.0
    return vector


def install_vectors(client):
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        rows = db.execute(select(KbChunk, Article.article_key)
                          .join(ArticleVersion, ArticleVersion.id == KbChunk.version_id)
                          .join(Article, Article.id == ArticleVersion.article_id)).all()
        for chunk, key in rows:
            chunk.embedding = vector_for(key)


def fake_rerank(_query, documents):
    return [0.9 if "退货" in document else 0.1 for document in documents]


def test_chunking_bm25_and_rrf_helpers():
    body = ("# 配送说明\n" + "商品发货后 48 小时内送达。" * 60
            + "\n\n## 运费\n" + "满 99 元包邮，偏远地区除外。" * 30)
    chunks = rag.chunk_text(body)
    assert len(chunks) >= 3
    assert {chunk["heading"] for chunk in chunks} >= {"配送说明", "运费"}
    bm25 = rag.BM25(["退货政策 说明", "优惠活动 说明"])
    scores = bm25.scores("退货")
    assert scores[0] > scores[1]
    fused = rag.reciprocal_rank_fusion([["a", "b"], ["b", "a"]])
    assert fused["a"] > 0 and fused["b"] > 0


def test_hybrid_pipeline_fuses_bm25_vector_and_rerank(rag_client, monkeypatch):
    install_vectors(rag_client)
    monkeypatch.setattr(rag, "embed_query", lambda text: vector_for("return-policy"))
    monkeypatch.setattr(rag, "rerank", fake_rerank)
    with rag_client.application.app_context():
        items, meta = rag.retrieve_knowledge("售后怎么处理", ["return"], "", debug=True)
    assert meta["mode"] == "hybrid"
    assert meta["candidates"]["bm25"] and meta["candidates"]["vector"]
    assert meta["candidates"]["rrf"] and meta["candidates"]["rerank"]
    assert items[0]["article_key"] == "return-policy"
    assert items[0]["scores"]["rerank"] >= 0.2
    keys = {row["article_key"] for row in meta["candidates"]["bm25"] + meta["candidates"]["vector"]}
    assert "winter-offer" not in keys
    engine = rag_client.application.extensions["db_engine"]
    with Session(engine) as db:
        log = db.scalar(select(KbRetrievalLog).order_by(KbRetrievalLog.created_at.desc()))
        assert log.mode == "hybrid" and log.hit is True and log.decision == "answered"


def test_chat_faq_uses_hybrid_retrieval_and_trace(rag_client, monkeypatch):
    install_vectors(rag_client)
    monkeypatch.setattr(rag, "embed_query", lambda text: vector_for("return-policy"))
    monkeypatch.setattr(rag, "rerank", fake_rerank)
    login(rag_client, "customer1")
    chat = change(rag_client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(rag_client, chat, "售后怎么处理")
    assert "退货" in answer["text"]
    trace = answer["payload"]["trace"]
    assert trace["retrieval"]["mode"] == "hybrid"
    assert trace["retrieval"]["decision"] == "answered"
    assert answer["payload"]["citations"]


def test_admin_upload_preview_and_chunk_listing(client):
    login(client, "admin")
    token = client.get("/api/v1/auth/csrf").json["csrf_token"]
    headers = {"X-CSRF-Token": token}
    body = "# 手表售后\n签收后 7 天内可申请退货。\n\n## 运费\n质量问题由商家承担。".encode()
    uploaded = client.post("/api/v1/admin/kb/documents", data={
        "topic": "return", "category": "手表", "files": (BytesIO(body), "watch-return.md"),
    }, headers=headers, content_type="multipart/form-data")
    assert uploaded.status_code == 200, uploaded.json
    item = uploaded.json["items"][0]
    assert item["chunks"] >= 1 and item["article"]["article_key"].startswith("doc-")
    chunks = client.get(f"/api/v1/admin/kb/articles/{item['article']['id']}/versions/{item['version_id']}/chunks")
    assert chunks.status_code == 200 and chunks.json["items"]
    assert chunks.json["items"][0]["embedded"] is False
    preview = client.post("/api/v1/admin/kb/preview", data={"files": (BytesIO(body), "watch-return.md")},
                          headers=headers, content_type="multipart/form-data")
    assert preview.status_code == 200 and preview.json["items"][0]["chunks"] >= 1


def test_search_debug_insights_and_stale_reminders(rag_client, monkeypatch):
    install_vectors(rag_client)
    monkeypatch.setattr(rag, "embed_query", lambda text: vector_for("return-policy"))
    monkeypatch.setattr(rag, "rerank", fake_rerank)
    login(rag_client, "admin")
    engine = rag_client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        editor = db.scalar(select(User.id).where(User.login_name == "admin"))
        old = Article(article_key="old-policy", topic="return")
        db.add(old)
        db.flush()
        old_at = datetime.now(UTC) - timedelta(days=400)
        db.add(ArticleVersion(article_id=old.id, version_no=1, title="旧退货规则", body="旧规则已停用，请联系人工。",
                              aliases_json=[], scope_json={}, status="published", editor_id=editor,
                              published_at=old_at, effective_from=old_at))
    debug = rag_client.get("/api/v1/admin/kb/search-debug?q=售后怎么处理&topic=return")
    assert debug.status_code == 200, debug.json
    assert debug.json["meta"]["mode"] == "hybrid"
    assert debug.json["meta"]["candidates"]["rerank"]
    with rag_client.application.app_context():
        rag.retrieve_knowledge("量子纠缠", ["account"], "")
    insights = rag_client.get("/api/v1/admin/kb/insights")
    assert insights.status_code == 200, insights.json
    data = insights.json
    assert data["queries"] >= 1 and 0 <= data["hit_rate"] <= 1
    assert any(item["query"].startswith("量子纠缠") for item in data["misses"])
    assert any(item["article_key"] == "old-policy" for item in data["stale"])
    assert data["chunks"]["total"] >= 1


def test_corrupt_documents_are_reported_per_file_and_do_not_fail_the_batch(client):
    login(client, "admin")
    headers = {"X-CSRF-Token": client.get("/api/v1/auth/csrf").json["csrf_token"]}
    good = "# 配送说明\n周末正常配送，具体时段以网点为准。".encode()
    broken = [("broken.pdf", b"%PDF-1.4 truncated stream"), ("broken.docx", b"not a zip package")]

    def files():
        return [(BytesIO(good), "delivery.md")] + [(BytesIO(data), name) for name, data in broken]

    preview = client.post("/api/v1/admin/kb/preview", data={"files": files()}, headers=headers,
                          content_type="multipart/form-data")
    assert preview.status_code == 200, preview.json
    assert [item["file"] for item in preview.json["items"]] == ["delivery.md"]
    assert sorted(item["file"] for item in preview.json["errors"]) == ["broken.docx", "broken.pdf"]

    uploaded = client.post("/api/v1/admin/kb/documents", data={"topic": "general", "files": files()},
                           headers=headers, content_type="multipart/form-data")
    assert uploaded.status_code == 200, uploaded.json
    assert [item["title"] for item in uploaded.json["items"]] == ["delivery"]
    assert sorted(item["file"] for item in uploaded.json["errors"]) == ["broken.docx", "broken.pdf"]


def test_chunk_outside_first_2000_is_searchable(rag_client, monkeypatch):
    from app.db import get_db
    from app.models import KbChunk
    monkeypatch.setattr(rag, "embed_query", lambda _: None)
    monkeypatch.setattr(rag, "rerank", lambda q, docs: [float("needle2050" in d) for d in docs])
    with rag_client.application.app_context():
        db = get_db()
        version = db.scalar(select(KbChunk.version_id).join(ArticleVersion).join(Article)
                            .where(Article.article_key == "return-policy", ArticleVersion.status == "published"))
        db.add_all(KbChunk(version_id=version, chunk_no=i+5000, body="needle2050" if i == 2050 else "noise")
                   for i in range(1, 2051))
        db.flush()
        items, _ = rag.retrieve_knowledge("needle2050", ["return"], log=False)
        assert items and "needle2050" in items[0]["body"]
