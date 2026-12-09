# Запуск: cd services/auth && pip install -r requirements.txt pytest && pytest -q
import os
os.environ["DATABASE_URL"] = "sqlite:///./test_auth.db"
os.environ["JWT_SECRET"] = "test-secret"
from fastapi.testclient import TestClient
import app.main as m

m.publish = lambda *a, **k: True  # брокер у тестах не потрібен


def setup_module():
    m.Base.metadata.drop_all(m.engine); m.Base.metadata.create_all(m.engine)


client = TestClient(m.app)


def test_register_login_me_refresh():
    r = client.post("/register", json={"email": "anna@example.com", "username": "anna", "password": "password123"})
    assert r.status_code == 201 and r.json()["role"] == "admin"          # перший користувач — адміністратор
    assert client.post("/register", json={"email": "anna@example.com", "username": "anna", "password": "password123"}).status_code == 409
    assert client.post("/login", json={"username": "anna", "password": "bad-password"}).status_code == 401
    tokens = client.post("/login", json={"username": "anna", "password": "password123"}).json()
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.get("/me", headers=h).json()["username"] == "anna"
    assert client.patch("/me", headers=h, json={"home_city": "Харків"}).json()["home_city"] == "Харків"
    new = client.post("/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert new.status_code == 200
    # повторне використання старого refresh-токена заборонене (ротація)
    assert client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_roles():
    client.post("/register", json={"email": "olia@example.com", "username": "olia", "password": "password123"})
    t = client.post("/login", json={"username": "olia", "password": "password123"}).json()
    assert client.get("/admin/users", headers={"Authorization": f"Bearer {t['access_token']}"}).status_code == 403


def test_username_is_case_insensitive():
    assert client.post("/login", json={"username": "Anna", "password": "password123"}).status_code == 200
    r = client.post("/register", json={"email": "other@example.com", "username": "ANNA", "password": "password123"})
    assert r.status_code == 409   # «ANNA» і «anna» — той самий логін
