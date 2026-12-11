from flask import current_app, g
from sqlalchemy.orm import DeclarativeBase, Session


class Base(DeclarativeBase):
    pass


def get_db() -> Session:
    if "db" not in g:
        g.db = Session(current_app.extensions["db_engine"])
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()
