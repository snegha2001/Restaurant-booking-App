"""Phase 5 test: admin UI + 'a NEW restaurant works with no restart'.
Needs A (8001), B (8002) and C (8003) running.   python test_phase5.py"""
import asyncio, json
from datetime import date, timedelta
from pathlib import Path
from fastapi.testclient import TestClient
import agent as ag
import seed_registry
from app import app

seed_registry.seed()
DAY = (date.today() + timedelta(days=4)).isoformat()
MAPPING_C = (Path(__file__).parent.parent / "restaurant_c" / "mapping.json").read_text()
tools = {}

def tool(name, **args):
    out = asyncio.run(tools[name].ainvoke(args))
    text = out if isinstance(out, str) else "".join(b.get("text", "") for b in out)
    return json.loads(text)

form_c = dict(name="Sushi Zen", cuisine="Japanese", base_url="http://127.0.0.1:8003", auth_type="none",
              auth_value="", currency="USD", api_mapping=MAPPING_C)

with TestClient(app) as c:
    tools.update({t.name: t for t in asyncio.run(ag.load_mcp_tools())})   # the same tools the agent has
    assert c.get("/").status_code == 200 and "Restaurant concierge" in c.get("/").text
    page = c.get("/admin"); assert page.status_code == 200 and "Spice Garden" in page.text and "Test connection" in page.text
    print("chat page + admin list OK")

    before = [r["name"] for r in tool("list_restaurants")["restaurants"]]
    print("agent sees BEFORE:", before)

    bad = c.post("/admin/new", data={**form_c, "api_mapping": "{not json"}, follow_redirects=False)
    assert bad.status_code == 422 and "not valid JSON" in bad.text
    partial = json.loads(MAPPING_C); del partial["operations"]["order"]
    bad2 = c.post("/admin/new", data={**form_c, "api_mapping": json.dumps(partial)}, follow_redirects=False)
    assert bad2.status_code == 422 and "Missing operation" in bad2.text and "order" in bad2.text
    dup = c.post("/admin/new", data={**form_c, "name": "Spice Garden"}, follow_redirects=False)
    assert dup.status_code == 422 and "already exists" in dup.text
    print("validation OK: bad JSON / missing operation / duplicate name rejected")

    ok = c.post("/admin/new", data=form_c, follow_redirects=False); assert ok.status_code == 303
    after = tool("list_restaurants")["restaurants"]
    print("agent sees AFTER (no restart):", [r["name"] for r in after])
    cid = next(r["id"] for r in after if r["name"] == "Sushi Zen"); assert len(after) == 3

    t = c.post(f"/admin/{cid}/test"); print("test connection ->", t.text); assert "OK (10 menu items)" in t.text
    menu = tool("get_menu", restaurant_id=cid)["items"]; print("C menu[0]:", menu[0])
    assert menu[0]["currency"] == "USD" and menu[0]["price"] == 6.5 and menu[0]["veg"] is False
    print("availability:", tool("check_availability", restaurant_id=cid, date=DAY, time="19:00", guests=4))
    bk = tool("book_table", restaurant_id=cid, customer_name="Snegha", phone="9876501234", date=DAY, time="19:00", guests=4)
    print("booked:", bk); assert bk["status"] == "booked"
    od = tool("order_items", restaurant_id=cid, reservation_id=bk["reservation_id"], items=[{"item_id": "S03", "qty": 2}])
    print("order:", od); assert od["total"] == 29.0
    print("feedback:", tool("submit_feedback", restaurant_id=cid, reservation_id=bk["reservation_id"], rating=5, comment="Fresh!"))
    print("bad dish ->", tool("order_items", restaurant_id=cid, reservation_id=bk["reservation_id"], items=[{"item_id": "ZZ", "qty": 1}])["error"]["code"])
    print("full slot ->", [tool("book_table", restaurant_id=cid, customer_name="X", phone="9876501234", date=DAY, time="19:00", guests=12) for _ in range(2)][-1]["error"]["code"])

    tg = c.post(f"/admin/{cid}/toggle"); assert "Disabled" in tg.text
    print("after disable, agent sees:", [r["name"] for r in tool("list_restaurants")["restaurants"]])
    print("disabled call ->", tool("get_menu", restaurant_id=cid)["error"]["code"])
    assert "Active" in c.post(f"/admin/{cid}/toggle").text

    e = c.post(f"/admin/{cid}/edit", data={**form_c, "cuisine": "Japanese / Sushi"}, follow_redirects=False); assert e.status_code == 303
    assert "Japanese / Sushi" in c.get("/admin").text and c.get(f"/admin/{cid}/edit").status_code == 200
    print("edit OK; /health:", c.get("/health").json())
print("\nPHASE 5 OK")
