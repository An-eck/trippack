"""auth-service — сервіс автентифікації та авторизації (обов'язковий сервіс «а»).
Функції: реєстрація, вхід, оновлення токена, вихід, профіль користувача, ролі (user / admin),
адміністрування користувачів. Паролі зберігаються як PBKDF2-SHA256 з сіллю (210 000 ітерацій)."""
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import Boolean, DateTime, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base, engine, get_db
from .events import publish
from .metrics import setup_metrics
from .security import JWT_ALG, JWT_ISSUER, JWT_SECRET, CurrentUser, get_current_user, require_admin

SERVICE = "auth-service"
ACCESS_TTL = timedelta(minutes=int(os.getenv("ACCESS_TTL_MIN", "30")))
REFRESH_TTL = timedelta(days=int(os.getenv("REFRESH_TTL_DAYS", "7")))
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@trippack.local")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(128), default="")
    home_city: Mapped[str] = mapped_column(String(128), default="")
    role: Mapped[str] = mapped_column(String(16), default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class RevokedToken(Base):
    __tablename__ = "revoked_tokens"
    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ---------- схеми ----------
class RegisterIn(BaseModel):
    email: EmailStr
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    full_name: str = ""


class LoginIn(BaseModel):
    username: str
    password: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshIn(BaseModel):
    refresh_token: str


class UserOut(BaseModel):
    id: int
    email: str
    username: str
    full_name: str
    home_city: str
    role: str
    is_active: bool

    model_config = {"from_attributes": True}


class ProfileUpdate(BaseModel):
    full_name: str | None = None
    home_city: str | None = None


class RoleUpdate(BaseModel):
    role: str = Field(pattern=r"^(user|admin)$")
    is_active: bool = True


# ---------- паролі й токени ----------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210_000)
    return f"pbkdf2_sha256$210000${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_hex, dk_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), dk_hex)
    except ValueError:
        return False


def make_token(user: User, kind: str) -> str:
    now = datetime.now(timezone.utc)
    ttl = ACCESS_TTL if kind == "access" else REFRESH_TTL
    payload = {"sub": str(user.id), "username": user.username, "role": user.role, "type": kind,
               "iss": JWT_ISSUER, "iat": now, "exp": now + ttl, "jti": secrets.token_hex(16)}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def token_pair(user: User) -> TokenPair:
    return TokenPair(access_token=make_token(user, "access"), refresh_token=make_token(user, "refresh"))


# ---------- застосунок ----------
app = FastAPI(title="TripPack auth-service", version="1.0.0", root_path=os.getenv("ROOT_PATH", ""))
setup_metrics(app, SERVICE)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(engine)


@app.post("/register", response_model=UserOut, status_code=201, tags=["auth"])
def register(data: RegisterIn, db: Session = Depends(get_db)):
    if db.scalar(select(User).where((func.lower(User.email) == data.email.lower()) | (func.lower(User.username) == data.username.lower()))):
        raise HTTPException(status.HTTP_409_CONFLICT, "User with this email or username already exists")
    first_user = db.scalar(select(User.id).limit(1)) is None
    user = User(email=data.email, username=data.username, full_name=data.full_name,
                password_hash=hash_password(data.password),
                role="admin" if (first_user or data.email == ADMIN_EMAIL) else "user")
    db.add(user); db.commit(); db.refresh(user)
    publish("user.registered", {"user_id": user.id, "username": user.username}, SERVICE)
    return user


@app.post("/login", response_model=TokenPair, tags=["auth"])
def login(data: LoginIn, db: Session = Depends(get_db)):
    # логін без урахування регістру: «Anna» == «anna»
    user = db.scalar(select(User).where(func.lower(User.username) == data.username.strip().lower()))
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "User is blocked")
    publish("user.logged_in", {"user_id": user.id}, SERVICE)
    return token_pair(user)


@app.post("/refresh", response_model=TokenPair, tags=["auth"])
def refresh(data: RefreshIn, db: Session = Depends(get_db)):
    try:
        payload = jwt.decode(data.refresh_token, JWT_SECRET, algorithms=[JWT_ALG], issuer=JWT_ISSUER)
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")
    if payload.get("type") != "refresh" or db.get(RevokedToken, payload["jti"]):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token revoked or wrong type")
    user = db.get(User, int(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not available")
    # ротація: старий refresh-токен відкликається
    db.add(RevokedToken(jti=payload["jti"], expires_at=datetime.fromtimestamp(payload["exp"], timezone.utc)))
    db.commit()
    return token_pair(user)


@app.post("/logout", status_code=204, tags=["auth"])
def logout(data: RefreshIn, db: Session = Depends(get_db)):
    try:
        payload = jwt.decode(data.refresh_token, JWT_SECRET, algorithms=[JWT_ALG], issuer=JWT_ISSUER)
        if not db.get(RevokedToken, payload["jti"]):
            db.add(RevokedToken(jti=payload["jti"], expires_at=datetime.fromtimestamp(payload["exp"], timezone.utc)))
            db.commit()
    except jwt.InvalidTokenError:
        pass


@app.get("/me", response_model=UserOut, tags=["profile"])
def me(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.get(User, user.id)


@app.patch("/me", response_model=UserOut, tags=["profile"])
def update_me(data: ProfileUpdate, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(u, k, v)
    db.commit(); db.refresh(u)
    return u


@app.get("/users/lookup/{username}", tags=["profile"])
def lookup(username: str, _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Пошук користувача за логіном — потрібен для спільного доступу до списків."""
    u = db.scalar(select(User).where(func.lower(User.username) == username.lower(), User.is_active.is_(True)))
    if not u:
        raise HTTPException(404, "User not found")
    return {"id": u.id, "username": u.username, "full_name": u.full_name}


@app.get("/admin/users", response_model=list[UserOut], tags=["admin"])
def list_users(_: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    return db.scalars(select(User).order_by(User.id)).all()


@app.patch("/admin/users/{user_id}", response_model=UserOut, tags=["admin"])
def set_role(user_id: int, data: RoleUpdate, admin: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    if u.id == admin.id and data.role != "admin":
        raise HTTPException(400, "Admin cannot demote himself")
    u.role, u.is_active = data.role, data.is_active
    db.commit(); db.refresh(u)
    return u
