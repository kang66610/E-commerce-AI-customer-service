from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
from time import monotonic, sleep
from uuid import UUID

import click
from flask import current_app
from flask.cli import with_appcontext
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import connect
from psycopg.rows import dict_row
from sqlalchemy import and_, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..conversation_graph.graph import ActorContext, build_graph
from ..conversation_graph.router import model_router, reply_composer
from ..models import ChatTurn, Conversation, Message, User
from ..tickets.service import open_or_reuse, ticket_block
from .storage import append_message


LOGGER = logging.getLogger(__name__)
MAX_ATTEMPTS = 2
LEASE_LENGTH = timedelta(seconds=60)
EXECUTION_BUDGET_SECONDS = 45


@dataclass(frozen=True)
class Claim:
    turn_id: UUID
    conversation_id: UUID
    attempt_no: int


def engine_for(application):
    return application.extensions["db_engine"]


def claim_one(engine):
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        turn = db.scalar(select(ChatTurn).where(or_(
            ChatTurn.status == "queued",
            and_(ChatTurn.status == "running", ChatTurn.lease_until <= now),
        )).order_by(ChatTurn.created_at, ChatTurn.id).limit(1).with_for_update(skip_locked=True))
        if turn is None:
            return None
        if turn.attempt_no >= MAX_ATTEMPTS:
            turn.status, turn.error_code = "failed", "TURN_ATTEMPTS_EXHAUSTED"
            turn.lease_until, turn.finished_at = None, now
            return None
        turn.status = "running"
        turn.attempt_no += 1
        turn.started_at, turn.lease_until = now, now + LEASE_LENGTH
        return Claim(turn.id, turn.conversation_id, turn.attempt_no)


def load_input(engine, claim):
    with Session(engine) as db:
        conversation = db.get(Conversation, claim.conversation_id)
        owner = db.get(User, conversation.customer_id)
        if not owner.is_active or owner.role != "customer":
            return None
        message = db.scalar(select(Message).where(Message.turn_id == claim.turn_id, Message.role == "customer"))
        previous = list(db.scalars(select(Message).where(Message.conversation_id == conversation.id,
                           Message.seq < message.seq).order_by(Message.seq.desc()).limit(8)))
        latest_input = next((row.turn_id for row in previous if row.role == "customer" and row.turn_id), None)
        latest_reply = next((row.turn_id for row in previous if row.role == "assistant" and row.turn_id), None)
        context = dict(conversation.context_json)
        pending = context.get("pending")
        if pending and pending.get("kind") == "return_request" and pending.get("confirm"):
            if not latest_input or latest_input != latest_reply or pending.get("prompt_turn_id") != str(latest_reply):
                context.pop("pending")
        return owner.id, {"text": message.text, "context": context, "turn_id": str(claim.turn_id),
                          "recent_messages": [{"role": row.role, "text": row.text} for row in reversed(previous)],
                          "conversation_id": str(conversation.id),
                          "attachment_id": str(message.attachment_id) if message.attachment_id else None}


def finalize(engine, claim, answer=None, permanent_error=None):
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, claim.conversation_id, with_for_update=True)
        turn = db.get(ChatTurn, claim.turn_id, with_for_update=True)
        now = datetime.now(UTC)
        if (turn.status != "running" or turn.attempt_no != claim.attempt_no or turn.lease_until is None
                or turn.lease_until.replace(tzinfo=turn.lease_until.tzinfo or UTC) <= now):
            return False
        turn.lease_until = None
        if answer is not None:
            content = answer["answer"]
            payload = answer["payload"]
            ticket = None
            if proposal := answer.get("ticket_proposal"):
                ticket, created = open_or_reuse(db, conversation, turn, proposal)
                if ticket is not None:
                    payload = {**payload, "trace": {**payload.get("trace", {}), "ticket_no": ticket.ticket_no}}
                    if created and ticket.kind == "after_sale":
                        update = f"退货申请已提交，等待客服审核。工单号 {ticket.ticket_no}。"
                    elif created:
                        update = f"已转人工，工单 {ticket.ticket_no} 正在等待客服受理。"
                    else:
                        update = f"这项诉求已有工单 {ticket.ticket_no}，可以继续在原对话查看进度。"
                    payload = {**payload, "blocks": [*payload["blocks"], ticket_block(ticket)]}
                else:
                    update = "未能关联该订单，请核对订单号和下单账户。"
                content = f"{content}\n\n{update}" if content else update
            append_message(db, conversation, turn, "assistant", content, payload, ticket_id=ticket.id if ticket else None)
            conversation.context_json = answer["context"]
            turn.status, turn.finished_at = "completed", now
        elif permanent_error is not None or turn.attempt_no >= MAX_ATTEMPTS:
            turn.status, turn.finished_at = "failed", now
            turn.error_code = permanent_error or "TURN_EXECUTION_FAILED"
        else:
            turn.status = "queued"
        return True


def process_one(application, graph):
    engine = engine_for(application)
    claim = claim_one(engine)
    if claim is None:
        return False
    started = monotonic()
    try:
        snapshot = load_input(engine, claim)
        if snapshot is None:
            finalize(engine, claim, permanent_error="ACCOUNT_UNAVAILABLE")
            return True
        customer_id, state = snapshot
        answer = graph.invoke(state, config={"configurable": {"thread_id": f"{claim.turn_id}:{claim.attempt_no}"}},
                              context=ActorContext(application, customer_id))
        if not (answer.get("answer") or answer.get("ticket_proposal")) or monotonic() - started > EXECUTION_BUDGET_SECONDS:
            raise RuntimeError("Turn exceeded its budget or returned no reply")
        answer["payload"].setdefault("trace", {}).update({
            "elapsed_ms": round((monotonic() - started) * 1000), "attempt": claim.attempt_no,
        })
        applied = finalize(engine, claim, answer=answer)
        LOGGER.info("Text support turn %s attempt %s nodes=%s saved=%s elapsed_ms=%d", claim.turn_id, claim.attempt_no,
                    len(answer["results"]), applied, (monotonic() - started) * 1000)
    except Exception as error:
        LOGGER.warning("Text support turn %s attempt %s failed (%s) elapsed_ms=%d", claim.turn_id, claim.attempt_no,
                       type(error).__name__, (monotonic() - started) * 1000)
        finalize(engine, claim)
    return True


@contextmanager
def checkpoint_store(application):
    engine = engine_for(application)
    if engine.dialect.name == "sqlite":
        yield InMemorySaver()
        return
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(52161003)"))
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS support_graph"))
    arguments, parameters = engine.dialect.create_connect_args(engine.url)
    parameters["options"] = f"{parameters.get('options', '')} -c search_path=support_graph -c statement_timeout=10000"
    with connect(*arguments, **parameters, autocommit=True, prepare_threshold=0, row_factory=dict_row) as connection:
        saver = PostgresSaver(connection)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(52161004)")
        try:
            saver.setup()
        finally:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(52161004)")
        yield saver


@click.command("run-worker")
@click.option("--once", is_flag=True, help="Process up to one queued turn, then exit.")
@click.option("--local-routing", is_flag=True, help="Use local text routing even when a model is configured.")
@click.option("--poll-interval", default=0.5, type=click.FloatRange(min=0.1), show_default=True)
@with_appcontext
def run_worker(once, local_routing, poll_interval):
    """Run the text-support turn queue."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("app").setLevel(logging.INFO)
    application = current_app._get_current_object()
    classifier = None if local_routing else model_router(application.config)
    composer = None if local_routing else reply_composer(application.config)
    with checkpoint_store(application) as checkpointer:
        graph = build_graph(checkpointer, classifier, composer)
        click.echo("Text support worker ready. Classifier: " + ("configured model" if classifier else "local routing"))
        if once:
            process_one(application, graph)
            return
        while True:
            try:
                if process_one(application, graph):
                    continue
            except SQLAlchemyError as error:
                LOGGER.warning("Text support queue temporarily unavailable (%s)", type(error).__name__)
            sleep(poll_interval)
