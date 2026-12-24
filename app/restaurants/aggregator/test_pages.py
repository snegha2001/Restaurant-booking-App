"""Browse pages test. Needs A, B, C running.   python test_pages.py"""
from datetime import date, timedelta
from pathlib import Path
from fastapi.testclient import TestClient
import seed_registry
from app import app
seed_registry.seed()
mapping = (Path(__file__).parent.parent / "restaurant_c" / "mapping.json").read_text()
day = (date.today() + timedelta(days=1)).isoformat()
with TestClient(app) as c:
    c.post("/admin/new", data=dict(name="Sushi Zen", cuisine="Japanese", base_url="http://127.0.0.1:8003", auth_type="none",
                                   auth_value="", currency="USD", api_mapping=mapping))
    lst = c.get("/restaurants"); assert lst.status_code == 200
    for n in ("Spice Garden", "Bella Trattoria", "Sushi Zen"): assert n in lst.text
    for rid, name, item, cur in [(1, "Spice Garden", "Paneer Tikka", "INR"), (2, "Bella Trattoria", "Margherita Pizza", "INR"),
                                 (3, "Sushi Zen", "Dragon Roll", "USD")]:
        p = c.get(f"/restaurants/{rid}"); assert p.status_code == 200 and name in p.text and item in p.text and cur in p.text, name
        a = c.post(f"/restaurants/{rid}/availability", data=dict(date=day, time="19:00", guests=2)); assert "available" in a.text, a.text
        print(f"{name}: page OK, menu shows '{item}' in {cur}; seats ->", a.text.replace("<p class=\"ok\">", "").replace("</p>", ""))
    full = c.post("/restaurants/1/availability", data=dict(date=day, time="19:00", guests=20))
    print("A, party of 20 ->", full.text[:90])
    bad = c.post("/restaurants/1/availability", data=dict(date="15/11/2026", time="19:00", guests=2)); print("bad date ->", bad.text[:100])
    assert "not found" in c.get("/restaurants/99").text.lower() or "No restaurant" in c.get("/restaurants/99").text
    c.post("/admin/3/toggle"); assert "not accepting" in c.get("/restaurants/3").text.lower(); c.post("/admin/3/toggle")
print("PAGES OK")
