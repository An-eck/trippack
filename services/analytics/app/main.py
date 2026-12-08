"""analytics-service — сервіс аналітики та звітів (додатковий сервіс «d», ПЗ5).
Не має синхронних залежностей: усі дані отримує подіями з RabbitMQ (черга analytics.events)
і зберігає у власній схемі. Функції: статистика поїздок користувача, частота використання категорій,
речі, які брали, але не використали (рекомендації щодо оптимізації списку), загальна статистика для адміністратора."""
import os
from collections import Counter
from datetime import datetime, timezone

from fastapi import Depends, FastAPI
from sqlalchemy import Boolean, DateTime, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base, SessionLocal, engine, get_db
from .events import start_consumer
from .metrics import setup_metrics
from .security import CurrentUser, get_current_user, require_admin

SERVICE = "analytics-service"


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(48), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    trip_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trip_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    item: Mapped[str | None] = mapped_column(String(128), nullable=True)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    used: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def handle(event: dict) -> None:
    d = event.get("data", {})
    db = SessionLocal()
    try:
        db.add(Event(type=event["type"], user_id=d.get("owner_id") or d.get("user_id"), trip_id=d.get("trip_id"),
                     trip_type=d.get("trip_type"), item=d.get("item"), category=d.get("category"), used=d.get("used"),
                     occurred_at=datetime.fromisoformat(event.get("occurred_at", datetime.now(timezone.utc).isoformat()))))
        db.commit()
    finally:
        db.close()


app = FastAPI(title="TripPack analytics-service", version="1.0.0", root_path=os.getenv("ROOT_PATH", ""))
setup_metrics(app, SERVICE)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(engine)
    if os.getenv("DISABLE_CONSUMER") != "1":
        start_consumer("analytics.events", ["trip.*", "item.*", "user.*"], handle)


def build_report(rows: list[Event]) -> dict:
    trips = {e.trip_id for e in rows if e.type == "trip.created"}
    deleted = {e.trip_id for e in rows if e.type == "trip.deleted"}
    by_type = Counter(e.trip_type for e in rows if e.type == "trip.created")
    added = Counter(e.category for e in rows if e.type == "item.added" and e.category)
    packed = Counter(e.category for e in rows if e.type == "item.packed" and e.category)
    usage = {}
    for e in rows:
        if e.type == "item.usage_marked" and e.item:
            usage[(e.trip_id, e.item)] = e  # остання позначка для речі в поїздці
    unused = Counter(e.item for e in usage.values() if e.used is False)
    used = Counter(e.item for e in usage.values() if e.used is True)
    tips = [f"«{name}» не знадобилась у {cnt} поїздках — можна не брати наступного разу"
            for name, cnt in unused.most_common(5) if cnt >= 1 and used.get(name, 0) < cnt]
    return {
        "trips_created": len(trips - deleted),
        "trips_by_type": dict(by_type),
        "fully_packed_trips": len({e.trip_id for e in rows if e.type == "trip.fully_packed"}),
        "items_added_by_category": dict(added),
        "items_packed_by_category": dict(packed),
        "most_unused_items": unused.most_common(10),
        "optimization_tips": tips,
    }


@app.get("/report/me", tags=["analytics"])
def my_report(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Event).where(Event.user_id == user.id).order_by(Event.id)).all()
    return {"user_id": user.id, **build_report(rows)}


@app.get("/report/activity", tags=["analytics"])
def activity(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Кількість подій користувача по днях — для графіка активності."""
    rows = db.scalars(select(Event).where(Event.user_id == user.id)).all()
    per_day = Counter(e.occurred_at.date().isoformat() for e in rows)
    return [{"day": d, "events": n} for d, n in sorted(per_day.items())]


@app.get("/report/global", tags=["admin"])
def global_report(_: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(Event).order_by(Event.id)).all()
    users = db.scalar(select(func.count(func.distinct(Event.user_id))).where(Event.type == "user.registered")) or 0
    return {"registered_users": users, "events_total": len(rows), **build_report(rows)}
