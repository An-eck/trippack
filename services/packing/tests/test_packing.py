# Запуск: cd services/packing && pip install -r requirements.txt pytest && pytest -q
import os
from datetime import datetime, timedelta, timezone
os.environ["DATABASE_URL"] = "sqlite:///./test_packing.db"
os.environ["JWT_SECRET"] = "test-secret"
import jwt
from fastapi.testclient import TestClient
import app.main as m

events = []
m.publish = lambda t, p, s: events.append(t) or True
m.fetch_suggestions = lambda trip, token: [{"name": "Паспорт", "category": "documents", "quantity": 1},
                                          {"name": "Футболка", "category": "clothes", "quantity": 3}]


def token(uid, name, role="user"):
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(uid), "username": name, "role": role, "type": "access", "iss": "trippack-auth",
                       "iat": now, "exp": now + timedelta(minutes=5)}, "test-secret", algorithm="HS256")


def setup_module():
    m.Base.metadata.drop_all(m.engine); m.Base.metadata.create_all(m.engine)


client = TestClient(m.app)
A = {"Authorization": f"Bearer {token(1, 'anna')}"}
B = {"Authorization": f"Bearer {token(2, 'olia')}"}


def test_trip_flow():
    t = client.post("/trips", headers=A, json={"title": "Одеса", "trip_type": "beach", "auto_fill": True}).json()
    assert len(t["items"]) == 2 and "trip.created" in events
    it = client.post(f"/trips/{t['id']}/items", headers=A, json={"name": "Крем", "category": "hygiene"}).json()
    client.patch(f"/trips/{t['id']}/items/{it['id']}", headers=A, json={"packed": True})
    d = client.get(f"/trips/{t['id']}", headers=A).json()
    assert d["items_packed"] == 1 and d["items_total"] == 3
    assert client.get(f"/trips/{t['id']}?category=clothes", headers=A).json()["items"][0]["name"] == "Футболка"
    assert client.get(f"/trips/{t['id']}", headers=B).status_code == 403   # чужа поїздка недоступна
    client.post(f"/trips/{t['id']}/pack-all", headers=A)
    assert "trip.fully_packed" in events


def test_copy_and_template():
    t = client.post("/trips", headers=A, json={"title": "Карпати", "trip_type": "hiking"}).json()
    i = client.post(f"/trips/{t['id']}/items", headers=A, json={"name": "Намет", "category": "gear"}).json()
    j = client.post(f"/trips/{t['id']}/items", headers=A, json={"name": "Парасоля", "category": "other"}).json()
    client.patch(f"/trips/{t['id']}/items/{i['id']}", headers=A, json={"used": True})
    client.patch(f"/trips/{t['id']}/items/{j['id']}", headers=A, json={"used": False})
    c = client.post(f"/trips/{t['id']}/copy", headers=A, json={"title": "Карпати-2", "only_used": True}).json()
    assert [x["name"] for x in c["items"]] == ["Намет"]
    tpl = client.post(f"/trips/{t['id']}/save-as-template", headers=A).json()
    assert tpl["is_template"] and len(client.get("/trips?templates=true", headers=A).json()) == 1
