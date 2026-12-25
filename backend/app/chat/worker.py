from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import logging
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

import click
from flask import current_app
from flask.cli import with_appcontext
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import connect
from psycopg.rows import dict_row
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..conversation_graph.graph import (NODE_LABELS, ActorContext, build_graph, reply_with_action_outcome,
                                        reply_with_ticket_outcome)
from ..conversation_graph.supervisor import model_advisor
from ..conversation_graph.router import model_router, reply_composer
from ..models import ChatTurn, ChatTurnEvent, Conversation, Message, Ticket, User
from ..orders import utc_time
from ..models import TraceAttempt, WorkerHeartbeat
from ..tracing import attempt, measured
from ..tools import lock_owned_order, order_revision, ToolError, invoke_write_tool, write_ticket_tool
from ..conversation_graph.planning import planner
from ..conversation_graph.router import CATEGORY_ATTRIBUTES, resolve_route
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
    queued_ms: int = 0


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
        if turn.attempt_no:
            stale = db.get(TraceAttempt, (turn.id, turn.attempt_no))
            if stale and stale.outcome == "running":
                stale.outcome, stale.issue = "expired", True
        if turn.attempt_no >= MAX_ATTEMPTS:
            turn.status, turn.error_code = "failed", "TURN_ATTEMPTS_EXHAUSTED"
            turn.lease_until, turn.finished_at = None, now
            return None
        turn.status = "running"
        turn.attempt_no += 1
        turn.started_at, turn.lease_until = now, now + LEASE_LENGTH
        delay_ms = max(0, round((now - utc_time(turn.created_at)).total_seconds() * 1000))
        db.add(TraceAttempt(turn_id=turn.id, attempt=turn.attempt_no, started_at=now,
                            outcome="running", issue=False, spans=[{"name": "queue", "ms": delay_ms, "status": "ok"}]))
        return Claim(turn.id, turn.conversation_id, turn.attempt_no, delay_ms)


@measured("context")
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
        planning_pending = context.get("planning_pending")
        if planning_pending and (not latest_input or latest_input != latest_reply
                                 or planning_pending.get("prompt_turn_id") != str(latest_reply)):
            context.pop("planning_pending")
        pending = context.get("pending") or {}
        if pending.get("kind") == "return_item" or (pending.get("kind") == "return_request" and pending.get("confirm")):
            if not latest_input or latest_input != latest_reply or pending.get("prompt_turn_id") != str(latest_reply):
                context.pop("pending")
        return owner.id, {"text": message.text, "context": context, "turn_id": str(claim.turn_id),
                          "preference_revision": owner.preference_revision if owner.personalization_enabled else None,
                          "recent_messages": [{"role": row.role, "text": row.text} for row in reversed(previous)],
                          "conversation_id": str(conversation.id),
                          "attachment_id": str(message.attachment_id) if message.attachment_id else None}


def confirmed_after_sale(db, conversation, turn, proposal):
    """Authorize writes from the actual user turn and its preceding prompt."""
    message = db.scalar(select(Message).where(Message.turn_id == turn.id, Message.role == "customer"))
    if message is None or not message.text:
        return False
    context = dict(conversation.context_json)
    previous = list(db.scalars(select(Message).where(Message.conversation_id == conversation.id,
               Message.seq < message.seq, Message.turn_id.is_not(None)).order_by(Message.seq.desc()).limit(8)))
    user_turn = next((row.turn_id for row in previous if row.role == "customer"), None)
    reply_turn = next((row.turn_id for row in previous if row.role == "assistant"), None)
    for key in ("planning_pending", "pending"):
        pending = context.get(key)
        if pending and (not user_turn or user_turn != reply_turn or pending.get("prompt_turn_id") != str(reply_turn)):
            context.pop(key)
    action = proposal.get("service_kind", "return")
    if proposal.get("recheck_eligibility"):
        confirmation = planner(message.text, context, list(CATEGORY_ATTRIBUTES))
        return isinstance(confirmation, dict) and confirmation.get("kind") == "confirm" and (
            confirmation["service_kind"], confirmation["order_no"], confirmation["sku"]
        ) == (action, proposal.get("order_no"), proposal.get("item_sku"))
    if active := context.get("active_order_id"):
        from ..models import Order

        context["active_order_no"] = db.scalar(select(Order.order_no).where(
            Order.id == UUID(active), Order.customer_id == conversation.customer_id))
    route = resolve_route(message.text, context, list(CATEGORY_ATTRIBUTES))
    if action == "exchange":
        exchange = route.get("exchange")
        return bool(exchange and (exchange["order_no"], exchange["sku"]) ==
                    (proposal.get("order_no"), (proposal.get("item_sku") or "").upper()))
    return route["return_request"] and route["orders"] == [proposal.get("order_no")]


def confirmed_action(db, conversation, turn, action):
    """Authorize a high-risk tool only when the customer answers the exact prompt."""
    message = db.scalar(select(Message).where(Message.turn_id == turn.id, Message.role == "customer"))
    if message is None or not message.text:
        return False
    pending = dict(conversation.context_json).get("pending") or {}
    if (pending.get("kind") != "action_confirm" or pending.get("action") != action.get("tool")
            or pending.get("params") != action.get("params")):
        return False
    if message.text.strip(" 。！!\n") != pending.get("expected"):
        return False
    if not pending.get("expires_at") or datetime.fromisoformat(pending["expires_at"]) <= datetime.now(UTC):
        return False
    order = lock_owned_order(db, conversation.customer_id, pending["order_no"])
    if order is None or pending.get("revision") != order_revision(order):
        return False
    previous = list(db.scalars(select(Message).where(Message.conversation_id == conversation.id,
               Message.seq < message.seq, Message.turn_id.is_not(None)).order_by(Message.seq.desc()).limit(6)))
    user_turn = next((row.turn_id for row in previous if row.role == "customer"), None)
    reply_turn = next((row.turn_id for row in previous if row.role == "assistant"), None)
    return bool(user_turn and user_turn == reply_turn and pending.get("prompt_turn_id") == str(reply_turn))


@measured("commit")
def finalize(engine, claim, answer=None, permanent_error=None):
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, claim.conversation_id, with_for_update=True)
        turn = db.get(ChatTurn, claim.turn_id, with_for_update=True)
        now = datetime.now(UTC)
        if not owns_lease(turn, claim, now):
            return False
        turn.lease_until = None
        if answer is not None:
            updates = answer.get("preference_updates")
            owner = db.get(User, conversation.customer_id, with_for_update=True) if updates or answer.get("personalization_used") else None
            preference_current = (owner is not None and owner.is_active and owner.personalization_enabled
                                  and owner.preference_revision == answer.get("preference_revision"))
            if answer.get("personalization_used") and not preference_current:
                if turn.attempt_no >= MAX_ATTEMPTS:
                    turn.status = "failed"
                    turn.error_code = "TURN_EXECUTION_FAILED"
                    turn.finished_at = now
                else:
                    turn.status = "queued"
                return True
            content = answer["answer"]
            payload = answer["payload"]
            ticket = None
            if proposal := answer.get("ticket_proposal"):
                rejection = None
                try:
                    confirmed = proposal["kind"] == "after_sale" and confirmed_after_sale(db, conversation, turn, proposal)
                    ticket, created = write_ticket_tool(db, conversation, turn, proposal, confirmed=confirmed)
                except ToolError as error:
                    rejection = str(error)
                    content, payload = reply_with_ticket_outcome(content, payload, None, rejection=rejection)
                else:
                    content, payload = reply_with_ticket_outcome(content, payload, ticket, created)
                planning = payload.get("trace", {}).get("planning")
                if planning:
                    planning["plan_steps"] = [{
                        "key": "submit_after_sale", "status": "completed" if ticket else "blocked",
                        "detail": f"已关联工单 {ticket.ticket_no}。" if ticket else (
                            rejection or "未能核实订单商品，申请未提交。"),
                    }]
            if action := answer.get("action_proposal"):
                try:
                    confirmed = confirmed_action(db, conversation, turn, action)
                    if not confirmed:
                        raise ToolError("确认已失效或订单已变化，请重新核对后提交。")
                    value = invoke_write_tool(action["tool"], db, conversation, turn, action["params"],
                                              confirmed=confirmed)
                except ToolError as error:
                    content, payload = reply_with_action_outcome(content, payload, action, rejection=str(error))
                else:
                    content, payload = reply_with_action_outcome(content, payload, action, value)
            ticket_id = ticket.id if ticket else None
            cards = [block for block in payload.get("blocks", []) if block["type"] == "ticket"]
            if ticket_id is None and len(cards) == 1:
                ticket_id = db.scalar(select(Ticket.id).where(Ticket.ticket_no == cards[0]["ticket_no"],
                                                             Ticket.customer_id == conversation.customer_id))
            append_message(db, conversation, turn, "assistant", content, payload, ticket_id=ticket_id)
            if updates and preference_current:
                from ..preferences import store_preference
                for item in updates:
                    store_preference(db, owner.id, item, now, turn_id=turn.id, observed_at=turn.created_at)
            base = event_sequence(db, turn.id)
            if planning := payload.get("trace", {}).get("planning"):
                base += 1
                db.add(ChatTurnEvent(turn_id=turn.id, seq=base, attempt_no=claim.attempt_no,
                                     event_type="plan", payload_json={"planning": planning}))
            for offset, chunk in enumerate(text_chunks(content), start=1):
                db.add(ChatTurnEvent(turn_id=turn.id, seq=base + offset, attempt_no=claim.attempt_no,
                                     event_type="delta", payload_json={"text": chunk}))
            conversation.context_json = answer["context"]
            turn.status, turn.finished_at = "completed", now
        elif permanent_error is not None or turn.attempt_no >= MAX_ATTEMPTS:
            turn.status, turn.finished_at = "failed", now
            turn.error_code = permanent_error or "TURN_EXECUTION_FAILED"
        else:
            turn.status = "queued"
        return True


def owns_lease(turn, claim, now):
    return (turn.status == "running" and turn.attempt_no == claim.attempt_no and turn.lease_until is not None
            and turn.lease_until.replace(tzinfo=turn.lease_until.tzinfo or UTC) > now)


def event_sequence(db, turn_id):
    return db.scalar(select(func.max(ChatTurnEvent.seq)).where(ChatTurnEvent.turn_id == turn_id)) or 0


def event_publisher(engine, claim):

    def publish(kind, payload):
        with Session(engine) as db, db.begin():
            turn = db.get(ChatTurn, claim.turn_id, with_for_update=True)
            if not owns_lease(turn, claim, datetime.now(UTC)):
                return False
            db.add(ChatTurnEvent(turn_id=turn.id, seq=event_sequence(db, turn.id) + 1,
                                 attempt_no=claim.attempt_no, event_type=kind, payload_json=payload))
        return True

    return publish


def text_chunks(text, size=256):
    for start in range(0, len(text), size):
        yield text[start:start + size]


def process_one(application, graph):
    engine = engine_for(application)
    claim = claim_one(engine)
    if claim is None:
        return False
    return process_claim(application, graph, claim)


def process_claim(application, graph, claim):
    engine = engine_for(application)
    with application.app_context(), attempt(engine, claim) as tracking:
        return execute_claim(application, graph, engine, claim, tracking)


def execute_claim(application, graph, engine, claim, tracking):
    started = monotonic()
    publish = event_publisher(engine, claim)
    try:
        snapshot = load_input(engine, claim)
        if snapshot is None:
            tracking["outcome"] = "account_unavailable"
            finalize(engine, claim, permanent_error="ACCOUNT_UNAVAILABLE")
            return True
        customer_id, state = snapshot
        if not publish("status", {"status": "running", "attempt": claim.attempt_no}):
            tracking["outcome"] = "superseded"
            return True
        answer = None
        nodes = 0
        preview_tracking = False
        for update in graph.stream(state, config={"configurable": {"thread_id": f"{claim.turn_id}:{claim.attempt_no}"}},
                                   context=ActorContext(application, customer_id,
                                                        lambda snapshot: publish("plan", {"planning": snapshot})),
                                   stream_mode="updates"):
            if monotonic() - started > EXECUTION_BUDGET_SECONDS:
                raise RuntimeError("Turn exceeded its budget")
            for name, delta in update.items():
                if name == "router":
                    trace = delta.get("trace") or {}
                    preview_tracking = bool(delta.get("route", {}).get("exchange"))
                    publish("plan", {"intents": trace.get("intents", []), "router": trace.get("router", "rules"),
                                     "router_ms": trace.get("router_ms", 0),
                                     "nodes": [{"node": node, "label": NODE_LABELS.get(node, node)}
                                               for node in delta.get("remaining", [])],
                                     "deferred": delta.get("deferred", [])})
                elif name == "reply":
                    answer = delta
                elif name == "verifier":
                    for node in delta["trace"]["nodes"][nodes:]:
                        if node["node"] == "order" and preview_tracking and node["status"] == "OK":
                            node = {**node, "preview": delta["accepted"]["order"][-1]["data"]["text"]}
                        publish("node", node)
                        nodes += 1
        if answer is None or not (answer.get("answer") or answer.get("ticket_proposal")
                                  or answer.get("action_proposal")):
            raise RuntimeError("Turn returned no reply")
        answer["payload"].setdefault("trace", {}).update({
            "elapsed_ms": round((monotonic() - started) * 1000), "attempt": claim.attempt_no,
        })
        if state["preference_revision"] is not None:
            from ..preferences import extract_preferences

            answer["preference_revision"] = state["preference_revision"]
            answer["preference_updates"] = extract_preferences(state["text"])
        applied = finalize(engine, claim, answer=answer)
        if not applied:
            tracking["outcome"] = "superseded"
        elif not any(s["name"] == "reply" for s in tracking["spans"]):
            tracking["outcome"] = "incomplete"
        trace = answer["payload"]["trace"]
        LOGGER.info("support_turn %s", json.dumps({
            "turn_id": str(claim.turn_id), "attempt": claim.attempt_no, "queue_ms": claim.queued_ms,
            "router": trace.get("router"), "router_ms": trace.get("router_ms"),
            "nodes": [{key: node.get(key) for key in ("node", "status", "elapsed_ms")} for node in trace.get("nodes", [])],
            "node_count": nodes, "ticket_written": bool(answer.get("ticket_proposal")) and applied,
            "action": (answer.get("action_proposal") or {}).get("tool"),
            "saved": applied, "elapsed_ms": round((monotonic() - started) * 1000),
        }))
    except Exception as error:
        tracking.update(error=type(error).__name__, outcome="failed")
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


def heartbeat(engine, worker_id, now=None):
    now = now or datetime.now(UTC)
    with Session(engine) as db, db.begin():
        db.merge(WorkerHeartbeat(worker_id=worker_id, last_seen=now))
        db.query(WorkerHeartbeat).filter(WorkerHeartbeat.last_seen < now - timedelta(days=1)).delete()


def run_queue(application, graphs, poll_interval, stop=None):
    """Lease only when an execution slot is free. The database remains the sole backlog."""
    engine = engine_for(application)
    stop = stop or Event()
    idle = list(graphs)
    running = {}
    worker_id = str(uuid4())
    next_heartbeat = 0
    interval = min(poll_interval, 10)
    with ThreadPoolExecutor(max_workers=len(idle), thread_name_prefix="support-turn") as pool:
        while not stop.is_set():
            try:
                if monotonic() >= next_heartbeat:
                    heartbeat(engine, worker_id)
                    next_heartbeat = monotonic() + 10
                while idle and not stop.is_set():
                    claim = claim_one(engine)
                    if claim is None:
                        break
                    graph = idle.pop()
                    future = pool.submit(process_claim, application, graph, claim)
                    running[future] = (graph, claim)
            except SQLAlchemyError as error:
                LOGGER.warning("Text support queue temporarily unavailable (%s)", type(error).__name__)
            if not running:
                stop.wait(interval)
                continue
            # Keep accepting new work while slower sessions await remote inference.
            done, _ = wait(running, timeout=interval if idle else 1, return_when=FIRST_COMPLETED)
            for future in done:
                graph, claim = running.pop(future)
                idle.append(graph)
                try:
                    future.result()
                except Exception as error:
                    # If even failure persistence failed, the existing lease recovery owns the retry.
                    LOGGER.error("Turn runner failed turn=%s error=%s", claim.turn_id, type(error).__name__)


@click.command("run-worker")
@click.option("--once", is_flag=True, help="Process up to one queued turn, then exit.")
@click.option("--local-routing", is_flag=True, help="Use local text routing even when a model is configured.")
@click.option("--poll-interval", default=0.2, type=click.FloatRange(min=0.1), show_default=True)
@click.option("--concurrency", envvar="CHAT_WORKER_CONCURRENCY", default=4, type=click.IntRange(1, 8),
              show_default=True, help="Maximum simultaneous PostgreSQL chat turns per worker.")
@with_appcontext
def run_worker(once, local_routing, poll_interval, concurrency):
    """Run the text-support turn queue."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("app").setLevel(logging.INFO)
    application = current_app._get_current_object()
    if once or engine_for(application).dialect.name != "postgresql":
        concurrency = 1
    with ExitStack() as stack:
        graphs = []
        for _ in range(concurrency):
            # Each slot exclusively owns its saver connection, graph and model callbacks.
            checkpointer = stack.enter_context(checkpoint_store(application))
            classifier = None if local_routing else model_router(application.config)
            composer = (reply_composer(application.config)
                        if not local_routing and application.config.get("CHAT_MODEL_COMPOSE") else None)
            advisor = model_advisor(application.config) if classifier else None
            graphs.append(build_graph(checkpointer, classifier, composer, advisor))
        if not once and application.config["RAG_ENABLED"]:
            from ..embeddings import embed_query, rerank
            # Warm both local encoders before advertising readiness.
            embed_query("配送")
            rerank("配送", ["配送说明"])
        click.echo("Text support worker ready. Classifier: " + ("configured model" if classifier else "local routing")
                   + f". Concurrency: {concurrency}")
        if once:
            process_one(application, graphs[0])
            return
        run_queue(application, graphs, poll_interval)
