from datetime import timedelta
import os
from pathlib import Path
import secrets
from uuid import uuid4

from dotenv import load_dotenv
from flask import Flask, g, request
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash

from .admin import admin
from .analytics import analytics
from .api import api
from .auth import auth, check_csrf
from .chat.api import chat
from .evaluation import evaluate_support, export_support_evidence, import_support_labels
from .db import close_db, get_db
from .knowledge import knowledge_admin
from .preferences import preferences
from .quality import evaluate_rag, quality
from .rag import reindex_kb
from .rag_setup import setup_rag
from .catalog_3c import enrich_catalog
from .market import seed_market
from .seed import seed_demo
from .seed_operations import seed_operations
from .store import store
from .tickets.api import customer_tickets, staff_tickets
from .tools import admin_tools
from .vision_setup import setup_vision


def create_app(config=None):
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    application = Flask(__name__)
    application.config.from_mapping(
        DATABASE_URL=os.environ.get("DATABASE_URL"),
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        DEMO_PASSWORD=os.environ.get("DEMO_PASSWORD"),
        CHAT_MODEL=os.environ.get("CHAT_MODEL"),
        CHAT_MODEL_COMPOSE=os.environ.get("CHAT_MODEL_COMPOSE") == "1",
        CHAT_MODEL_CACHED_CNY_PER_M=os.environ.get("CHAT_MODEL_CACHED_CNY_PER_M"),
        CHAT_MODEL_INPUT_CNY_PER_M=os.environ.get("CHAT_MODEL_INPUT_CNY_PER_M"),
        CHAT_MODEL_OUTPUT_CNY_PER_M=os.environ.get("CHAT_MODEL_OUTPUT_CNY_PER_M"),
        VISION_MODEL_CACHED_CNY_PER_M=os.environ.get("VISION_MODEL_CACHED_CNY_PER_M"),
        VISION_MODEL_INPUT_CNY_PER_M=os.environ.get("VISION_MODEL_INPUT_CNY_PER_M"),
        VISION_MODEL_OUTPUT_CNY_PER_M=os.environ.get("VISION_MODEL_OUTPUT_CNY_PER_M"),
        CHAT_MODEL_API_KEY=os.environ.get("CHAT_MODEL_API_KEY"),
        CHAT_MODEL_BASE_URL=os.environ.get("CHAT_MODEL_BASE_URL"),
        CHAT_MODEL_THINKING=os.environ.get("CHAT_MODEL_THINKING"),
        VISION_MODEL=os.environ.get("VISION_MODEL"),
        ALLOW_REMOTE_IMAGES=os.environ.get("ALLOW_REMOTE_IMAGES") == "1",
        MODEL_OFFLINE=os.environ.get("MODEL_OFFLINE") == "1",
        EASYPOST_API_KEY=os.environ.get("EASYPOST_API_KEY"),
        STRIPE_API_KEY=os.environ.get("STRIPE_API_KEY"),
        VISION_MODEL_DIR=os.environ.get("VISION_MODEL_DIR") or str(Path(__file__).resolve().parents[2] / ".runtime" / "vision-clip"),
        RAG_ENABLED=os.environ.get("RAG_ENABLED", "1") != "0",
        RAG_QUERY_REWRITE=os.environ.get("RAG_QUERY_REWRITE", "1") != "0",
        RAG_LOG_ENABLED=True,
        RAG_EMBEDDING_MODEL_DIR=os.environ.get("RAG_EMBEDDING_MODEL_DIR")
        or str(Path(__file__).resolve().parents[2] / ".runtime" / "rag-bge-m3"),
        RAG_RERANKER_MODEL_DIR=os.environ.get("RAG_RERANKER_MODEL_DIR")
        or str(Path(__file__).resolve().parents[2] / ".runtime" / "rag-bge-reranker"),
        RAG_TOP_K=20,
        RAG_RRF_K=60,
        RAG_RERANK_TOP_N=10,
        RAG_MIN_RERANK_SCORE=0.25,
        RAG_MIN_VECTOR_SCORE=0.3,
        RAG_STALE_DAYS=180,
        SESSION_COOKIE_NAME="store_support_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
        SESSION_REFRESH_EACH_REQUEST=False,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if config:
        application.config.from_mapping(config)
    if application.config["MODEL_OFFLINE"]:
        application.config.update(CHAT_MODEL=None, CHAT_MODEL_API_KEY=None, VISION_MODEL=None,
                                  RAG_QUERY_REWRITE=False, ALLOW_REMOTE_IMAGES=False)
    for name in ("SECRET_KEY", "DATABASE_URL"):
        if not application.config[name]:
            raise RuntimeError(f"Set {name} in the project .env or process environment.")

    application.extensions["db_engine"] = create_engine(application.config["DATABASE_URL"], pool_pre_ping=True)
    application.extensions["dummy_password_hash"] = generate_password_hash(secrets.token_urlsafe(32))
    application.teardown_appcontext(close_db)
    application.register_blueprint(auth)
    application.register_blueprint(api)
    application.register_blueprint(quality)
    application.cli.add_command(evaluate_rag)
    application.register_blueprint(admin)
    application.register_blueprint(analytics)
    application.register_blueprint(knowledge_admin)
    application.register_blueprint(preferences)
    application.register_blueprint(chat)
    application.register_blueprint(customer_tickets)
    application.register_blueprint(staff_tickets)
    application.register_blueprint(admin_tools)
    application.register_blueprint(store)
    application.cli.add_command(seed_demo)
    application.cli.add_command(enrich_catalog)
    application.cli.add_command(seed_market)
    application.cli.add_command(seed_operations)
    application.cli.add_command(evaluate_support)
    application.cli.add_command(export_support_evidence)
    application.cli.add_command(import_support_labels)
    application.cli.add_command(setup_vision)
    application.cli.add_command(setup_rag)
    application.cli.add_command(reindex_kb)
    from .chat.worker import run_worker

    application.cli.add_command(run_worker)

    @application.before_request
    def prepare_request():
        g.request_id = str(uuid4())
        check_csrf()

    @application.after_request
    def response_headers(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Request-ID"] = g.request_id
        return response

    @application.errorhandler(HTTPException)
    def http_error(error):
        codes = {400: "INVALID_REQUEST", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 409: "CONFLICT"}
        return {
            "error": {"code": codes.get(error.code, "HTTP_ERROR"), "message": error.description},
            "request_id": g.request_id,
        }, error.code

    @application.errorhandler(OperationalError)
    def database_unavailable(error):
        application.logger.error("Database unavailable (request %s)", g.request_id)
        return {
            "error": {"code": "UNAVAILABLE", "message": "服务暂不可用，请稍后重试。"},
            "request_id": g.request_id,
        }, 503

    @application.errorhandler(IntegrityError)
    def conflicting_record(error):
        get_db().rollback()
        return {
            "error": {"code": "CONFLICT", "message": "编号已被使用，或记录已变更。请检查后重试。"},
            "request_id": g.request_id,
        }, 409

    return application
