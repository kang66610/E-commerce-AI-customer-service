from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from flask import Blueprint, abort, g, request
from pydantic import Field
from sqlalchemy import func, or_, select

from .auth import require_roles
from .db import get_db
from .http import Input, filter_value, matching_text, page, read_input, search_pattern, validate_input
from .models import Article, ArticleVersion
from .orders import date_json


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
    body: Annotated[str, Field(min_length=1, max_length=8000)]
    aliases: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=20)
    category: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    return_rule: ReturnRule | None = None


def current_version_conditions(moment):
    return (
        ArticleVersion.status == "published",
        ArticleVersion.effective_from <= moment,
        or_(ArticleVersion.effective_to.is_(None), ArticleVersion.effective_to > moment),
    )


def get_policy(article_key, moment):
    return get_db().scalar(select(ArticleVersion).join(Article, Article.id == ArticleVersion.article_id)
                           .where(Article.article_key == article_key, *current_version_conditions(moment)))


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
    category_field = ArticleVersion.scope_json["category"].as_string()
    query = query.where(or_(category_field.is_(None), category_field == category))
    if topic:
        query = query.where(Article.topic == topic)
    if cursor:
        query = query.where(Article.article_key > cursor[:80])
    rows = get_db().execute(query.order_by(Article.article_key).limit(limit + 1)).all()
    return {"items": [
        {"article_key": article.article_key, "topic": article.topic, "title": version.title, "body": version.body,
         "version_no": version.version_no, "effective_from": date_json(version.effective_from),
         "category": version.scope_json.get("category")}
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
    if values.return_rule is not None and article.article_key != "return-policy":
        abort(400, description="退货规则应维护在 return-policy 条目。")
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
    if article.article_key == "return-policy" and not version.return_rule_json:
        abort(400, description="请填写退货申请窗口后发布。")
    now = datetime.now(UTC)
    if previous is not None:
        start = previous.effective_from
        now = max(now, start.replace(tzinfo=start.tzinfo or UTC) + timedelta(microseconds=1))
        previous.effective_to = now
        db.flush()
    version.status = "published"
    version.effective_from = version.published_at = now
    db.commit()
    return version_json(version)
