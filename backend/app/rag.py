"""Hybrid retrieval over versioned knowledge chunks: BM25 + pgvector, RRF, rerank."""

from collections import Counter, defaultdict
from datetime import UTC, datetime
import logging
import math
import re
from time import monotonic
from uuid import UUID

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, defer

from .db import get_db
from .privacy import redact
from .tracing import measured, span
from .embeddings import EMBEDDING_DIM, embed_query, embed_texts, rerank, status as embedding_status
from .models import Article, ArticleVersion, KbChunk, KbRetrievalLog

LOGGER = logging.getLogger(__name__)
CHUNK_SIZE = 600
CHUNK_OVERLAP = 80
HEADING = re.compile(r"^(#{1,6}\s+.+|第[一二三四五六七八九十百]+[章节条].*|[一二三四五六七八九十]+、.+|\d+(?:\.\d+)*[、.\s].+|[^。！？!?]{2,30}[：:])$")


def config(key, default=None):
    try:
        return current_app.config.get(key, default)
    except RuntimeError:
        return default


def current_versions(moment):
    return (
        ArticleVersion.status == "published",
        ArticleVersion.effective_from <= moment,
        or_(ArticleVersion.effective_to.is_(None), ArticleVersion.effective_to > moment),
    )


def chunk_text(body, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Split a document into heading-aware overlapping chunks."""
    text = (body or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    blocks, heading = [], None
    for block in re.split(r"\n{2,}", text):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        if lines and len(lines[0]) <= 40 and HEADING.match(lines[0]):
            heading = lines[0].lstrip("#").strip()
            lines = lines[1:]
        if lines:
            blocks.append((heading, "\n".join(lines)))
    if not blocks:
        blocks = [(None, text)]
    chunks = []
    current, current_heading, length = [], None, 0

    def flush():
        nonlocal current, current_heading, length
        if not current:
            return
        content = "\n".join(current).strip()
        if content:
            chunks.append({"chunk_no": len(chunks) + 1, "heading": current_heading, "body": content,
                           "token_count": len(content)})
        if len(content) > overlap:
            tail = content[-overlap:]
            current, length = [tail], len(tail)
        else:
            current, length = [], 0

    for block_heading, block in blocks:
        pieces = [block[index:index + size] for index in range(0, len(block), size)] if len(block) > size else [block]
        for piece in pieces:
            if current_heading is None:
                current_heading = block_heading
            if current and length + len(piece) > size:
                flush()
                current_heading = block_heading
            current.append(piece)
            length += len(piece)
    if current:
        content = "\n".join(current).strip()
        if content and (not chunks or chunks[-1]["body"] != content):
            chunks.append({"chunk_no": len(chunks) + 1, "heading": current_heading, "body": content,
                           "token_count": len(content)})
    return chunks


def sync_chunks(db, article, version, with_embeddings=True):
    """Rebuild chunks for a version. Embeddings are best-effort."""
    db.query(KbChunk).filter(KbChunk.version_id == version.id).delete(synchronize_session=False)
    rows = [KbChunk(version_id=version.id, chunk_no=item["chunk_no"], heading=item["heading"],
                    body=item["body"], token_count=item["token_count"]) for item in chunk_text(version.body)]
    if with_embeddings and rows and config("RAG_ENABLED", True):
        texts = [f"{version.title}\n{row.heading or ''}\n{row.body}" for row in rows]
        vectors = embed_texts(texts)
        if vectors:
            for row, vector in zip(rows, vectors):
                if len(vector) == EMBEDDING_DIM:
                    row.embedding = vector
    db.add_all(rows)
    db.flush()
    return rows


def tokenize(text):
    value = (text or "").casefold()
    ascii_tokens = re.findall(r"[a-z0-9][a-z0-9._-]*", value)
    cjk = re.sub(r"[^\u4e00-\u9fff]+", "", value)
    grams = [cjk[index:index + 2] for index in range(max(0, len(cjk) - 1))] if len(cjk) > 1 else []
    singles = [cjk] if len(cjk) == 1 else []
    return ascii_tokens + grams + singles


class BM25:
    def __init__(self, documents, k1=1.5, b=0.75):
        self.documents = [tokenize(document) for document in documents]
        self.k1, self.b = k1, b
        self.lengths = [len(tokens) for tokens in self.documents]
        self.average = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        frequency = Counter()
        for tokens in self.documents:
            frequency.update(set(tokens))
        total = len(self.documents)
        self.idf = {term: math.log(1 + (total - count + 0.5) / (count + 0.5))
                    for term, count in frequency.items()}

    def scores(self, query):
        terms = tokenize(query)
        results = []
        for tokens, length in zip(self.documents, self.lengths):
            counts = Counter(tokens)
            score = 0.0
            for term in terms:
                if term not in counts:
                    continue
                denominator = counts[term] + self.k1 * (1 - self.b + self.b * (length / (self.average or 1)))
                score += self.idf.get(term, 0.0) * counts[term] * (self.k1 + 1) / (denominator or 1)
            results.append(score)
        return results


def reciprocal_rank_fusion(lists, k=60):
    scores = defaultdict(float)
    for ranking in lists:
        for rank, key in enumerate(ranking, start=1):
            scores[key] += 1.0 / (k + rank)
    return scores


REWRITE_TERMS = ("退货", "换货", "售后", "优惠", "配送", "物流", "发票", "保修", "会员", "积分", "退款")
FOLLOWUP = re.compile(r"^(?:那(?:么)?|它|这个|那个|这种|这样|这项|这条|之前那个)|(?:呢|怎么办|多久|谁出|谁付)$")


def rewrite_context(question, recent):
    text = re.sub(r"[\s？?。！!，,]", "", question)
    if not text or not recent:
        return ""
    # An explicit topic wins even when the sentence begins with a discourse marker like 那.
    if any(term in text for term in REWRITE_TERMS) or re.search(r"(?:运费|邮费).*(?:谁承担|谁出|谁付|多少)", text):
        return ""
    if not FOLLOWUP.search(text) and not re.fullmatch(r"(?:几天|多久|多少钱|怎么弄|怎么退|谁承担|运费|邮费)", text):
        return ""
    if len(text) > 12 or re.search(r"[A-Za-z0-9]{3,}", text):
        return ""
    for row in reversed(recent[-4:]):
        if row.get("role") not in ("customer", "user"):
            continue
        previous = row.get("text") or ""
        terms = [word for word in REWRITE_TERMS if word in previous]
        if any(word in text for word in ("运费", "邮费", "寄回")):
            terms = [word for word in terms if word in ("退货", "换货", "售后", "配送")]
        return terms[0] if len(terms) == 1 else ""
    return ""


def rewrite_query(question, recent=None):
    history = rewrite_context(question, recent)
    return _rewrite_followup(question, history) if history else question


@measured("rewrite")
def _rewrite_followup(question, history):
    model = config("CHAT_MODEL")
    key = config("CHAT_MODEL_API_KEY")
    if not model or not key or not config("RAG_QUERY_REWRITE", True):
        return question
    try:
        from langchain_openai import ChatOpenAI

        from .model_options import chat_options

        chain = ChatOpenAI(**chat_options(current_app.config, "CHAT_MODEL", timeout=4, max_tokens=80))
        message = chain.invoke([
            ("system", "仅用上一轮相关主题补全当前问题的指代，保留原问题的限制条件。禁止回答问题，"
                       "禁止拼接无关旧话题或编造事实。只输出一条检索问句，不得输出空串、查询：等前缀或解释。"
                       "无法确定时原样返回当前问题。"),
            ("human", f"上一轮相关主题：\n{history}\n\n当前问题：{redact(question)[:500]}"),
        ])
        content = getattr(message, "content", "")
        rewritten = content.strip().strip('“”"') if isinstance(content, str) else ""
        if (not rewritten or len(rewritten) > 60 or history not in rewritten
                or re.search(r"[：:\n]|^(?:答案|答复|查询)|(?:应该|应当|根据规定|由商家|由顾客)", rewritten)
                or any(t in rewritten and t not in question and t != history for t in REWRITE_TERMS)
                or any(t in question and t not in rewritten for t in ("运费", "邮费", "多久", "几天", "多少"))):
            return question
        return redact(rewritten)
    except Exception as error:  # noqa: BLE001 - rewrite is optional
        LOGGER.warning("RAG query rewrite unavailable (%s)", type(error).__name__)
        return question


@measured("candidates")
def _candidate_rows(moment, topics, category):
    query = (select(Article, ArticleVersion, KbChunk)
             .join(ArticleVersion, ArticleVersion.article_id == Article.id)
             .join(KbChunk, KbChunk.version_id == ArticleVersion.id)
             .where(*current_versions(moment)))
    scope = ArticleVersion.scope_json["category"].as_string()
    if category:
        query = query.where(or_(scope.is_(None), scope == category))
    if topics:
        query = query.where(Article.topic.in_(topics))
    # Score every eligible chunk without loading full documents or vectors.
    return list(get_db().execute(query.options(defer(KbChunk.embedding), defer(ArticleVersion.body))))


@measured("vector")
def _vector_ranking(query_text, moment, topics, category, limit, chunk_ids):
    with span("embedding"):
        vector = embed_query(query_text)
    if vector is None:
        return {}, 0
    started = monotonic()
    db = get_db()
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import Float, cast

        from pgvector.sqlalchemy import Vector

        distance = KbChunk.embedding.op("<=>", return_type=Float())(cast(vector, Vector(EMBEDDING_DIM)))
        query = (select(KbChunk.id, distance.label("distance"))
                 .join(ArticleVersion, ArticleVersion.id == KbChunk.version_id)
                 .join(Article, Article.id == ArticleVersion.article_id)
                 .where(*current_versions(moment), KbChunk.embedding.is_not(None)))
        scope = ArticleVersion.scope_json["category"].as_string()
        if category:
            query = query.where(or_(scope.is_(None), scope == category))
        if topics:
            query = query.where(Article.topic.in_(topics))
        rows = db.execute(query.order_by(distance).limit(limit)).all()
        ranking = [(row.id, 1 - float(row.distance)) for row in rows]
    else:
        rows = db.execute(select(KbChunk.id, KbChunk.embedding).where(
            KbChunk.id.in_(chunk_ids), KbChunk.embedding.is_not(None))).all()
        scored = []
        for row_id, stored in rows:
            if not stored:
                continue
            similarity = sum(a * b for a, b in zip(vector, stored))
            scored.append((row_id, similarity))
        ranking = sorted(scored, key=lambda item: -item[1])[:limit]
    return {row_id: score for row_id, score in ranking}, round((monotonic() - started) * 1000)


def _log_retrieval(**fields):
    if not config("RAG_LOG_ENABLED", True):
        return
    try:
        engine = get_db().get_bind()
        with Session(engine) as audit, audit.begin():
            audit.add(KbRetrievalLog(**fields))
    except Exception as error:  # noqa: BLE001 - logging must not break answers
        LOGGER.warning("RAG retrieval log skipped (%s)", type(error).__name__)


def _legacy_retrieval(question, topics, category, moment, started, turn_id, debug, log):
    from .knowledge import retrieve_faq

    legacy = retrieve_faq(question, topics, category, moment)
    meta = {"rewritten_query": redact(question), "filters": {"topics": topics, "category": category},
            "mode": "legacy", "hit": bool(legacy), "decision": "answered" if legacy else "no_evidence",
            "timings": {"total_ms": round((monotonic() - started) * 1000)},
            "candidates": {"bm25": [], "vector": [], "rrf": [], "rerank": []}}
    items = [{**row, "score": 0.0, "scores": {}} for row in legacy]
    if log:
        _log_retrieval(turn_id=turn_id, query=redact(question)[:2000], rewritten_query=None,
                       topic=topics[0] if topics else None, category=category or None, mode="legacy",
                       hit=meta["hit"], evidence_count=len(items), top_score=None, rerank_score=None,
                       decision=meta["decision"], latency_ms=meta["timings"]["total_ms"], bm25_ms=0,
                       vector_ms=0, rerank_ms=0, article_keys_json=[item["article_key"] for item in items],
                       source="debug" if debug else "chat")
    return items, meta


# Expand only explicit intents. Unrelated questions with shared keywords must still be rejected.
EXPANSIONS = (
    ("return", r"(?:七天|7天|无理由|退货).{0,8}(?:从哪天|怎么算|从什么时间|从什么时候|几天内|多久内)", "签收后几天内可以申请退货？"),
    ("return", r"(?:退货|寄回).{0,8}(?:准备|材料|带什么|包装|配件)", "签收后如何申请退货？需要准备哪些材料和包装？"),
    ("return", r"(?:怎么|如何|怎样)(?:申请)?退(?:回去|回|货|掉)", "签收后如何申请退货？"),
    ("promotion", r"^(?:那|那么)?(?:会员)?积分(?:呢|怎么用|如何使用)[？?]?$", "会员积分和满减如何使用？"),
    ("promotion", r"^(?:那么?|请问|另外)?(?:最近|当前|现在|目前)?的?(?:会员)?(?:有优惠吗|优惠|优惠活动|满减活动)(?:呢|有哪些|是什么)?$", "当前会员有哪些优惠和满减活动？"),
    ("promotion", r"(?:有(?:什么|哪些)优惠|最近有什么活动|有什么折扣|有什么满减|优惠活动有哪些)", "当前会员有哪些优惠和满减活动？"),
    ("account", r"(?:订单.{0,6}(?:找不到|不见了|看不到)|(?:找不到|看不到).{0,5}订单)", "为什么没有看到我的订单？"),
)


def focus_query(question, topics):
    if re.search(r"退款|运费|换货|保修|发票|叠加|过期|兑换|例外|不支持|定制|拆封|生鲜|激活|质量", question):
        return None
    for topic, pattern, canonical in EXPANSIONS:
        if topics and topics != [topic]:
            continue
        for clause in re.split(r"[，,。！？?；;\n]", question):
            if re.search(pattern, clause):
                return canonical
    return None


@measured("retrieval")
def retrieve_knowledge(question, topics=None, category="", recent=None, turn_id=None, debug=False,
                       log=True, moment=None, *, remote_rewrite=True):
    """Return ranked evidence plus pipeline metadata. Falls back to lexical retrieval."""
    started = monotonic()
    moment = moment or datetime.now(UTC)
    topics = [topic for topic in (topics or []) if topic]
    category = (category or "").strip()
    if (topics == ["delivery"] and re.search("运费|邮费", question)
            and rewrite_context(question, recent) in {"退货", "换货", "售后"}):
        topics = ["return"]
    if not config("RAG_ENABLED", True):
        return _legacy_retrieval(question, topics, category, moment, started, turn_id, debug, log)
    focused = focus_query(question, topics)
    rewritten = focused or (rewrite_query(question, recent) if remote_rewrite else question)
    rows = _candidate_rows(moment, topics, category)
    if not rows:
        return _legacy_retrieval(question, topics, category, moment, started, turn_id, debug, log)

    meta = {"rewritten_query": redact(rewritten), "filters": {"topics": topics, "category": category},
            "mode": "lexical", "hit": False, "decision": "no_evidence", "timings": {},
            "candidates": {"bm25": [], "vector": [], "rrf": [], "rerank": []}}
    chunk_ids = [chunk.id for _, _, chunk in rows]
    lookup = {chunk.id: (article, version, chunk) for article, version, chunk in rows}
    documents = [f"{version.title}\n{' '.join(version.aliases_json or [])}\n{chunk.heading or ''}\n{chunk.body}"
                 for _, version, chunk in rows]
    bm25_started = monotonic()
    with span("bm25"):
        bm25_scores = BM25(documents).scores(rewritten)
    bm25_ms = round((monotonic() - bm25_started) * 1000)
    bm25_rank = sorted(zip(chunk_ids, bm25_scores), key=lambda item: -item[1])
    bm25_top = [(row_id, score) for row_id, score in bm25_rank[:config("RAG_TOP_K", 20)] if score > 0]

    vector_scores, vector_ms = _vector_ranking(rewritten, moment, topics, category,
                                               config("RAG_TOP_K", 20), chunk_ids)
    # Concurrent publication can change the eligible set between statements.
    vector_scores = {key: value for key, value in vector_scores.items() if key in lookup}
    vector_top = sorted(vector_scores.items(), key=lambda item: -item[1])

    fused = reciprocal_rank_fusion([[row_id for row_id, _ in bm25_top],
                                    [row_id for row_id, _ in vector_top]], config("RAG_RRF_K", 60))
    fused_top = sorted(fused.items(), key=lambda item: -item[1])[:config("RAG_TOP_K", 20)]
    mode = "hybrid" if vector_top else "lexical"

    rerank_started = monotonic()
    shortlist = fused_top[:config("RAG_RERANK_TOP_N", 10)]
    with span("rerank"):
        passages = []
        for row_id, _ in shortlist:
            _, version, chunk = lookup[row_id]
            aliases = " ".join(version.aliases_json or [])
            passages.append(f"{version.title} {aliases}\n{chunk.body[:1200]}")
        rerank_scores = rerank(rewritten, passages) if passages else None
    rerank_ms = round((monotonic() - rerank_started) * 1000)
    scored = []
    if rerank_scores:
        for (row_id, rrf_score), score in zip(shortlist, rerank_scores):
            scored.append((row_id, float(score), rrf_score))
        scored.sort(key=lambda item: -item[1])
        accepted = [item for item in scored if item[1] >= config("RAG_MIN_RERANK_SCORE", 0.25)]
    else:
        scored = [(row_id, score, score) for row_id, score in fused_top]
        threshold = config("RAG_MIN_VECTOR_SCORE", 0.3)
        accepted = [(row_id, score, score) for row_id, score in fused_top if
                    (vector_scores.get(row_id, 0) >= threshold or any(row_id == key for key, _ in bm25_top))]

    items, seen = [], set()
    for row_id, score, rrf_score in accepted:
        if len(items) == 3:
            break
        article, version, chunk = lookup[row_id]
        if article.article_key in seen:
            continue
        seen.add(article.article_key)
        items.append({
            "article_key": article.article_key, "title": version.title, "version_no": version.version_no,
            "version_id": str(version.id), "effective_from": version.effective_from.isoformat() if version.effective_from else None,
            "category": version.scope_json.get("category"), "topic": article.topic, "heading": chunk.heading,
            "body": chunk.body, "score": round(score, 4),
            "scores": {"bm25": round(dict(bm25_top).get(row_id, 0.0), 4),
                       "vector": round(vector_scores.get(row_id, 0.0), 4), "rrf": round(rrf_score, 6),
                       "rerank": round(score, 4) if rerank_scores else None},
        })
    meta.update({
        "diagnostics": {
            "reason": "answered" if items else ("below_threshold" if shortlist else "no_candidates"),
            "candidates": len(fused_top), "reranked": bool(rerank_scores),
            "best_article": lookup[scored[0][0]][0].article_key if scored else None,
            "best_score": round(scored[0][1], 5) if rerank_scores and scored else None,
            "threshold": config("RAG_MIN_RERANK_SCORE", 0.25) if rerank_scores else None,
        },
        "focused": bool(focused), "mode": mode, "hit": bool(items), "decision": "answered" if items else "no_evidence",
        "timings": {"bm25_ms": bm25_ms, "vector_ms": vector_ms, "rerank_ms": rerank_ms,
                    "total_ms": round((monotonic() - started) * 1000)},
    })
    if debug:
        def brief(rows):
            return [{"article_key": lookup[row_id][0].article_key, "title": lookup[row_id][1].title,
                     "heading": lookup[row_id][2].heading, "body": lookup[row_id][2].body[:220],
                     "version_no": lookup[row_id][1].version_no, "score": round(score, 4)}
                    for row_id, score in rows]
        meta["candidates"] = {
            "bm25": brief(bm25_top[:10]), "vector": brief(vector_top[:10]),
            "rrf": brief([(row_id, score) for row_id, score in fused_top[:10]]),
            "rerank": brief([(row_id, score) for row_id, score, _ in scored[:10]]),
        }
    if log:
        _log_retrieval(turn_id=turn_id, query=redact(question)[:2000], rewritten_query=redact(rewritten)[:2000],
                       topic=topics[0] if topics else None, category=category or None, mode=mode,
                       hit=bool(items), evidence_count=len(items),
                       top_score=items[0]["score"] if items else None,
                       rerank_score=items[0]["scores"].get("rerank") if items else None,
                       decision=meta["decision"], latency_ms=meta["timings"]["total_ms"], bm25_ms=bm25_ms,
                       vector_ms=vector_ms, rerank_ms=rerank_ms,
                       article_keys_json=[item["article_key"] for item in items],
                       source="debug" if debug else "chat")
    return items, meta


def rag_status():
    return embedding_status()


@click.command("reindex-kb")
@with_appcontext
def reindex_kb():
    """Rebuild chunks and embeddings for every current published version."""
    db = get_db()
    rows = db.execute(select(Article, ArticleVersion).join(ArticleVersion)
                      .where(*current_versions(datetime.now(UTC)))).all()
    total = 0
    for article, version in rows:
        total += len(sync_chunks(db, article, version))
    db.commit()
    click.echo(f"Reindexed {total} chunks for {len(rows)} published versions.")
