"""weather-service — прогноз погоди для поїздки (власний додатковий сервіс понад перелік методички).
Не має власної БД: за назвою міста знаходить координати (Open-Meteo Geocoding API) і отримує
щоденний прогноз (Open-Meteo Forecast API, до 16 днів наперед, без API-ключа).
Повертає прогноз лише на дати поїздки, якщо вони потрапляють у горизонт прогнозу,
і поради, що додати до списку речей з огляду на погоду.
Відповіді зовнішнього API кешуються в пам'яті; якщо джерело недоступне — сервіс повертає 503,
а решта застосунку працює далі (деградація замість відмови)."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, timedelta

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel

from .metrics import setup_metrics
from .security import CurrentUser, get_current_user

SERVICE = "weather-service"
GEO_URL = os.getenv("GEOCODING_URL", "https://geocoding-api.open-meteo.com/v1/search")
FORECAST_URL = os.getenv("FORECAST_URL", "https://api.open-meteo.com/v1/forecast")
ARCHIVE_URL = os.getenv("ARCHIVE_URL", "https://archive-api.open-meteo.com/v1/archive")
CLIMATE_YEARS = 3          # для дат поза горизонтом — середнє за ці дати за 3 попередні роки
CLIMATE_MAX_DAYS = 21
HORIZON_DAYS = 16          # Open-Meteo дає прогноз на 16 днів, включно з сьогодні
GEO_TTL, FORECAST_TTL = 24 * 3600, 30 * 60
TIMEOUT = float(os.getenv("WEATHER_TIMEOUT", "6"))

app = FastAPI(title="TripPack weather-service", version="1.0.0", root_path=os.getenv("ROOT_PATH", ""))
setup_metrics(app, SERVICE)

# коди погоди WMO → опис українською та емодзі
WMO = {0: ("Ясно", "☀️"), 1: ("Переважно ясно", "🌤️"), 2: ("Мінлива хмарність", "⛅"), 3: ("Хмарно", "☁️"),
       45: ("Туман", "🌫️"), 48: ("Туман з інеєм", "🌫️"), 51: ("Легка мряка", "🌦️"), 53: ("Мряка", "🌦️"),
       55: ("Сильна мряка", "🌧️"), 56: ("Крижана мряка", "🌧️"), 57: ("Крижана мряка", "🌧️"),
       61: ("Невеликий дощ", "🌦️"), 63: ("Дощ", "🌧️"), 65: ("Сильний дощ", "🌧️"), 66: ("Крижаний дощ", "🌧️"),
       67: ("Сильний крижаний дощ", "🌧️"), 71: ("Невеликий сніг", "🌨️"), 73: ("Сніг", "🌨️"), 75: ("Сильний сніг", "❄️"),
       77: ("Снігова крупа", "🌨️"), 80: ("Короткочасний дощ", "🌦️"), 81: ("Зливи", "🌧️"), 82: ("Сильні зливи", "⛈️"),
       85: ("Снігопад", "🌨️"), 86: ("Сильний снігопад", "❄️"), 95: ("Гроза", "⛈️"), 96: ("Гроза з градом", "⛈️"),
       99: ("Гроза з сильним градом", "⛈️")}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
SNOW_CODES = {71, 73, 75, 77, 85, 86}

_cache: dict[str, tuple[float, object]] = {}


def fetch_json(url: str, params: dict) -> dict:
    """Запит до зовнішнього API (винесено окремо, щоб підміняти в тестах)."""
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "TripPack/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode())


def cached(key: str, ttl: int, loader):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = loader()
    _cache[key] = (time.time(), value)
    return value


class Place(BaseModel):
    name: str
    country: str = ""
    region: str = ""
    latitude: float
    longitude: float
    timezone: str = "auto"


class Day(BaseModel):
    date: date
    t_min: float | None
    t_max: float | None
    precipitation_mm: float | None
    precipitation_probability: int | None
    wind_kmh: float | None
    code: int | None
    description: str
    icon: str
    kind: str = "forecast"   # forecast — прогноз; climate — орієнтовно, середнє за минулі роки


class Hint(BaseModel):
    name: str
    category: str
    reason: str


class Forecast(BaseModel):
    place: Place
    source: str = "Open-Meteo.com"
    available: bool
    message: str = ""
    climate_note: str = ""
    horizon_end: date
    days: list[Day]
    hints: list[Hint]


def geocode(city: str) -> Place:
    def load():
        data = fetch_json(GEO_URL, {"name": city, "count": 1, "language": "uk", "format": "json"})
        res = data.get("results") or []
        if not res:
            return None
        r = res[0]
        return Place(name=r.get("name", city), country=r.get("country", ""), region=r.get("admin1", ""),
                     latitude=r["latitude"], longitude=r["longitude"], timezone=r.get("timezone") or "auto")
    place = cached("geo:" + city.strip().lower(), GEO_TTL, load)
    if place is None:
        raise HTTPException(404, f"Місто «{city}» не знайдено")
    return place


def daily(place: Place) -> list[Day]:
    def load():
        data = fetch_json(FORECAST_URL, {
            "latitude": place.latitude, "longitude": place.longitude, "timezone": place.timezone,
            "forecast_days": HORIZON_DAYS,
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
                     "precipitation_probability_max,wind_speed_10m_max"})
        d = data["daily"]
        days = []
        for i, ds in enumerate(d["time"]):
            code = d["weather_code"][i]
            desc, icon = WMO.get(code, ("—", "🌡️"))
            prob = d.get("precipitation_probability_max", [None] * len(d["time"]))[i]
            days.append(Day(date=date.fromisoformat(ds), t_min=d["temperature_2m_min"][i], t_max=d["temperature_2m_max"][i],
                            precipitation_mm=d["precipitation_sum"][i], precipitation_probability=prob,
                            wind_kmh=d["wind_speed_10m_max"][i], code=code, description=desc, icon=icon))
        return days
    return cached(f"fc:{place.latitude:.3f},{place.longitude:.3f}", FORECAST_TTL, load)


def _shift_year(d: date, years: int) -> date | None:
    try:
        return d.replace(year=d.year - years)
    except ValueError:      # 29 лютого
        return None


def climate(place: Place, start: date, end: date) -> list[Day]:
    """Орієнтовна погода: середні значення на ті самі дати за CLIMATE_YEARS попередніх років
    (Open-Meteo Historical Weather API). Використовується, коли прогнозу на дати ще немає."""
    end = min(end, start + timedelta(days=CLIMATE_MAX_DAYS - 1))
    per_day: dict[date, list[dict]] = {}
    last_avail = date.today() - timedelta(days=7)   # архів оновлюється із затримкою в кілька днів
    for k in range(1, CLIMATE_YEARS + 2):
        s, e = _shift_year(start, k) or start - timedelta(days=365 * k), _shift_year(end, k) or end - timedelta(days=365 * k)
        if e > last_avail:
            continue
        def load(s=s, e=e):
            return fetch_json(ARCHIVE_URL, {
                "latitude": place.latitude, "longitude": place.longitude, "timezone": place.timezone,
                "start_date": s.isoformat(), "end_date": e.isoformat(),
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max"})["daily"]
        d = cached(f"ar:{place.latitude:.3f},{place.longitude:.3f}:{s}:{e}", 24 * 3600, load)
        for i, ds in enumerate(d["time"]):
            target = start + (date.fromisoformat(ds) - s)
            per_day.setdefault(target, []).append({key: d[key][i] for key in d if key != "time"})
        if max((len(v) for v in per_day.values()), default=0) >= CLIMATE_YEARS:
            break
    days = []
    for day in sorted(per_day):
        rows = per_day[day]
        avg = lambda key: (round(sum(r[key] for r in rows if r[key] is not None) / n, 1)
                           if (n := sum(r[key] is not None for r in rows)) else None)
        codes = [r["weather_code"] for r in rows if r["weather_code"] is not None]
        wet = sum((r["precipitation_sum"] or 0) >= 1 for r in rows)
        code = Counter(codes).most_common(1)[0][0] if codes else None
        if code is not None and wet * 2 < len(rows) and (code in RAIN_CODES or code in SNOW_CODES):
            code = 2           # опади були лише в меншості років — показуємо «мінлива хмарність»
        desc, icon = WMO.get(code, ("—", "🌡️"))
        days.append(Day(date=day, t_min=avg("temperature_2m_min"), t_max=avg("temperature_2m_max"),
                        precipitation_mm=avg("precipitation_sum"), precipitation_probability=round(100 * wet / len(rows)),
                        wind_kmh=avg("wind_speed_10m_max"), code=code, description=desc, icon=icon, kind="climate"))
    return days


def packing_hints(days: list[Day]) -> list[Hint]:
    """Поради щодо речей з огляду на прогноз."""
    if not days:
        return []
    hints: list[Hint] = []
    t_min = min((d.t_min for d in days if d.t_min is not None), default=None)
    t_max = max((d.t_max for d in days if d.t_max is not None), default=None)
    rainy = [d for d in days if d.code in RAIN_CODES
             or (d.code not in SNOW_CODES and (d.precipitation_probability or 0) >= 50)]
    snowy = [d for d in days if d.code in SNOW_CODES]
    windy = [d for d in days if (d.wind_kmh or 0) >= 40]
    if rainy:
        hints.append(Hint(name="Парасолька", category="other", reason=f"дощ очікується {len(rainy)} дн."))
        hints.append(Hint(name="Дощовик", category="clothes", reason="опади під час поїздки"))
    if snowy or (t_min is not None and t_min <= 0):
        hints.append(Hint(name="Шапка і рукавички", category="clothes", reason=f"мінімум {t_min:.0f}°C" if t_min is not None else "сніг"))
        hints.append(Hint(name="Тепла куртка", category="clothes", reason="морозна погода"))
    elif t_min is not None and t_min < 10:
        hints.append(Hint(name="Светр / фліс", category="clothes", reason=f"прохолодно, до {t_min:.0f}°C"))
    if t_max is not None and t_max >= 25:
        hints.append(Hint(name="Сонцезахисний крем", category="hygiene", reason=f"спека до {t_max:.0f}°C"))
        hints.append(Hint(name="Кепка / панама", category="clothes", reason="сонячно й жарко"))
        hints.append(Hint(name="Пляшка для води", category="food", reason="пити більше в спеку"))
    if windy:
        hints.append(Hint(name="Вітровка", category="clothes", reason=f"вітер до {max(d.wind_kmh for d in windy):.0f} км/год"))
    return hints


@app.get("/forecast", response_model=Forecast, tags=["weather"])
def forecast(city: str = Query(..., min_length=2, max_length=100), start: date | None = None, end: date | None = None,
             user: CurrentUser = Depends(get_current_user)):
    """Прогноз на дати поїздки. Без дат — найближчі 7 днів."""
    try:
        place = geocode(city)
        all_days = daily(place)
    except HTTPException:
        raise
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError):
        raise HTTPException(503, "Сервіс прогнозу погоди тимчасово недоступний")
    first = all_days[0].date if all_days else date.today()
    climate_note = ""
    horizon_end = first + timedelta(days=HORIZON_DAYS - 1)
    if start and end and end < start:
        raise HTTPException(422, "Дата кінця раніша за дату початку")
    if not start:
        days, message = all_days[:7], "Дати поїздки не вказано — показано найближчі 7 днів"
    else:
        end = end or start
        days = [d for d in all_days if start <= d.date <= end]
        if end < first:
            message = "Поїздка вже минула — прогноз недоступний"
        elif start > horizon_end:
            message = (f"Прогноз на ці дати ще недоступний: його публікують на {HORIZON_DAYS} днів наперед "
                       f"(з’явиться з {start - timedelta(days=HORIZON_DAYS - 1):%d.%m.%Y})")
        elif len(days) < (end - start).days + 1:
            message = f"Прогноз є лише до {horizon_end:%d.%m.%Y}; решта днів з’явиться пізніше"
        else:
            message = ""
        # дні поїздки, на які прогнозу ще немає, доповнюємо орієнтовною погодою за минулі роки
        c_start = max(start, horizon_end + timedelta(days=1))
        if end >= first and end >= c_start:
            try:
                extra = climate(place, c_start, end)
            except (urllib.error.URLError, TimeoutError, KeyError, ValueError):
                extra = []
            if extra:
                days = days + extra
                climate_note = (f"Дні з позначкою «орієнтовно» — це не прогноз, а середня погода на ці дати "
                                f"за {CLIMATE_YEARS} попередні роки. Точний прогноз з’явиться за 16 днів до дати.")
    return Forecast(place=place, available=bool(days), message=message, climate_note=climate_note,
                    horizon_end=horizon_end, days=days, hints=packing_hints(days))
