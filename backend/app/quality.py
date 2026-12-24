"""Read-only knowledge replay. Never submit user turns or call business tools."""
from datetime import UTC, datetime
import json
from pathlib import Path
from uuid import UUID

import click
from flask import Blueprint, abort, request
from flask.cli import with_appcontext
from pydantic import Field
from sqlalchemy import or_, select

from .auth import require_roles
from .db import get_db
from .http import Input, read_input
from .models import Article, ChatTurn, Message, ToolCall, TraceAttempt
from .orders import date_json, utc_time
from .privacy import redact
from .rag import retrieve_knowledge

quality = Blueprint("quality", __name__, url_prefix="/api/v1/admin/quality")


class Case(Input):
    query: str = Field(min_length=1, max_length=500)
    expected: str | None = Field(min_length=1, max_length=80)


class Sample(Case):
    id: str = Field(min_length=1, max_length=100)


def metrics(rows):
    positives = [r for r in rows if r["expected"]]
    ranks = [row["actual"].index(row["expected"]) + 1 if row["expected"] in row["actual"] else 0
             for row in positives]
    negatives = len(rows) - len(ranks)
    false = sum(bool(r["actual"]) for r in rows if not r["expected"])

    def ratio(value):
        return round(value / len(ranks), 4) if ranks else None

    return {"total": len(rows), "positives": len(ranks), "negatives": negatives,
            "top1": ratio(ranks.count(1)), "recall_at_3": ratio(sum(1 <= rank <= 3 for rank in ranks)),
            "mrr": ratio(sum(1 / rank for rank in ranks if rank)), "false_answers": false,
            "passed": bool(rows) and not false and all(rank == 1 for rank in ranks)
                      and not any(r.get("error") for r in rows)}


def evaluate(case):
    items, meta = retrieve_knowledge(case["query"], log=False, remote_rewrite=False)
    actual = [item["article_key"] for item in items]
    return {"expected": case["expected"], "actual": actual, "mode": meta["mode"],
            "diagnostics": meta.get("diagnostics"),
            "versions": [item.get("version_id") for item in items],
            "passed": (actual[0] if actual else None) == case["expected"],
            "checked_at": datetime.now(UTC).isoformat(), "ms": meta["timings"].get("total_ms")}


def replay_reviewed(tid):
    db = get_db()
    turn = db.get(ChatTurn, tid)
    if not turn or not turn.regression_case:
        abort(404, description="未找到已审核样本。")
    case = turn.regression_case
    db.rollback()
    result = evaluate(case)
    db.rollback()
    current = db.get(ChatTurn, tid, with_for_update=True)
    if current.regression_case != case:
        abort(409, description="样本已有变更，请重新评测。")
    current.replay_result = result
    db.commit()
    return result


@click.command("evaluate-rag")
@click.option("--dataset", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--reviewed", is_flag=True, help="Include reviewed production questions.")
@click.option("--gate", is_flag=True, help="Require correct first hits and zero incorrect answers.")
@with_appcontext
def evaluate_rag(dataset, reviewed, gate):
    rows = []
    if dataset:
        try:
            raw = json.loads(dataset.read_text(encoding="utf-8-sig"))
            samples = [Sample.model_validate(item) for item in raw] if isinstance(raw, list) else []
            if not samples or len(set(s.id for s in samples)) != len(samples):
                raise ValueError
        except (ValueError, OSError) as exc:
            raise click.ClickException("需要非空样本数组、唯一 ID、问题及预期文章键或 null。") from exc
        for sample in samples:
            rows.append({"id": sample.id, **evaluate(sample.model_dump())})
    if reviewed:
        ids = get_db().scalars(select(ChatTurn.id).where(ChatTurn.regression_case.is_not(None))
                               .order_by(ChatTurn.created_at)).all()
        for tid in ids:
            rows.append({"id": str(tid), **replay_reviewed(tid)})
    if len({r["id"] for r in rows}) != len(rows):
        raise click.ClickException("样本 ID 不能重复。")
    report = metrics(rows)
    click.echo(json.dumps({**report, "cases": rows}, ensure_ascii=False))
    if gate and not report["passed"]:
        raise click.exceptions.Exit(1)


@quality.before_request
@require_roles("admin")
def admin_only():
    pass


def overview(turn, question, issue):
    return {"id": str(turn.id), "created_at": date_json(turn.created_at),
            "status": turn.status, "error": turn.error_code,
            "question": redact(question or "")[:500], "feedback": turn.resolved_feedback,
            "issue": bool(issue or turn.resolved_feedback is False or turn.status == "failed"),
            "elapsed_ms": max(0, round((utc_time(turn.finished_at) - utc_time(turn.created_at)).total_seconds()*1000))
                          if turn.finished_at else None,
            "case": turn.regression_case, "result": turn.replay_result}


@quality.get("")
def listing():
    issue = select(TraceAttempt.turn_id).where(TraceAttempt.turn_id == ChatTurn.id, TraceAttempt.issue.is_(True)).exists()
    query = select(ChatTurn, Message.text, issue).join(Message, Message.turn_id == ChatTurn.id).where(
        Message.role == "customer")
    if request.args.get("issues") == "1":
        query = query.where(or_(issue, ChatTurn.status == "failed", ChatTurn.resolved_feedback.is_(False)))
    if request.args.get("cases") == "1":
        query = query.where(ChatTurn.regression_case.is_not(None))
    if tid := request.args.get("id"):
        try:
            query = query.where(ChatTurn.id == UUID(tid))
        except ValueError:
            abort(400, description="请输入完整回合 ID。")
    page = max(1, request.args.get("page", 1, type=int))
    rows = get_db().execute(query.order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc())
                            .offset((page-1)*25).limit(26)).all()
    return {"items": [overview(*row) for row in rows[:25]], "more": len(rows) > 25}


@quality.get("/<uuid:tid>")
def detail(tid):
    db = get_db()
    turn = db.get(ChatTurn, tid)
    if not turn:
        abort(404)
    messages = dict(db.execute(select(Message.role, Message.text).where(Message.turn_id == tid)).all())
    attempts = db.scalars(select(TraceAttempt).where(TraceAttempt.turn_id == tid)
                          .order_by(TraceAttempt.attempt)).all()
    calls = db.scalars(select(ToolCall).where(ToolCall.turn_id == tid).order_by(ToolCall.created_at))
    history = db.execute(select(Message.role, Message.text, Message.turn_id, Message.created_at)
                         .where(Message.conversation_id == turn.conversation_id).order_by(Message.seq))
    return {**overview(turn, messages.get("customer"), any(a.issue for a in attempts)),
            "history": [{"role": role, "text": redact(text or ""), "current": ref == tid, "at": date_json(at)}
                        for role, text, ref, at in history],
            "answer": redact(messages.get("assistant") or "")[:1000],
            "tools": [{"name": c.tool_name, "status": c.status, "ms": c.elapsed_ms,
                       "attempts": c.attempts} for c in calls],
            "attempts": [{"attempt": a.attempt, "started_at": date_json(a.started_at), "outcome": a.outcome,
                          "error": a.error, "spans": a.spans} for a in attempts]}


@quality.put("/<uuid:tid>/case")
def review(tid):
    body = read_input(Case)
    db = get_db()
    turn = db.get(ChatTurn, tid, with_for_update=True)
    if not turn or turn.status not in ("completed", "failed"):
        abort(409, description="只能收录已结束的回合。")
    if body.expected and not db.scalar(select(Article.id).where(Article.article_key == body.expected)):
        abort(400, description="请核对知识库文章键。")
    turn.regression_case = {"query": redact(body.query), "expected": body.expected}
    turn.replay_result = None
    db.commit()
    return turn.regression_case


@quality.delete("/<uuid:tid>/case")
def remove(tid):
    db = get_db()
    turn = db.get(ChatTurn, tid, with_for_update=True)
    if not turn:
        abort(404)
    turn.regression_case = turn.replay_result = None
    db.commit()
    return "", 204


@quality.post("/<uuid:tid>/replay")
def replay(tid):
    return replay_reviewed(tid)
