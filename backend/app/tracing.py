"""Attempt-scoped measurements. Never capture call arguments, outputs or exception text."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import Lock
import logging
from time import monotonic

from sqlalchemy.orm import Session

from .models import TraceAttempt

_current = ContextVar("support_trace", default=None)
_parent = ContextVar("support_span", default=None)


@contextmanager
def attempt(engine, claim):
    spans = [{"name": "queue", "ms": claim.queued_ms, "offset_ms": -claim.queued_ms, "status": "ok"}]
    state = {"start": monotonic(), "spans": spans, "lock": Lock(), "error": None, "outcome": "completed"}
    token = _current.set(state)
    try:
        yield state
    except Exception as error:
        state.update(error=type(error).__name__, outcome="failed")
        raise
    finally:
        _current.reset(token)
        try:
            with Session(engine) as db, db.begin():
                row = db.get(TraceAttempt, (claim.turn_id, claim.attempt_no), with_for_update=True)
                if row and row.outcome == "running":
                    row.spans, row.error, row.outcome = spans, state["error"], state["outcome"]
                    row.issue = row.outcome != "completed" or any(
                        s["status"] in {"error", "NO_EVIDENCE", "UNAVAILABLE", "timeout", "failed", "fallback"}
                        for s in spans)
        except Exception as error:
            logging.getLogger(__name__).warning("Trace write failed turn=%s error=%s", claim.turn_id, type(error).__name__)


@contextmanager
def span(name):
    scope = _current.get()
    if scope is None:
        yield {}
        return
    start = monotonic()
    row = {"name": name, "status": "ok", "offset_ms": round((start - scope["start"]) * 1000),
           "parent": _parent.get()}
    with scope["lock"]:
        token = _parent.set(len(scope["spans"]))
        scope["spans"].append(row)
    try:
        yield row
    except Exception as error:
        row.update(status="error", error=type(error).__name__)
        raise
    finally:
        row["ms"] = round((monotonic() - start) * 1000)
        _parent.reset(token)


def tool_event(name, ms, status, attempts):
    scope = _current.get()
    if scope:
        with scope["lock"]:
            scope["spans"].append({"name": "tool." + name, "status": status, "attempts": attempts,
                                   "ms": ms, "offset_ms": round((monotonic() - scope["start"]) * 1000) - ms,
                                   "parent": _parent.get()})


def measured(name):
    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            with span(name) as entry:
                value = fn(*args, **kwargs)
                if name == "router":
                    trace = value.get("trace", {})
                    entry["router"] = trace.get("router")
                    entry["intents"] = trace.get("intents", [])
                    if entry["router"] == "fallback":
                        entry["status"] = "fallback"
                elif name == "retrieval":
                    items, meta = value
                    entry.update(mode=meta.get("mode"), status="ok" if items else "NO_EVIDENCE",
                                 articles=[r["article_key"] for r in items],
                                 versions=[r["version_id"] for r in items if r.get("version_id")],
                                 diagnostics=meta.get("diagnostics"), timings=meta.get("timings"), focused=meta.get("focused", False))
                elif isinstance(value, dict) and value.get("results"):
                    entry["status"] = value["results"][-1].get("status", "ok")
                return value
        return call
    return decorate
