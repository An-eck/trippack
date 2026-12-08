"""catalog-service — сервіс категоризації речей (обов'язковий сервіс «c»).
Функції: довідник категорій речей і типів поїздок, класифікація речей за типами поїздок,
рекомендований набір речей для типу поїздки з урахуванням тривалості (для автоматичного
додавання до списку), фільтрація за категоріями. Адміністратор керує довідником."""
import math
import os

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base, SessionLocal, engine, get_db
from .metrics import setup_metrics
from .security import CurrentUser, get_current_user, require_admin

SERVICE = "catalog-service"


class Category(Base):
    __tablename__ = "categories"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str] = mapped_column(String(8), default="")


class TripType(Base):
    __tablename__ = "trip_types"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(64))


class CatalogItem(Base):
    __tablename__ = "catalog_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    category: Mapped[str] = mapped_column(ForeignKey("categories.code"))
    per_days: Mapped[int] = mapped_column(Integer, default=0)  # 0 — одна штука на поїздку; N — 1 шт. на кожні N днів


class Rule(Base):
    """Відповідність «тип поїздки → річ». essential = обов'язкова річ."""
    __tablename__ = "rules"
    __table_args__ = (UniqueConstraint("trip_type", "item_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_type: Mapped[str] = mapped_column(ForeignKey("trip_types.code"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("catalog_items.id", ondelete="CASCADE"))
    essential: Mapped[bool] = mapped_column(Boolean, default=True)


SEED_CATEGORIES = [("clothes", "Одяг", "👕"), ("tech", "Техніка", "🔌"), ("documents", "Документи", "📄"),
                   ("hygiene", "Гігієна", "🧴"), ("medicine", "Аптечка", "💊"), ("food", "Їжа", "🍫"),
                   ("gear", "Спорядження", "🎒"), ("other", "Інше", "📦")]
SEED_TYPES = [("beach", "Відпочинок на морі"), ("business", "Ділова поїздка"), ("hiking", "Похід"),
              ("ski", "Гірськолижний курорт"), ("city", "Міська поїздка"), ("camping", "Кемпінг")]
SEED_ITEMS = {  # назва: (категорія, per_days, [типи поїздок])
    "Паспорт": ("documents", 0, ["beach", "business", "hiking", "ski", "city", "camping"]),
    "Квитки / бронювання": ("documents", 0, ["beach", "business", "ski", "city"]),
    "Страховка": ("documents", 0, ["beach", "hiking", "ski", "camping"]),
    "Банківська картка": ("documents", 0, ["beach", "business", "hiking", "ski", "city", "camping"]),
    "Телефон і зарядка": ("tech", 0, ["beach", "business", "hiking", "ski", "city", "camping"]),
    "Павербанк": ("tech", 0, ["hiking", "ski", "city", "camping"]),
    "Ноутбук": ("tech", 0, ["business"]),
    "Перехідник для розетки": ("tech", 0, ["business", "city", "beach"]),
    "Футболка": ("clothes", 2, ["beach", "hiking", "city", "camping"]),
    "Білизна": ("clothes", 1, ["beach", "business", "hiking", "ski", "city", "camping"]),
    "Шкарпетки": ("clothes", 1, ["beach", "business", "hiking", "ski", "city", "camping"]),
    "Купальник / плавки": ("clothes", 0, ["beach"]),
    "Сорочка": ("clothes", 2, ["business"]),
    "Костюм": ("clothes", 0, ["business"]),
    "Термобілизна": ("clothes", 0, ["ski", "hiking"]),
    "Гірськолижна куртка": ("clothes", 0, ["ski"]),
    "Дощовик": ("clothes", 0, ["hiking", "camping", "city"]),
    "Зубна щітка і паста": ("hygiene", 0, ["beach", "business", "hiking", "ski", "city", "camping"]),
    "Сонцезахисний крем": ("hygiene", 0, ["beach", "ski", "hiking"]),
    "Дезодорант": ("hygiene", 0, ["beach", "business", "city", "ski"]),
    "Аптечка базова": ("medicine", 0, ["hiking", "camping", "ski", "beach"]),
    "Пластирі": ("medicine", 0, ["hiking", "camping", "city"]),
    "Намет": ("gear", 0, ["camping", "hiking"]),
    "Спальник": ("gear", 0, ["camping", "hiking"]),
    "Ліхтарик": ("gear", 0, ["camping", "hiking"]),
    "Рюкзак": ("gear", 0, ["hiking", "camping"]),
    "Маска для лиж": ("gear", 0, ["ski"]),
    "Пляжний рушник": ("other", 0, ["beach"]),
    "Сонцезахисні окуляри": ("other", 0, ["beach", "ski"]),
    "Перекус у дорогу": ("food", 0, ["hiking", "camping", "city"]),
    "Пляшка для води": ("food", 0, ["hiking", "camping", "ski"]),
}


def seed():
    db = SessionLocal()
    try:
        if db.scalar(select(Category.code).limit(1)):
            return
        db.add_all(Category(code=c, title=t, icon=i) for c, t, i in SEED_CATEGORIES)
        db.add_all(TripType(code=c, title=t) for c, t in SEED_TYPES)
        db.flush()
        for name, (cat, per_days, types) in SEED_ITEMS.items():
            it = CatalogItem(name=name, category=cat, per_days=per_days); db.add(it); db.flush()
            db.add_all(Rule(trip_type=t, item_id=it.id, essential=cat in ("documents", "medicine") or t != "city") for t in types)
        db.commit()
    finally:
        db.close()


class CatalogItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    category: str
    per_days: int = Field(0, ge=0, le=30)
    trip_types: list[str] = []


app = FastAPI(title="TripPack catalog-service", version="1.0.0", root_path=os.getenv("ROOT_PATH", ""))
setup_metrics(app, SERVICE)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(engine)
    seed()


@app.get("/categories", tags=["catalog"])
def categories(db: Session = Depends(get_db)):
    return [{"code": c.code, "title": c.title, "icon": c.icon} for c in db.scalars(select(Category))]


@app.get("/trip-types", tags=["catalog"])
def trip_types(db: Session = Depends(get_db)):
    return [{"code": t.code, "title": t.title} for t in db.scalars(select(TripType))]


@app.get("/items", tags=["catalog"])
def items(category: str | None = None, trip_type: str | None = None, q: str | None = None,
          db: Session = Depends(get_db)):
    """Фільтрація довідника речей за категорією, типом поїздки та підрядком назви."""
    stmt = select(CatalogItem)
    if category:
        stmt = stmt.where(CatalogItem.category == category)
    if trip_type:
        stmt = stmt.where(CatalogItem.id.in_(select(Rule.item_id).where(Rule.trip_type == trip_type)))
    if q:
        stmt = stmt.where(CatalogItem.name.ilike(f"%{q}%"))
    res = []
    for it in db.scalars(stmt.order_by(CatalogItem.category, CatalogItem.name)):
        types = db.scalars(select(Rule.trip_type).where(Rule.item_id == it.id)).all()
        res.append({"id": it.id, "name": it.name, "category": it.category, "per_days": it.per_days, "trip_types": types})
    return res


def quantity_for(per_days: int, days: int) -> int:
    return 1 if per_days == 0 else min(14, max(1, math.ceil(days / per_days)))


@app.get("/recommendations", tags=["catalog"])
def recommendations(trip_type: str, days: int = Query(3, ge=1, le=60), essential_only: bool = False,
                    _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Рекомендований список речей для типу поїздки; кількість одягу залежить від тривалості."""
    if not db.get(TripType, trip_type):
        raise HTTPException(404, "Unknown trip type")
    stmt = select(CatalogItem, Rule.essential).join(Rule, Rule.item_id == CatalogItem.id).where(Rule.trip_type == trip_type)
    if essential_only:
        stmt = stmt.where(Rule.essential.is_(True))
    out = [{"name": it.name, "category": it.category, "quantity": quantity_for(it.per_days, days), "essential": ess}
           for it, ess in db.execute(stmt.order_by(CatalogItem.category, CatalogItem.name))]
    return {"trip_type": trip_type, "days": days, "items": out}


@app.get("/classify", tags=["catalog"])
def classify(name: str, db: Session = Depends(get_db)):
    """Визначає категорію речі за назвою (точний збіг у довіднику або пошук за ключовими словами)."""
    it = db.scalar(select(CatalogItem).where(CatalogItem.name.ilike(name)))
    if it:
        return {"name": name, "category": it.category, "source": "catalog"}
    keywords = {"documents": ["паспорт", "квит", "віза", "страхов", "карт"], "tech": ["заряд", "телефон", "ноутбук", "кабел", "навушник"],
                "hygiene": ["щітк", "паст", "шампун", "крем", "мило"], "medicine": ["ліки", "таблет", "аптеч", "пластир"],
                "clothes": ["футбол", "штан", "куртк", "шкарпет", "светр", "сукн"], "food": ["їжа", "перекус", "вода", "чай"]}
    low = name.lower()
    for cat, keys in keywords.items():
        if any(k in low for k in keys):
            return {"name": name, "category": cat, "source": "keywords"}
    return {"name": name, "category": "other", "source": "default"}


@app.post("/items", status_code=201, tags=["admin"])
def add_catalog_item(data: CatalogItemIn, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if not db.get(Category, data.category):
        raise HTTPException(422, "Unknown category")
    it = CatalogItem(name=data.name, category=data.category, per_days=data.per_days)
    db.add(it); db.flush()
    for t in data.trip_types:
        if not db.get(TripType, t):
            raise HTTPException(422, f"Unknown trip type {t}")
        db.add(Rule(trip_type=t, item_id=it.id))
    db.commit()
    return {"id": it.id}


@app.delete("/items/{item_id}", status_code=204, tags=["admin"])
def delete_catalog_item(item_id: int, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    it = db.get(CatalogItem, item_id)
    if not it:
        raise HTTPException(404, "Not found")
    for r in db.scalars(select(Rule).where(Rule.item_id == item_id)):
        db.delete(r)
    db.delete(it); db.commit()
