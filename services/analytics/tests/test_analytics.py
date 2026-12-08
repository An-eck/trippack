# Запуск: cd services/analytics && pip install -r requirements.txt pytest && pytest -q
import os
os.environ["DATABASE_URL"] = "sqlite:///./test_analytics.db"
os.environ["DISABLE_CONSUMER"] = "1"
import app.main as m


def setup_module():
    m.Base.metadata.drop_all(m.engine); m.Base.metadata.create_all(m.engine)


def ev(t, **d):
    return {"type": t, "occurred_at": "2026-12-08T10:00:00+00:00", "data": {"owner_id": 1, **d}}


def test_report_from_events():
    for e in [ev("trip.created", trip_id=1, trip_type="beach"), ev("item.added", trip_id=1, item="Парасоля", category="other"),
              ev("item.usage_marked", trip_id=1, item="Парасоля", category="other", used=False)]:
        m.handle(e)
    db = m.SessionLocal()
    rows = db.query(m.Event).all(); db.close()
    r = m.build_report(rows)
    assert r["trips_created"] == 1 and r["most_unused_items"][0][0] == "Парасоля" and r["optimization_tips"]
