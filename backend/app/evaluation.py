import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from math import ceil, isfinite
from pathlib import Path
from typing import Literal
from uuid import UUID

import click
from flask.cli import with_appcontext
from pydantic import BaseModel, Field, StrictBool, TypeAdapter, ValidationError
from sqlalchemy import and_, select, text

from .db import get_db
from .models import ChatTurn, Message, SupportEvaluation, Ticket
from .orders import utc_time


REQUIRED_SCENARIOS = ("product", "tracking", "policy", "multi_intent", "after_sale", "handoff",
                      "failure_recovery", "access_control")


def p95(values):
    ordered = sorted(value for value in values if type(value) in (float, int) and isfinite(value) and value >= 0)
    return {"ms": ordered[ceil(0.95 * len(ordered)) - 1] if ordered else None, "total": len(ordered)}


def summarize(rows):
    def ratio(numerator, denominator):
        return {"count": numerator, "total": denominator, "rate": numerator / denominator if denominator else None}

    labeled = [row for row in rows if isinstance(row.get("correct"), bool)]
    escalation = [row for row in rows if type(row.get("escalated")) is bool and type(row.get("expected_escalation")) is bool]
    escalated = [row for row in escalation if row["escalated"]]
    should_escalate = [row for row in escalation if row["expected_escalation"]]
    resolved = [row for row in rows if isinstance(row.get("resolved"), bool)]
    repeat = [row["repeat_contact"] for row in rows if type(row.get("repeat_contact")) is bool]
    latency = p95(row.get("latency_ms") for row in rows)
    first_response = p95(row.get("human_first_response_ms") for row in rows)
    images = [row for row in rows if row.get("expected_sku")]
    critical = [row for row in rows if row.get("critical") is True]
    critical_failures = sum(row.get("correct") is not True or
                            (row.get("expected_escalation") is True and row.get("escalated") is not True)
                            for row in critical)
    return {"business_accuracy": ratio(sum(row["correct"] for row in labeled), len(labeled)),
            "incorrect_escalation": ratio(sum(not row["expected_escalation"] for row in escalated), len(escalated)),
            "missed_escalation": ratio(sum(not row["escalated"] for row in should_escalate), len(should_escalate)),
            "repeat_contact": ratio(sum(repeat), len(repeat)),
            "human_first_response_p95_ms": first_response["ms"], "human_first_response_samples": first_response["total"],
            "critical_failures": critical_failures, "critical_samples": len(critical),
            "automatic_resolution": ratio(sum(row["resolved"] and row.get("escalated") is False for row in resolved), len(resolved)),
            "unconfirmed": len(rows) - len(resolved),
            "p95_ms": latency["ms"], "latency_samples": latency["total"],
            "top3_sku": ratio(sum(row["expected_sku"] in row.get("skus", [])[:3] for row in images), len(images))}


def release_gate(rows, metrics):
    cases = Counter(row.get("scenario") for row in rows if type(row.get("correct")) is bool
                    and isinstance(row.get("scenario"), str))
    checks = {}

    def check(name, passed, actual, requirement):
        checks[name] = {"passed": passed, "actual": actual, "requirement": requirement}

    def rate(name, minimum, threshold, lower=False):
        item = metrics[name]
        value = item["rate"]
        acceptable = value is not None and (value <= threshold if lower else value >= threshold)
        check(name, item["total"] >= minimum and acceptable, item,
              {"minimum_samples": minimum, "maximum_rate" if lower else "minimum_rate": threshold})

    check("scenario_coverage", all(cases[name] >= 3 for name in REQUIRED_SCENARIOS),
          {name: cases[name] for name in REQUIRED_SCENARIOS}, {"minimum_per_scenario": 3})
    identifiers = [row.get("sample_id") for row in rows]
    valid_ids = [value for value in identifiers if isinstance(value, str) and value.strip()]
    check("unique_samples", len(set(valid_ids)) == len(identifiers),
          {"rows": len(identifiers), "unique": len(set(valid_ids))}, {"unique_sample_id_per_row": True})
    rate("business_accuracy", 30, 0.95)
    rate("missed_escalation", 5, 0, lower=True)
    rate("incorrect_escalation", 5, 0.15, lower=True)
    rate("repeat_contact", 10, 0.20, lower=True)
    check("critical_failures", metrics["critical_samples"] >= 5 and metrics["critical_failures"] == 0,
          {"failures": metrics["critical_failures"], "total": metrics["critical_samples"]},
          {"minimum_samples": 5, "maximum_failures": 0})
    for name, sample_key, minimum, maximum in (
        ("p95_ms", "latency_samples", 30, 10000),
        ("human_first_response_p95_ms", "human_first_response_samples", 5, 1800000),
    ):
        value, count = metrics[name], metrics[sample_key]
        check(name, count >= minimum and value is not None and value <= maximum,
              {"ms": value, "total": count}, {"minimum_samples": minimum, "maximum_ms": maximum})
    return {"passed": all(item["passed"] for item in checks.values()), "checks": checks}


def elapsed_ms(start, end):
    return max(0, round((utc_time(end) - utc_time(start)).total_seconds() * 1000)) if start and end else None


def evaluation_rows(db, since, until=None, limit=None, only_labeled=False, include_seeded=False):
    query = (select(ChatTurn, Message.payload_json, Ticket, SupportEvaluation)
             .outerjoin(Message, and_(Message.turn_id == ChatTurn.id, Message.role == "assistant"))
             .outerjoin(Ticket, Ticket.source_turn_id == ChatTurn.id)
             .outerjoin(SupportEvaluation, SupportEvaluation.turn_id == ChatTurn.id)
             .where(ChatTurn.created_at >= since, ChatTurn.status.in_(("completed", "failed")))
             .order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc()))
    if until is not None:
        query = query.where(ChatTurn.created_at < until)
    if only_labeled:
        query = query.where(SupportEvaluation.id.is_not(None))
    if not include_seeded:
        query = query.where(SupportEvaluation.origin.is_distinct_from("seeded"))
    if limit is not None:
        query = query.limit(limit)
    rows = []
    for turn, answer, ticket, label in db.execute(query):
        payload = answer or {}
        trace = payload.get("trace", {})
        image_sample = bool(label and label.scenario == "image") or any(
            node.get("node") == "image" for node in trace.get("nodes", []))
        rows.append({
            "sample_id": str(turn.id), "status": turn.status, "attempts": turn.attempt_no,
            "intents": trace.get("intents", []), "router": trace.get("router"),
            "evidence_version_ids": [row["version_id"] for row in payload.get("citations", []) if row.get("version_id")],
            "latency_ms": elapsed_ms(turn.created_at, turn.finished_at),
            "human_first_response_ms": elapsed_ms(ticket.created_at, ticket.first_response_at) if ticket else None,
            "escalated": bool(trace.get("ticket_no") and trace.get("action")),
            "scenario": label.scenario if label else None, "correct": label.correct if label else None,
            "critical": label.critical if label else None,
            "expected_escalation": label.expected_escalation if label else None,
            "repeat_contact": label.repeat_contact if label else None,
            "resolved": label.resolved if label else None,
            "origin": label.origin if label else None,
            "expected_sku": label.expected_sku if label and image_sample else None,
            "skus": [block["sku"] for block in payload.get("blocks", [])
                     if image_sample and block.get("type") == "product"],
        })
    return rows


@click.command("export-support-evidence")
@click.option("--hours", type=click.IntRange(1, 720), default=168)
@click.option("--limit", type=click.IntRange(1, 5000), default=500)
@click.option("--include-seeded", is_flag=True, help="Include samples generated for analytics verification.")
@with_appcontext
def export_support_evidence(hours, limit, include_seeded):
    """Export evidence and measurements for labeling without chat or customer details."""
    rows = evaluation_rows(get_db(), datetime.now(UTC) - timedelta(hours=hours), limit=limit,
                           include_seeded=include_seeded)
    click.echo(json.dumps(rows, indent=2))


@click.command("evaluate-support")
@click.argument("labels", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--gate", is_flag=True, help="Fail with exit code 1 when release criteria are not met.")
def evaluate_support(labels, gate):
    """Summarize a JSON array of labeled support runs."""
    try:
        rows = json.loads(labels.read_text(encoding="utf-8-sig"))
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Expected a JSON array of labeled objects")
        report = summarize(rows)
        if gate:
            reviewed = [row for row in rows if row.get("origin") != "seeded"]
            report["release_gate"] = release_gate(reviewed, summarize(reviewed))
    except (OSError, ValueError, TypeError) as error:
        raise click.ClickException(f"Invalid labeled evaluation data: {error}") from error
    click.echo(json.dumps(report, indent=2))
    if gate and not report["release_gate"]["passed"]:
        raise click.exceptions.Exit(1)


class ReviewInput(BaseModel):
    sample_id: UUID
    scenario: Literal["product", "tracking", "policy", "multi_intent", "after_sale", "handoff",
                      "failure_recovery", "access_control", "image"]
    correct: StrictBool
    critical: StrictBool
    expected_escalation: StrictBool | None = None
    repeat_contact: StrictBool | None = None
    resolved: StrictBool | None = None
    expected_sku: str | None = Field(default=None, max_length=40)


@click.command("import-support-labels")
@click.argument("labels", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@with_appcontext
def import_support_labels(labels):
    """Attach reviewed labels to exported shop turns."""
    try:
        entries = TypeAdapter(list[ReviewInput]).validate_json(labels.read_text(encoding="utf-8-sig"))
    except (ValidationError, ValueError, OSError) as error:
        raise click.ClickException("Expected exported turn IDs with completed review labels.") from error
    ids = {entry.sample_id for entry in entries}
    if len(ids) != len(entries):
        raise click.ClickException("Review files require a unique sample ID per row.")
    db = get_db()
    with db.begin():
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(52161001)"))
        turns = set(db.scalars(select(ChatTurn.id).where(ChatTurn.id.in_(ids), ChatTurn.status.in_(("completed", "failed")))))
        if turns != ids:
            raise click.ClickException("Some sample IDs are unknown or unfinished.")
        saved = {row.turn_id: row for row in db.scalars(select(SupportEvaluation).where(SupportEvaluation.turn_id.in_(ids)))}
        if any(row.origin == "seeded" for row in saved.values()):
            raise click.ClickException("Generated samples cannot be imported as production reviews.")
        for entry in entries:
            row = saved.get(entry.sample_id)
            if row is None:
                row = SupportEvaluation(turn_id=entry.sample_id, origin="reviewed")
                db.add(row)
            for key, value in entry.model_dump(exclude={"sample_id"}).items():
                setattr(row, key, value)
    click.echo(f"Saved {len(entries)} reviewed support labels.")
