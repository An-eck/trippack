"""Підключення до PostgreSQL. Принцип Database per Service: кожен сервіс має власну схему
та власного користувача БД з правами лише на свою схему (див. infra/postgres/init.sql)."""
import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, DeclarativeBase

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./local.db")
DB_SCHEMA = os.getenv("DB_SCHEMA")  # напр. "packing"; для sqlite не використовується

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)

if DB_SCHEMA and not DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_search_path(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute(f'SET search_path TO "{DB_SCHEMA}"')
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
