from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
from typing import Annotated, Literal

from flask import Blueprint, abort, current_app, g, request
from pydantic import Field
from sqlalchemy import func, or_, select

from .auth import require_roles
from .db import get_db
from .documents import MAX_DOCUMENT_BYTES, extract_text
from .http import Input, filter_value, matching_text, page, read_input, search_pattern, validate_input
from .models import Article, ArticleVersion, KbChunk, KbRetrievalLog
from .orders import date_json
from .rag import chunk_text, rag_status, retrieve_knowledge, sync_chunks


knowledge_admin = Blueprint("knowledge_admin", __name__, url_prefix="/api/v1/admin/kb")
TOPICS = {"return", "promotion", "delivery", "account", "general"}
Topic = Literal["return", "promotion", "delivery", "account", "general"]


class ArticleInput(Input):
    article_key: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")]
    topic: Topic


class ReturnRule(Input):
    eligible_order_statuses: Annotated[list[Literal["delivered"]], Field(min_length=1, max_length=1)]
    window_hours_after_delivery: Annotated[int, Field(ge=1, le=8760, strict=True)]


class VersionInput(Input):
    title: Annotated[str, Field(min_length=1, max_length=160)]
    body: Annotated[str, Field(min_length=1, max_length=50000)]
    aliases: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=20)
    category: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    return_rule: ReturnRule | None = None


def current_version_conditions(moment):
    return (
        ArticleVersion.status == "published",
        ArticleVersion.effective_from <= moment,
        or_(ArticleVersion.effective_to.is_(None), ArticleVersion.effective_to > moment),
    )


def return_policy(moment, category):
    base = select(Article, ArticleVersion).join(ArticleVersion).where(
        Article.topic == "return", ArticleVersion.return_rule_json.is_not(None), *current_version_conditions(moment))
    if category:
        matches = get_db().execute(base.where(ArticleVersion.scope_json["category"].as_string() == category).limit(2)).all()
        if matches:
            # Conflicting policies require manual review.
            return matches[0] if len(matches) == 1 else None
    return get_db().execute(base.where(Article.article_key == "return-policy")).one_or_none()


def evidence_reference(article, version):
    return {"article_key": article.article_key, "title": version.title, "version_no": version.version_no,
            "version_id": str(version.id), "effective_from": date_json(version.effective_from),
            "category": version.scope_json.get("category")}


GENERAL_TOPICS = {
    "promotion": {"优惠", "优惠政策", "折扣", "活动", "满减", "积分", "促销", "会员优惠", "会员积分"},
    "delivery": {"配送规则", "配送政策", "发货规则", "物流", "查物流", "在哪查物流", "哪里查物流"},
    "return": {"退货", "退货政策", "售后", "售后政策", "申请退货"},
    "account": {"账号", "登录", "看我的订单", "查看订单", "看订单"},
}
GENERIC_PREFIX = re.compile(r"^(?:(?:请问|帮我|看看|看下|问一下|最近|现在|当前|店铺|商城|有什么|有哪些|有没有|想了解|如何|怎么))+")
GENERIC_SUFFIX = re.compile(r"(?:是什么|有哪些|怎么用|如何使用|吗|呢)+$")


def normalized(value):
    return re.sub(r"[\W_]+", "", value).casefold()


def retrieve_faq(question, topics, category, moment=None):
    clauses = [normalized(part) for part in re.split(r"[，。！？、；,!?.;\n]|顺便|同时|另外|以及", question)]
    clauses = [part for part in clauses if part]
    if not clauses:
        return []
    query = (select(Article, ArticleVersion).join(ArticleVersion)
             .where(*current_version_conditions(moment or datetime.now(UTC))).order_by(Article.article_key))
    if category:
        scope = ArticleVersion.scope_json["category"].as_string()
        query = query.where(or_(scope.is_(None), scope == category))
    if topics:
        query = query.where(Article.topic.in_(topics))
    best = {}
    for article, version in get_db().execute(query.execution_options(yield_per=100)):
        title = normalized(version.title)
        aliases = [normalized(alias) for alias in version.aliases_json]
        body = normalized(version.body)
        score = 0
        generic = GENERAL_TOPICS.get(article.topic, set())
        for clause in clauses:
            key = GENERIC_SUFFIX.sub("", GENERIC_PREFIX.sub("", clause))
            if category:
                key = key.removeprefix(category).removesuffix(category)
            if key in generic:
                score = max(score, 20 + (10 if key in title or key in aliases else 0))
            if len(key) >= 4:
                if key in title or key in aliases:
                    score = max(score, 100 + len(key))
                elif key in body:
                    score = max(score, 55 + len(key))
            for phrase in [title, *aliases]:
                if len(phrase) >= 4 and phrase in clause:
                    score = max(score, 85 + len(phrase))
        if score == 0:
            continue
        if category and version.scope_json.get("category") == category:
            score += 15
        previous = best.get(article.topic)
        if previous is None or score > previous[0]:
            best[article.topic] = (score, article, version)
    return [{**evidence_reference(article, version), "body": version.body} for _, article, version in
            sorted(best.values(), key=lambda item: -item[0])[:3]]


def version_json(version):
    return {
        "id": str(version.id), "version_no": version.version_no, "title": version.title, "body": version.body,
        "aliases": version.aliases_json, "category": version.scope_json.get("category"),
        "return_rule": version.return_rule_json, "status": version.status,
        "effective_from": date_json(version.effective_from), "effective_to": date_json(version.effective_to),
        "published_at": date_json(version.published_at),
    }


def visible_faq():
    return find_faq(request.args.get("q", ""), filter_value("topic", TOPICS),
                    request.args.get("category", ""), request.args.get("cursor", ""))


def find_faq(term="", topic="", category="", cursor="", limit=20):
    dialect = get_db().get_bind().dialect.name
    expand_aliases = func.json_each if dialect == "sqlite" else func.json_array_elements_text
    aliases = expand_aliases(ArticleVersion.aliases_json).table_valued("value")
    match_alias = select(aliases.c.value).where(matching_text(term, aliases.c.value)).correlate(ArticleVersion).exists()
    query = (select(Article, ArticleVersion).join(ArticleVersion, ArticleVersion.article_id == Article.id)
             .where(*current_version_conditions(datetime.now(UTC)),
                    or_(matching_text(term, ArticleVersion.title, ArticleVersion.body), match_alias)))
    category = category.strip()[:64]
    if category:
        category_field = ArticleVersion.scope_json["category"].as_string()
        query = query.where(or_(category_field.is_(None), category_field == category))
    if topic:
        query = query.where(Article.topic == topic)
    if cursor:
        query = query.where(Article.article_key > cursor[:80])
    rows = get_db().execute(query.order_by(Article.article_key).limit(limit + 1)).all()
    return {"items": [
        {**evidence_reference(article, version), "topic": article.topic, "body": version.body}
        for article, version in rows[:limit]
    ], "next_cursor": rows[limit - 1][0].article_key if len(rows) > limit else None}


def article_json(article):
    return {"id": str(article.id), "article_key": article.article_key, "topic": article.topic}


def find_article(article_id, lock=False):
    query = select(Article).where(Article.id == article_id)
    article = get_db().scalar(query.with_for_update() if lock else query)
    if article is None:
        abort(404, description="未找到该知识条目。")
    return article


def find_version(article_id, version_id):
    version = get_db().scalar(select(ArticleVersion).where(
        ArticleVersion.article_id == article_id, ArticleVersion.id == version_id
    ))
    if version is None:
        abort(404, description="未找到该版本。")
    return version


def write_version(version, article, values):
    if article.article_key == "return-policy" and values.category:
        abort(400, description="整单退货政策适用于全店商品。")
    if values.return_rule is not None and (article.topic != "return" or (
            article.article_key != "return-policy" and not values.category)):
        abort(400, description="品类退货规则应填写适用品类，并保存在售后主题中。")
    version.title, version.body = values.title, values.body
    version.aliases_json = values.aliases
    version.scope_json = {"category": values.category} if values.category else {}
    version.return_rule_json = values.return_rule.model_dump() if values.return_rule else None
    version.editor_id = g.user.id


@knowledge_admin.before_request
@require_roles("admin")
def check_admin():
    pass


@knowledge_admin.get("/articles")
def articles():
    query = select(Article).where(or_(search_pattern(Article.article_key, Article.topic), select(ArticleVersion.id)
                                     .where(ArticleVersion.article_id == Article.id, search_pattern(ArticleVersion.title)).exists()))
    topic = filter_value("topic", TOPICS)
    if topic:
        query = query.where(Article.topic == topic)
    rows, cursor = page(query, Article.article_key)
    items = []
    if rows:
        article_ids = [article.id for article in rows]
        latest_no = (select(ArticleVersion.article_id, func.max(ArticleVersion.version_no).label("version_no"))
                     .where(ArticleVersion.article_id.in_(article_ids)).group_by(ArticleVersion.article_id).subquery())
        latest = {row.article_id: row for row in get_db().scalars(select(ArticleVersion).join(latest_no,
                  (ArticleVersion.article_id == latest_no.c.article_id) & (ArticleVersion.version_no == latest_no.c.version_no)))}
        live = dict(get_db().execute(select(ArticleVersion.article_id, ArticleVersion.version_no).where(
            ArticleVersion.article_id.in_(article_ids), *current_version_conditions(datetime.now(UTC)))).all())
        for article in rows:
            draft_or_latest = latest.get(article.id)
            items.append({**article_json(article), "title": draft_or_latest.title if draft_or_latest else None,
                          "latest_version_no": draft_or_latest.version_no if draft_or_latest else None,
                          "latest_status": draft_or_latest.status if draft_or_latest else None,
                          "live_version_no": live.get(article.id)})
    return {"items": items, "next_cursor": cursor}


@knowledge_admin.post("/articles")
def create_article():
    values = read_input(ArticleInput)
    if values.article_key == "return-policy" and values.topic != "return":
        abort(400, description="退货政策条目必须属于售后政策主题。")
    article = Article(**values.model_dump())
    db = get_db()
    db.add(article)
    db.commit()
    return article_json(article), 201


@knowledge_admin.get("/articles/<uuid:article_id>/versions")
def versions(article_id):
    article = find_article(article_id)
    rows = get_db().scalars(select(ArticleVersion).where(ArticleVersion.article_id == article_id)
                            .order_by(ArticleVersion.version_no.desc()))
    return {"article": article_json(article), "items": [version_json(row) for row in rows]}


@knowledge_admin.post("/articles/<uuid:article_id>/versions")
def create_version(article_id):
    values = read_input(VersionInput)
    article = find_article(article_id, lock=True)
    db = get_db()
    current_no = db.scalar(select(func.max(ArticleVersion.version_no)).where(ArticleVersion.article_id == article_id))
    version = ArticleVersion(article_id=article_id, version_no=(current_no or 0) + 1)
    write_version(version, article, values)
    db.add(version)
    db.flush()
    sync_chunks(db, article, version)
    db.commit()
    return version_json(version), 201


@knowledge_admin.patch("/articles/<uuid:article_id>/versions/<uuid:version_id>")
def update_version(article_id, version_id):
    article = find_article(article_id, lock=True)
    version = find_version(article_id, version_id)
    if version.status != "draft":
        abort(409, description="已发布的版本只能通过新草稿修订。")
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        abort(400, description="请提供需要修改的字段。")
    values = {key: value for key, value in version_json(version).items() if key in VersionInput.model_fields}
    write_version(version, article, validate_input(VersionInput, {**values, **data}))
    sync_chunks(get_db(), article, version)
    get_db().commit()
    return version_json(version)


@knowledge_admin.post("/articles/<uuid:article_id>/versions/<uuid:version_id>/publish")
def publish_version(article_id, version_id):
    article = find_article(article_id, lock=True)
    version = find_version(article_id, version_id)
    db = get_db()
    previous = db.scalar(select(ArticleVersion).where(
        ArticleVersion.article_id == article_id, ArticleVersion.status == "published", ArticleVersion.effective_to.is_(None)
    ))
    if version == previous:
        return version_json(version)
    if version.status != "draft" or (previous and previous.version_no > version.version_no):
        abort(409, description="请新建版本后发布。")
    if article.article_key == "return-policy" and (article.topic != "return" or not version.return_rule_json):
        abort(400, description="请填写退货申请窗口后发布。")
    now = datetime.now(UTC)
    if previous is not None:
        start = previous.effective_from
        now = max(now, start.replace(tzinfo=start.tzinfo or UTC) + timedelta(microseconds=1))
        previous.effective_to = now
        db.flush()
    version.status = "published"
    version.effective_from = version.published_at = now
    if not db.scalar(select(func.count(KbChunk.id)).where(KbChunk.version_id == version.id)):
        sync_chunks(db, article, version)
    db.commit()
    return version_json(version)


BATCH_LIMIT = 10
UPLOAD_MAX = (MAX_DOCUMENT_BYTES + 64 * 1024) * BATCH_LIMIT


def document_key(db, filename):
    stem = re.sub(r"[^a-z0-9-]+", "-", Path(filename or "").stem.lower()).strip("-")[:56]
    base = f"doc-{stem}" if stem else "doc"
    candidate, index = base, 1
    while db.scalar(select(Article.id).where(Article.article_key == candidate)) is not None:
        index += 1
        candidate = f"{base[:74]}-{index}"
    return candidate


def chunk_preview(body, limit=20):
    return [{"chunk_no": item["chunk_no"], "heading": item["heading"], "body": item["body"],
             "chars": item["token_count"]} for item in chunk_text(body)[:limit]]


@knowledge_admin.post("/preview")
def preview_documents():
    request.max_content_length = UPLOAD_MAX
    files = [item for item in request.files.getlist("files") if item and item.filename]
    if not files or len(files) > BATCH_LIMIT:
        abort(400, description=f"请上传 1 至 {BATCH_LIMIT} 个文档。")
    items, errors = [], []
    for item in files:
        data = item.stream.read(MAX_DOCUMENT_BYTES + 1)
        try:
            body = extract_text(item.filename, data)
        except ValueError as error:
            errors.append({"file": item.filename, "message": str(error)})
            continue
        chunks = chunk_text(body)
        items.append({"file": item.filename, "chars": len(body), "chunks": len(chunks),
                      "preview": [{"chunk_no": row["chunk_no"], "heading": row["heading"],
                                   "body": row["body"], "chars": row["token_count"]} for row in chunks[:20]]})
    return {"items": items, "errors": errors}


@knowledge_admin.post("/documents")
def upload_documents():
    request.max_content_length = UPLOAD_MAX
    topic = request.form.get("topic", "general")
    if topic not in TOPICS:
        abort(400, description="请选择有效的知识主题。")
    category = (request.form.get("category") or "").strip()[:64] or None
    files = [item for item in request.files.getlist("files") if item and item.filename]
    if not files or len(files) > BATCH_LIMIT:
        abort(400, description=f"请上传 1 至 {BATCH_LIMIT} 个文档。")
    db, items, errors = get_db(), [], []
    for item in files:
        data = item.stream.read(MAX_DOCUMENT_BYTES + 1)
        try:
            body = extract_text(item.filename, data)
            article = Article(article_key=document_key(db, item.filename), topic=topic)
            db.add(article)
            db.flush()
            version = ArticleVersion(article_id=article.id, version_no=1,
                                     title=(Path(item.filename).stem or "上传文档")[:160], body=body,
                                     aliases_json=[], scope_json={"category": category} if category else {},
                                     return_rule_json=None, status="draft", editor_id=g.user.id)
            db.add(version)
            db.flush()
            rows = sync_chunks(db, article, version)
        except ValueError as error:
            errors.append({"file": item.filename, "message": str(error)})
            continue
        items.append({"article": article_json(article), "version_id": str(version.id), "title": version.title,
                      "chars": len(body), "chunks": len(rows),
                      "preview": [{"chunk_no": row.chunk_no, "heading": row.heading, "body": row.body,
                                   "chars": row.token_count} for row in rows[:5]]})
    db.commit()
    return {"items": items, "errors": errors}


@knowledge_admin.get("/articles/<uuid:article_id>/versions/<uuid:version_id>/chunks")
def version_chunks(article_id, version_id):
    find_article(article_id)
    find_version(article_id, version_id)
    rows = get_db().scalars(select(KbChunk).where(KbChunk.version_id == version_id).order_by(KbChunk.chunk_no))
    return {"items": [{"chunk_no": row.chunk_no, "heading": row.heading, "body": row.body,
                       "chars": row.token_count, "embedded": row.embedding is not None} for row in rows]}


@knowledge_admin.get("/search-debug")
def search_debug():
    query = request.args.get("q", "").strip()
    if not query:
        abort(400, description="请输入要调试的问题。")
    topic = filter_value("topic", TOPICS)
    category = request.args.get("category", "").strip()[:64]
    items, meta = retrieve_knowledge(query, [topic] if topic else [], category, debug=True, log=False)
    return {"items": [{**item, "body": item["body"][:600]} for item in items], "meta": meta,
            "status": rag_status()}


def aware(value):
    return value.replace(tzinfo=value.tzinfo or UTC) if value else None


def stale_versions(db, logs):
    limit_days = int(current_app.config.get("RAG_STALE_DAYS", 180))
    now = datetime.now(UTC)
    last_hit = {}
    for row in logs:
        created = aware(row.created_at)
        for key in row.article_keys_json or []:
            if key not in last_hit or created > last_hit[key]:
                last_hit[key] = created
    rows = db.execute(select(Article, ArticleVersion).join(ArticleVersion)
                      .where(*current_version_conditions(now))).all()
    items, live_ids = [], set()
    for article, version in rows:
        live_ids.add(article.id)
        effective = aware(version.effective_from)
        age = (now - effective).days if effective else None
        last = last_hit.get(article.article_key)
        reasons = []
        if age is not None and age >= limit_days:
            reasons.append(f"已 {age} 天未更新")
        if last is None and age is not None and age >= 90:
            reasons.append("近 90 天无命中")
        elif last is not None and (now - last).days >= 90:
            reasons.append(f"最近命中在 {(now - last).days} 天前")
        if reasons:
            items.append({"article_key": article.article_key, "title": version.title, "topic": article.topic,
                          "version_no": version.version_no, "days_old": age,
                          "last_hit_at": last.isoformat() if last else None, "reasons": reasons})
    published_ids = set(db.scalars(select(ArticleVersion.article_id)
                                   .where(ArticleVersion.status == "published")))
    for article in db.scalars(select(Article)):
        if article.id not in live_ids and article.id not in published_ids:
            items.append({"article_key": article.article_key, "title": None, "topic": article.topic,
                          "version_no": None, "days_old": None, "last_hit_at": None, "reasons": ["尚未发布"]})
    return sorted(items, key=lambda item: -(item["days_old"] or 0))[:50]


@knowledge_admin.get("/insights")
def knowledge_insights():
    days = min(365, max(1, request.args.get("days", 30, type=int)))
    since = datetime.now(UTC) - timedelta(days=days)
    db = get_db()
    logs = list(db.scalars(select(KbRetrievalLog).where(KbRetrievalLog.created_at >= since)
                           .order_by(KbRetrievalLog.created_at.desc()).limit(5000)))
    chat_logs = [row for row in logs if row.source == "chat"]
    total = len(chat_logs)
    hits = sum(1 for row in chat_logs if row.hit)
    answered = sum(1 for row in chat_logs if row.decision == "answered")
    misses = Counter(row.query.strip()[:120] for row in chat_logs if not row.hit)
    chunk_total = db.scalar(select(func.count(KbChunk.id))) or 0
    embedded = db.scalar(select(func.count(KbChunk.id)).where(KbChunk.embedding.is_not(None))) or 0
    return {
        "window_days": days,
        "queries": total,
        "hits": hits,
        "hit_rate": round(hits / total, 4) if total else 0,
        "answered": answered,
        "resolution_rate": round(answered / total, 4) if total else 0,
        "average_latency_ms": round(sum(row.latency_ms for row in chat_logs) / total) if total else 0,
        "misses": [{"query": query, "count": count} for query, count in misses.most_common(10)],
        "stale": stale_versions(db, logs),
        "chunks": {"total": chunk_total, "embedded": embedded},
        "status": rag_status(),
    }
