# Запуск: cd services/catalog && pip install -r requirements.txt pytest && pytest -q
import os
from datetime import datetime, timedelta, timezone
os.environ["DATABASE_URL"] = "sqlite:///./test_catalog.db"
os.environ["JWT_SECRET"] = "test-secret"
import jwt
from fastapi.testclient import TestClient
import app.main as m


def setup_module():
    m.Base.metadata.drop_all(m.engine); m.Base.metadata.create_all(m.engine); m.seed()


client = TestClient(m.app)
now = datetime.now(timezone.utc)
H = {"Authorization": "Bearer " + jwt.encode({"sub": "1", "username": "anna", "role": "user", "type": "access",
                                               "iss": "trippack-auth", "iat": now, "exp": now + timedelta(minutes=5)},
                                              "test-secret", algorithm="HS256")}


def test_recommendations_scale_with_days():
    r = client.get("/recommendations?trip_type=beach&days=7", headers=H).json()
    names = {i["name"]: i["quantity"] for i in r["items"]}
    assert "Купальник / плавки" in names and names["Шкарпетки"] == 7 and names["Футболка"] == 4
    assert client.get("/recommendations?trip_type=moon", headers=H).status_code == 404


def test_filter_and_classify():
    assert all(i["category"] == "tech" for i in client.get("/items?category=tech").json())
    assert client.get("/classify?name=Зарядка для годинника").json()["category"] == "tech"


def test_essential_and_optional_split_and_reseed_is_idempotent():
    all_items = client.get("/recommendations?trip_type=camping&days=3", headers=H).json()["items"]
    ess = [i for i in all_items if i["essential"]]
    opt = [i for i in all_items if not i["essential"]]
    assert len(ess) >= 15 and len(opt) >= 10
    assert {"Намет", "Спальник"} <= {i["name"] for i in ess}
    only = client.get("/recommendations?trip_type=camping&days=3&essential_only=true", headers=H).json()["items"]
    assert len(only) == len(ess)
    m.seed()  # повторний запуск не дублює речі
    assert len(client.get("/recommendations?trip_type=camping&days=3", headers=H).json()["items"]) == len(all_items)
