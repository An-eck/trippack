"""packing-service — сервіс управління поїздками та списками речей (обов'язковий сервіс «b»).
Обов'язкові функції: поїздки, списки речей, CRUD речей, категорія речі, позначка «спаковано».
Необов'язкові функції (ПЗ4): копіювання списку з попередньої поїздки, шаблони списків,
автоматичне додавання речей за типом поїздки (через catalog-service), позначка «не знадобилося»
після поїздки, спільний доступ до списку для інших користувачів. Події публікуються в RabbitMQ."""
import os
from datetime import date, datetime, timezone

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, func, or_, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from .db import Base, engine, get_db
from .events import publish
from .metrics import setup_metrics
from .security import CurrentUser, get_current_user

SERVICE = "packing-service"
CATALOG_URL = os.getenv("CATALOG_URL", "http://catalog:8000")


class Trip(Base):
    __tablename__ = "trips"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(128))
    destination: Mapped[str] = mapped_column(String(128), default="")
    trip_type: Mapped[str] = mapped_column(String(32), default="city")
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    items: Mapped[list["Item"]] = relationship(back_populates="trip", cascade="all, delete-orphan", order_by="Item.id")
    shares: Mapped[list["Share"]] = relationship(back_populates="trip", cascade="all, delete-orphan")


class Item(Base):
    __tablename__ = "items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(32), default="other")
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    packed: Mapped[bool] = mapped_column(Boolean, default=False)
    used: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # заповнюється після поїздки
    added_by: Mapped[int] = mapped_column(Integer)
    trip: Mapped[Trip] = relationship(back_populates="items")


class Share(Base):
    __tablename__ = "shares"
    __table_args__ = (UniqueConstraint("trip_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    can_edit: Mapped[bool] = mapped_column(Boolean, default=True)
    trip: Mapped[Trip] = relationship(back_populates="shares")


TRIP_TYPES = {"beach", "business", "hiking", "ski", "city", "camping"}
CATEGORIES = {"clothes", "tech", "documents", "hygiene", "medicine", "food", "gear", "other"}


# ---------- схеми ----------
class TripIn(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    destination: str = ""
    trip_type: str = "city"
    start_date: date | None = None
    end_date: date | None = None
    is_template: bool = False
    auto_fill: bool = False  # автоматично додати рекомендовані речі за типом поїздки


class TripUpdate(BaseModel):
    title: str | None = None
    destination: str | None = None
    trip_type: str | None = None
    start_date: date | None = None
    end_date: date | None = None


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    category: str = "other"
    quantity: int = Field(1, ge=1, le=99)


class ItemUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    quantity: int | None = Field(None, ge=1, le=99)
    packed: bool | None = None
    used: bool | None = None


class ItemOut(BaseModel):
    id: int
    name: str
    category: str
    quantity: int
    packed: bool
    used: bool | None
    model_config = {"from_attributes": True}


class TripOut(BaseModel):
    id: int
    owner_id: int
    title: str
    destination: str
    trip_type: str
    start_date: date | None
    end_date: date | None
    is_template: bool
    items_total: int
    items_packed: int
    progress: float


class TripDetail(TripOut):
    items: list[ItemOut]
    can_edit: bool


class ShareIn(BaseModel):
    username: str
    can_edit: bool = True


# ---------- допоміжні ----------
def trip_out(t: Trip) -> dict:
    total = len(t.items); packed = sum(1 for i in t.items if i.packed)
    return dict(id=t.id, owner_id=t.owner_id, title=t.title, destination=t.destination, trip_type=t.trip_type,
                start_date=t.start_date, end_date=t.end_date, is_template=t.is_template,
                items_total=total, items_packed=packed, progress=round(packed / total * 100, 1) if total else 0.0)


def access(db: Session, trip_id: int, user: CurrentUser, edit: bool = False) -> Trip:
    t = db.get(Trip, trip_id)
    if not t:
        raise HTTPException(404, "Trip not found")
    if t.owner_id == user.id or user.is_admin:
        return t
    share = next((s for s in t.shares if s.user_id == user.id), None)
    if not share or (edit and not share.can_edit):
        raise HTTPException(403, "No access to this trip")
    return t


def validate(trip_type: str | None = None, category: str | None = None):
    if trip_type is not None and trip_type not in TRIP_TYPES:
        raise HTTPException(422, f"trip_type must be one of {sorted(TRIP_TYPES)}")
    if category is not None and category not in CATEGORIES:
        raise HTTPException(422, f"category must be one of {sorted(CATEGORIES)}")


def days(t: Trip) -> int:
    if t.start_date and t.end_date:
        return max(1, (t.end_date - t.start_date).days + 1)
    return 3


def fetch_suggestions(t: Trip, token: str) -> list[dict]:
    """Синхронний запит до catalog-service (REST) — рекомендовані речі для типу поїздки."""
    try:
        r = httpx.get(f"{CATALOG_URL}/recommendations", params={"trip_type": t.trip_type, "days": days(t), "essential_only": True},
                      headers={"Authorization": token}, timeout=3)
        r.raise_for_status()
        return r.json()["items"]
    except Exception:
        return []


def emit(event: str, t: Trip, **extra):
    publish(event, {"trip_id": t.id, "owner_id": t.owner_id, "trip_type": t.trip_type, **extra}, SERVICE)


# ---------- застосунок ----------
app = FastAPI(title="TripPack packing-service", version="1.0.0", root_path=os.getenv("ROOT_PATH", ""))
setup_metrics(app, SERVICE)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(engine)


@app.get("/trips", response_model=list[TripOut], tags=["trips"])
def list_trips(templates: bool = False, q: str | None = None, trip_type: str | None = None,
               user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    shared_ids = select(Share.trip_id).where(Share.user_id == user.id)
    stmt = select(Trip).where(or_(Trip.owner_id == user.id, Trip.id.in_(shared_ids)), Trip.is_template.is_(templates))
    if q:
        stmt = stmt.where(or_(Trip.title.ilike(f"%{q}%"), Trip.destination.ilike(f"%{q}%")))
    if trip_type:
        stmt = stmt.where(Trip.trip_type == trip_type)
    return [trip_out(t) for t in db.scalars(stmt.order_by(Trip.start_date.desc().nullslast(), Trip.id.desc()))]


@app.post("/trips", response_model=TripDetail, status_code=201, tags=["trips"])
def create_trip(data: TripIn, authorization: str = Header(...), user: CurrentUser = Depends(get_current_user),
                db: Session = Depends(get_db)):
    validate(trip_type=data.trip_type)
    t = Trip(owner_id=user.id, **data.model_dump(exclude={"auto_fill"}))
    db.add(t); db.flush()
    if data.auto_fill:
        for s in fetch_suggestions(t, authorization):
            db.add(Item(trip_id=t.id, name=s["name"], category=s["category"], quantity=s.get("quantity", 1), added_by=user.id))
    db.commit(); db.refresh(t)
    emit("trip.created", t, items=len(t.items), auto_filled=data.auto_fill)
    return {**trip_out(t), "items": t.items, "can_edit": True}


@app.get("/trips/{trip_id}", response_model=TripDetail, tags=["trips"])
def get_trip(trip_id: int, category: str | None = Query(None), packed: bool | None = None,
             user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user)
    items = [i for i in t.items if (category is None or i.category == category) and (packed is None or i.packed == packed)]
    can_edit = t.owner_id == user.id or user.is_admin or any(s.user_id == user.id and s.can_edit for s in t.shares)
    return {**trip_out(t), "items": items, "can_edit": can_edit}


@app.patch("/trips/{trip_id}", response_model=TripOut, tags=["trips"])
def update_trip(trip_id: int, data: TripUpdate, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user, edit=True)
    validate(trip_type=data.trip_type)
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(t, k, v)
    db.commit(); db.refresh(t)
    return trip_out(t)


@app.delete("/trips/{trip_id}", status_code=204, tags=["trips"])
def delete_trip(trip_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user)
    if t.owner_id != user.id and not user.is_admin:
        raise HTTPException(403, "Only owner can delete the trip")
    emit("trip.deleted", t)
    db.delete(t); db.commit()


# ----- речі -----
@app.post("/trips/{trip_id}/items", response_model=ItemOut, status_code=201, tags=["items"])
def add_item(trip_id: int, data: ItemIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user, edit=True)
    validate(category=data.category)
    it = Item(trip_id=t.id, added_by=user.id, **data.model_dump())
    db.add(it); db.commit(); db.refresh(it)
    emit("item.added", t, item=it.name, category=it.category)
    return it


@app.patch("/trips/{trip_id}/items/{item_id}", response_model=ItemOut, tags=["items"])
def update_item(trip_id: int, item_id: int, data: ItemUpdate, user: CurrentUser = Depends(get_current_user),
                db: Session = Depends(get_db)):
    t = access(db, trip_id, user, edit=True)
    it = db.get(Item, item_id)
    if not it or it.trip_id != t.id:
        raise HTTPException(404, "Item not found")
    validate(category=data.category)
    was_packed = it.packed
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(it, k, v)
    db.commit(); db.refresh(it)
    if data.packed is not None and data.packed != was_packed:
        emit("item.packed" if it.packed else "item.unpacked", t, item=it.name, category=it.category)
    if data.used is not None:
        emit("item.usage_marked", t, item=it.name, category=it.category, used=it.used)
    if all(i.packed for i in t.items) and t.items:
        emit("trip.fully_packed", t, items=len(t.items))
    return it


@app.delete("/trips/{trip_id}/items/{item_id}", status_code=204, tags=["items"])
def delete_item(trip_id: int, item_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user, edit=True)
    it = db.get(Item, item_id)
    if not it or it.trip_id != t.id:
        raise HTTPException(404, "Item not found")
    db.delete(it); db.commit()


@app.post("/trips/{trip_id}/pack-all", response_model=TripOut, tags=["items"])
def pack_all(trip_id: int, packed: bool = True, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user, edit=True)
    for i in t.items:
        i.packed = packed
    db.commit(); db.refresh(t)
    if packed and t.items:
        emit("trip.fully_packed", t, items=len(t.items))
    return trip_out(t)


# ----- необов'язкові функції -----
class CopyIn(BaseModel):
    title: str
    destination: str = ""
    start_date: date | None = None
    end_date: date | None = None
    only_used: bool = False  # копіювати лише речі, які знадобились у минулій поїздці


@app.post("/trips/{trip_id}/copy", response_model=TripDetail, status_code=201, tags=["optional"])
def copy_trip(trip_id: int, data: CopyIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Копіювання списку з попередньої поїздки або створення поїздки з шаблону."""
    src = access(db, trip_id, user)
    t = Trip(owner_id=user.id, title=data.title, destination=data.destination, trip_type=src.trip_type,
             start_date=data.start_date, end_date=data.end_date)
    db.add(t); db.flush()
    for i in src.items:
        if data.only_used and i.used is False:
            continue
        db.add(Item(trip_id=t.id, name=i.name, category=i.category, quantity=i.quantity, added_by=user.id))
    db.commit(); db.refresh(t)
    emit("trip.created", t, items=len(t.items), copied_from=src.id)
    return {**trip_out(t), "items": t.items, "can_edit": True}


@app.post("/trips/{trip_id}/save-as-template", response_model=TripOut, status_code=201, tags=["optional"])
def save_template(trip_id: int, title: str | None = None, user: CurrentUser = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    src = access(db, trip_id, user)
    t = Trip(owner_id=user.id, title=title or f"Шаблон: {src.title}", trip_type=src.trip_type, is_template=True)
    db.add(t); db.flush()
    for i in src.items:
        db.add(Item(trip_id=t.id, name=i.name, category=i.category, quantity=i.quantity, added_by=user.id))
    db.commit(); db.refresh(t)
    return trip_out(t)


@app.post("/trips/{trip_id}/autofill", response_model=TripDetail, tags=["optional"])
def autofill(trip_id: int, authorization: str = Header(...), user: CurrentUser = Depends(get_current_user),
             db: Session = Depends(get_db)):
    """Автоматично додає рекомендовані catalog-service речі, яких ще немає у списку."""
    t = access(db, trip_id, user, edit=True)
    have = {i.name.lower() for i in t.items}
    added = 0
    for s in fetch_suggestions(t, authorization):
        if s["name"].lower() not in have:
            db.add(Item(trip_id=t.id, name=s["name"], category=s["category"], quantity=s.get("quantity", 1), added_by=user.id))
            added += 1
    db.commit(); db.refresh(t)
    emit("trip.autofilled", t, added=added)
    return {**trip_out(t), "items": t.items, "can_edit": True}


@app.get("/trips/{trip_id}/shares", tags=["optional"])
def list_shares(trip_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user)
    return [{"user_id": s.user_id, "can_edit": s.can_edit} for s in t.shares]


@app.post("/trips/{trip_id}/shares", status_code=201, tags=["optional"])
def share_trip(trip_id: int, data: ShareIn, authorization: str = Header(...), user: CurrentUser = Depends(get_current_user),
               db: Session = Depends(get_db)):
    """Спільний доступ: власник ділиться списком з іншим користувачем (пошук за логіном в auth-service)."""
    t = access(db, trip_id, user)
    if t.owner_id != user.id:
        raise HTTPException(403, "Only owner can share the trip")
    auth_url = os.getenv("AUTH_URL", "http://auth:8000")
    try:
        r = httpx.get(f"{auth_url}/users/lookup/{data.username}", headers={"Authorization": authorization}, timeout=3)
    except httpx.HTTPError:
        raise HTTPException(503, "auth-service unavailable")
    if r.status_code == 404:
        raise HTTPException(404, "User not found")
    target = r.json()
    if target["id"] == user.id:
        raise HTTPException(400, "Cannot share with yourself")
    existing = next((s for s in t.shares if s.user_id == target["id"]), None)
    if existing:
        existing.can_edit = data.can_edit
    else:
        db.add(Share(trip_id=t.id, user_id=target["id"], can_edit=data.can_edit))
    db.commit()
    emit("trip.shared", t, with_user=target["id"])
    return {"trip_id": t.id, "user_id": target["id"], "username": target["username"], "can_edit": data.can_edit}


@app.delete("/trips/{trip_id}/shares/{user_id}", status_code=204, tags=["optional"])
def unshare(trip_id: int, user_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = access(db, trip_id, user)
    if t.owner_id != user.id:
        raise HTTPException(403, "Only owner can manage sharing")
    for s in list(t.shares):
        if s.user_id == user_id:
            db.delete(s)
    db.commit()


@app.get("/stats/me", tags=["optional"])
def my_stats(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Короткий підсумок для головної сторінки фронтенду."""
    trips = db.scalar(select(func.count(Trip.id)).where(Trip.owner_id == user.id, Trip.is_template.is_(False))) or 0
    items = db.scalar(select(func.count(Item.id)).join(Trip).where(Trip.owner_id == user.id, Trip.is_template.is_(False))) or 0
    packed = db.scalar(select(func.count(Item.id)).join(Trip).where(Trip.owner_id == user.id, Item.packed.is_(True), Trip.is_template.is_(False))) or 0
    return {"trips": trips, "items": items, "packed": packed}
