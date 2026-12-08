# Запуск: cd services/weather && pip install -r requirements.txt pytest httpx && pytest -q
# Зовнішній API Open-Meteo підмінено фіктивною функцією, тести працюють без інтернету.
import os
from datetime import date, datetime, timedelta, timezone
os.environ["JWT_SECRET"] = "test-secret"
import jwt
from fastapi.testclient import TestClient
import app.main as m

TODAY = date.today()
now = datetime.now(timezone.utc)
H = {"Authorization": "Bearer " + jwt.encode({"sub": "1", "username": "anna", "role": "user", "type": "access",
                                               "iss": "trippack-auth", "iat": now, "exp": now + timedelta(minutes=5)},
                                              "test-secret", algorithm="HS256")}
CALLS = []


def fake_fetch(url, params):
    CALLS.append(url)
    if url == m.GEO_URL:
        if params["name"].lower() == "атлантида":
            return {}
        return {"results": [{"name": "Львів", "country": "Україна", "admin1": "Львівська область",
                             "latitude": 49.84, "longitude": 24.02, "timezone": "Europe/Kyiv"}]}
    if url == m.ARCHIVE_URL:  # історичні дані: тепло, без опадів
        a, b = date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"])
        ds = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
        n = len(ds)
        return {"daily": {"time": ds, "weather_code": [1] * n, "temperature_2m_max": [28.0] * n,
                          "temperature_2m_min": [16.0] * n, "precipitation_sum": [0.0] * n, "wind_speed_10m_max": [10.0] * n}}
    days = [(TODAY + timedelta(days=i)).isoformat() for i in range(16)]
    return {"daily": {"time": days, "weather_code": [63] * 3 + [0] * 13,
                      "temperature_2m_max": [3.0] * 16, "temperature_2m_min": [-4.0] * 16,
                      "precipitation_sum": [5.0] * 3 + [0.0] * 13, "precipitation_probability_max": [90] * 3 + [5] * 13,
                      "wind_speed_10m_max": [12.0] * 16}}


m.fetch_json = fake_fetch
client = TestClient(m.app)


def test_forecast_for_trip_dates_and_hints():
    r = client.get(f"/forecast?city=Львів&start={TODAY}&end={TODAY + timedelta(days=4)}", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["available"] and len(body["days"]) == 5 and body["place"]["name"] == "Львів"
    assert body["days"][0]["description"] == "Дощ"
    names = {h["name"] for h in body["hints"]}
    assert {"Парасолька", "Шапка і рукавички"} <= names


def test_snow_is_not_rain():
    days = [m.Day(date=TODAY, t_min=-5, t_max=-1, precipitation_mm=3, precipitation_probability=90, wind_kmh=10,
                  code=73, description="Сніг", icon="🌨️")]
    names = {h.name for h in m.packing_hints(days)}
    assert "Парасолька" not in names and "Шапка і рукавички" in names


def test_dates_beyond_horizon_and_cache():
    CALLS.clear()
    far = TODAY + timedelta(days=40)
    body = client.get(f"/forecast?city=львів&start={far}&end={far + timedelta(days=3)}", headers=H).json()
    assert "ще недоступний" in body["message"] and body["climate_note"]
    assert len(body["days"]) == 4 and all(d["kind"] == "climate" for d in body["days"])
    assert body["days"][0]["t_max"] == 28.0 and "Сонцезахисний крем" in {h["name"] for h in body["hints"]}
    assert m.GEO_URL not in CALLS and m.FORECAST_URL not in CALLS  # геокодування і прогноз узято з кешу
    assert CALLS.count(m.ARCHIVE_URL) == 3                           # середнє за 3 роки


def test_partial_horizon_is_filled_with_climate():
    body = client.get(f"/forecast?city=Львів&start={TODAY + timedelta(days=14)}&end={TODAY + timedelta(days=19)}", headers=H).json()
    kinds = [d["kind"] for d in body["days"]]
    assert kinds == ["forecast"] * 2 + ["climate"] * 4


def test_unknown_city_and_auth():
    assert client.get("/forecast?city=Атлантида", headers=H).status_code == 404
    assert client.get("/forecast?city=Львів").status_code == 401
