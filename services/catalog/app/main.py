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
ALL = "beach! business! hiking! ski! city! camping!"
# назва: (категорія, per_days, типи поїздок). «!» — обов'язкова річ (додається автозаповненням),
# без «!» — необов'язкова (пропонується в блоці «Ще можна взяти»).
SEED_ITEMS = {
    # документи та гроші
    "Паспорт": ("documents", 0, ALL),
    "Закордонний паспорт": ("documents", 0, "beach business ski city"),
    "Квитки / бронювання": ("documents", 0, "beach! business! ski! city! hiking camping"),
    "Страховка": ("documents", 0, "beach! hiking! ski! camping! business city"),
    "Банківська картка": ("documents", 0, ALL),
    "Готівка": ("documents", 0, "beach! hiking! ski! camping! business city"),
    "Посвідчення водія": ("documents", 0, "beach business hiking ski city camping"),
    "Студентський квиток": ("documents", 0, "city beach ski"),
    "Ski-pass / квиток на підйомники": ("documents", 0, "ski"),
    "Копії документів": ("documents", 0, "beach business hiking ski city camping"),
    # техніка
    "Телефон і зарядка": ("tech", 0, ALL),
    "Павербанк": ("tech", 0, "hiking! ski! city! camping! beach business"),
    "Навушники": ("tech", 0, "beach business city ski"),
    "Ноутбук": ("tech", 0, "business!"),
    "Зарядка для ноутбука": ("tech", 0, "business!"),
    "Перехідник для розетки": ("tech", 0, "business! city beach"),
    "Подовжувач": ("tech", 0, "business city"),
    "Фотоапарат": ("tech", 0, "beach hiking city ski"),
    "Електронна книга": ("tech", 0, "beach camping city"),
    "Смарт-годинник і зарядка": ("tech", 0, "hiking ski business city"),
    "Кабель USB-C": ("tech", 0, ALL.replace("!", "")),
    "Налобний ліхтарик": ("tech", 0, "hiking! camping!"),
    # одяг
    "Футболка": ("clothes", 2, "beach! hiking! city! camping! ski"),
    "Білизна": ("clothes", 1, ALL),
    "Шкарпетки": ("clothes", 1, ALL),
    "Піжама": ("clothes", 0, "beach business city ski"),
    "Джинси / штани": ("clothes", 4, "city! business camping ski"),
    "Шорти": ("clothes", 3, "beach! city hiking camping"),
    "Сукня / сарафан": ("clothes", 0, "beach city"),
    "Светр / фліс": ("clothes", 0, "hiking! ski! camping! city business"),
    "Куртка": ("clothes", 0, "city! business hiking camping"),
    "Купальник / плавки": ("clothes", 0, "beach! ski"),
    "Сорочка": ("clothes", 2, "business!"),
    "Костюм": ("clothes", 0, "business!"),
    "Краватка": ("clothes", 0, "business"),
    "Термобілизна": ("clothes", 0, "ski! hiking!"),
    "Гірськолижна куртка": ("clothes", 0, "ski!"),
    "Гірськолижні штани": ("clothes", 0, "ski!"),
    "Шапка і рукавички": ("clothes", 0, "ski! hiking city camping"),
    "Баф / шарф": ("clothes", 0, "ski hiking city"),
    "Дощовик": ("clothes", 0, "hiking! camping! city"),
    "Вітровка": ("clothes", 0, "hiking camping beach"),
    "Кепка / панама": ("clothes", 0, "beach! hiking city camping"),
    "Трекінгові шкарпетки": ("clothes", 2, "hiking camping"),
    # взуття
    "Зручне взуття": ("clothes", 0, "city! business"),
    "Туфлі": ("clothes", 0, "business!"),
    "Шльопанці": ("clothes", 0, "beach! camping city"),
    "Трекінгові черевики": ("clothes", 0, "hiking! camping"),
    "Зимове взуття": ("clothes", 0, "ski!"),
    "Капці для готелю": ("clothes", 0, "business city ski"),
    # гігієна
    "Зубна щітка і паста": ("hygiene", 0, ALL),
    "Дезодорант": ("hygiene", 0, "beach! business! city! ski! hiking camping"),
    "Шампунь і гель для душу": ("hygiene", 0, "beach business hiking ski city camping"),
    "Сонцезахисний крем": ("hygiene", 0, "beach! ski! hiking! city camping"),
    "Крем для рук / обличчя": ("hygiene", 0, "ski hiking city"),
    "Гігієнічна помада": ("hygiene", 0, "ski hiking beach"),
    "Гребінець": ("hygiene", 0, "beach business city ski"),
    "Бритва": ("hygiene", 0, "beach business city ski camping"),
    "Вологі серветки": ("hygiene", 0, "hiking! camping! beach city"),
    "Антисептик для рук": ("hygiene", 0, "hiking camping city beach"),
    "Рушник": ("hygiene", 0, "camping! hiking"),
    "Косметичка": ("hygiene", 0, "beach business city"),
    "Засіб від комарів": ("hygiene", 0, "camping! hiking! beach"),
    "Беруші і маска для сну": ("hygiene", 0, "business city beach camping"),
    # аптечка
    "Аптечка базова": ("medicine", 0, "hiking! camping! ski! beach! city"),
    "Пластирі": ("medicine", 0, "hiking! camping! city ski"),
    "Знеболювальне": ("medicine", 0, "beach business hiking ski city camping"),
    "Засіб від укачування": ("medicine", 0, "beach hiking city"),
    "Засоби від шлунку": ("medicine", 0, "beach hiking camping city"),
    "Еластичний бинт": ("medicine", 0, "hiking ski"),
    "Особисті ліки": ("medicine", 0, ALL.replace("!", "")),
    "Засіб після засмаги": ("medicine", 0, "beach"),
    # їжа
    "Перекус у дорогу": ("food", 0, "hiking! camping! city ski beach"),
    "Пляшка для води": ("food", 0, "hiking! camping! ski! beach city"),
    "Термос": ("food", 0, "ski hiking camping"),
    "Енергетичні батончики": ("food", 0, "hiking ski camping"),
    "Сухий пайок / консерви": ("food", 0, "camping! hiking"),
    "Чай / кава в пакетиках": ("food", 0, "camping hiking business"),
    # спорядження
    "Рюкзак": ("gear", 0, "hiking! camping! city"),
    "Намет": ("gear", 0, "camping! hiking"),
    "Спальник": ("gear", 0, "camping! hiking"),
    "Каремат": ("gear", 0, "camping! hiking"),
    "Пальник і газ": ("gear", 0, "camping hiking"),
    "Казанок / посуд": ("gear", 0, "camping! hiking"),
    "Ніж / мультитул": ("gear", 0, "camping! hiking"),
    "Сірники / запальничка": ("gear", 0, "camping! hiking"),
    "Трекінгові палиці": ("gear", 0, "hiking"),
    "Мотузка": ("gear", 0, "camping hiking"),
    "Сміттєві пакети": ("gear", 0, "camping! hiking"),
    "Маска для лиж": ("gear", 0, "ski!"),
    "Шолом": ("gear", 0, "ski"),
    "Маска / трубка для плавання": ("gear", 0, "beach"),
    "Пляжна сумка": ("gear", 0, "beach"),
    "Валіза / дорожня сумка": ("gear", 0, "beach business ski city"),
    "Парасолька": ("other", 0, "city business"),
    # інше
    "Пляжний рушник": ("other", 0, "beach!"),
    "Сонцезахисні окуляри": ("other", 0, "beach! ski! hiking city"),
    "Подушка для шиї": ("other", 0, "beach business city ski"),
    "Книга": ("other", 0, "beach camping"),
    "Блокнот і ручка": ("other", 0, "business! city"),
    "Візитівки": ("other", 0, "business"),
    "Ключі від дому": ("other", 0, ALL),
    "Пакет для брудних речей": ("other", 0, "beach hiking ski city camping"),
    "Настільна гра / карти": ("other", 0, "camping beach"),
    "Сумка-шопер": ("other", 0, "city beach"),
}


OBSOLETE = ["Ліхтарик"]   # замінено на «Налобний ліхтарик»


def _parse_types(spec: str) -> list[tuple[str, bool]]:
    return [(t.rstrip("!"), t.endswith("!")) for t in spec.split()]


def seed():
    """Ідемпотентне наповнення довідника: додає відсутні категорії, типи, речі та правила
    й оновлює ознаку «обов'язкова» для правил із сидів. Речі, додані адміністратором, не змінюються."""
    db = SessionLocal()
    try:
        for c, t, i in SEED_CATEGORIES:
            if not db.get(Category, c):
                db.add(Category(code=c, title=t, icon=i))
        for c, t in SEED_TYPES:
            if not db.get(TripType, c):
                db.add(TripType(code=c, title=t))
        db.flush()
        for name, (cat, per_days, spec) in SEED_ITEMS.items():
            it = db.scalar(select(CatalogItem).where(CatalogItem.name == name))
            if not it:
                it = CatalogItem(name=name, category=cat, per_days=per_days); db.add(it); db.flush()
            for t, essential in _parse_types(spec):
                r = db.scalar(select(Rule).where(Rule.trip_type == t, Rule.item_id == it.id))
                if r:
                    r.essential = essential
                else:
                    db.add(Rule(trip_type=t, item_id=it.id, essential=essential))
        for name in OBSOLETE:
            it = db.scalar(select(CatalogItem).where(CatalogItem.name == name))
            if it:
                for r in db.scalars(select(Rule).where(Rule.item_id == it.id)):
                    db.delete(r)
                db.delete(it)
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
