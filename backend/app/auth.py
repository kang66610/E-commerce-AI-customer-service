from functools import wraps
import secrets
from uuid import UUID

from flask import Blueprint, abort, current_app, g, request, session
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from werkzeug.security import check_password_hash

from .db import get_db
from .models import User

auth = Blueprint("auth", __name__, url_prefix="/api/v1/auth")


class Credentials(BaseModel):
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def rotate_csrf() -> str:
    token = secrets.token_urlsafe(32)
    session["csrf_token"] = token
    return token


def check_csrf():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.path.startswith("/api/v1/"):
        expected = session.get("csrf_token", "")
        submitted = request.headers.get("X-CSRF-Token", "")
        if not expected or not submitted.isascii() or not secrets.compare_digest(expected, submitted):
            abort(403, description="请求校验已失效，请刷新页面后重试。")


def serialize_user(user: User) -> dict:
    return {"id": str(user.id), "display_name": user.display_name, "role": user.role}


def require_roles(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user_id = session.get("user_id")
            user = get_db().get(User, UUID(user_id)) if user_id else None
            if user is None or not user.is_active:
                if user_id:
                    session.clear()
                abort(401, description="请先登录。")
            if roles and user.role not in roles:
                abort(403, description="当前账号无权访问此功能。")
            g.user = user
            return view(*args, **kwargs)

        return wrapped

    return decorator


@auth.get("/csrf")
def csrf():
    return {"csrf_token": session.get("csrf_token") or rotate_csrf()}


def establish_session(user: User) -> dict:
    session.clear()
    session.permanent = True
    session["user_id"] = str(user.id)
    return {"user": serialize_user(user), "csrf_token": rotate_csrf()}


@auth.post("/login")
def login():
    try:
        credentials = Credentials.model_validate(request.get_json(silent=True))
    except ValidationError:
        abort(400, description="请输入有效的账号和密码。")
    name = credentials.login_name.strip().lower()
    user = get_db().scalar(select(User).where(User.login_name == name))
    password_hash = user.password_hash if user else current_app.extensions["dummy_password_hash"]
    matches = check_password_hash(password_hash, credentials.password)
    if not matches or user is None or not user.is_active:
        abort(401, description="账号或密码错误。")
    return establish_session(user)


@auth.get("/me")
@require_roles()
def me():
    return {"user": serialize_user(g.user)}


@auth.post("/logout")
def logout():
    session.clear()
    return "", 204
