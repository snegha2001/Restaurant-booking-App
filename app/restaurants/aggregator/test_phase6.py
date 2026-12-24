"""Phase 6 checks: cancellation, input validation, failure handling, 'never claim unconfirmed', persistent memory.
Needs A (8001), B (8002), C (8003) running.   python test_phase6.py   (use a fresh aggregator DB)"""
import asyncio, json, os, sys, tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from sqlalchemy import select
import agent as ag, registry, seed_registry
from adapter import Adapter, RestaurantError
from database import SessionLocal
from models import RestaurantRow

seed_registry.seed()
mapping_c = json.loads((Path(__file__).parent.parent / "restaurant_c" / "mapping.json").read_text())
with SessionLocal() as db:
    if not db.scalar(select(RestaurantRow).where(RestaurantRow.name == "Sushi Zen")):
        db.add(RestaurantRow(name="Sushi Zen", cuisine="Japanese", base_url="http://127.0.0.1:8003", auth_type="none",
                             currency="USD", api_mapping=mapping_c)); db.commit()

day = lambda n: (date.today() + timedelta(days=n)).isoformat()
PHONE = "9876501234"
adapter = registry.get_adapter

def expect(part, fn, *a, **k):
    try:
        fn(*a, **k)
    except RestaurantError as e:
        assert part.lower() in e.code.lower(), (part, e.code, e.message)
        return e
    raise AssertionError(f"expected an error containing '{part}'")

# 1 ---- input validation happens before any request is sent
a = adapter(1)
expect("invalid_input", a.check_availability, "2020-01-01", "19:00", 2)
expect("invalid_input", a.check_availability, day(5), "19:00", 0)
expect("invalid_input", a.check_availability, day(5), "19:00", 99)
expect("invalid_input", a.check_availability, day(5), "7pm", 2)
expect("invalid_input", a.check_availability, "tomorrow", "19:00", 2)
expect("missing_information", a.book_table, "John Doe", PHONE, day(5), "19:00", 2)
expect("missing_information", a.book_table, "Snegha", "1234567890", day(5), "19:00", 2)
expect("missing_information", a.book_table, "Snegha", "5555555555", day(5), "19:00", 2)
expect("missing_information", a.cancel_booking, "", PHONE)
expect("missing_information", a.cancel_booking, "1", "123")
expect("missing_information", a.order_items, "1", [])
print("1 validation OK: past date, bad guests/time/date, placeholder name/phone, empty ids all rejected")

# 2 ---- book -> order -> cancel on A, B and C (three different API styles)
for rid, label, unknown in [(1, "A", "99999"), (2, "B", "BK-9999"), (3, "C", "C-999")]:
    a = adapter(rid); d = day(5)
    before = a.check_availability(d, "18:00", 1).seats_left
    r = a.book_table("Snegha", PHONE, d, "18:00", 4)
    assert r.confirmed and r.reservation_id, r
    assert a.check_availability(d, "18:00", 1).seats_left == before - 4
    menu = a.get_menu()
    assert a.order_items(r.reservation_id, [{"item_id": menu[0].id, "qty": 1}]).total > 0
    expect("phone_mismatch", a.cancel_booking, r.reservation_id, "9876509999")
    c = a.cancel_booking(r.reservation_id, "+91 98765 01234")              # different phone formatting still matches
    assert c.status == "cancelled", c
    assert a.check_availability(d, "18:00", 1).seats_left == before        # seats given back
    expect("already_cancelled", a.cancel_booking, r.reservation_id, PHONE)
    expect("cancelled", a.order_items, r.reservation_id, [{"item_id": menu[0].id, "qty": 1}])
    expect("unknown", a.cancel_booking, unknown, PHONE)
    print(f"2 restaurant {label}: book {r.reservation_id} -> order -> wrong phone refused -> cancelled, seats restored {before - 4}->{before}")

# restaurant without a cancel mapping
with SessionLocal() as db:
    row = db.get(RestaurantRow, 1)
    m = json.loads(json.dumps(row.api_mapping)); del m["operations"]["cancel"]
    fake = RestaurantRow(name="NoCancel", base_url=row.base_url, auth_type=row.auth_type, auth_value=row.auth_value, currency="INR", api_mapping=m)
e = expect("unsupported", Adapter(fake).cancel_booking, "1", PHONE); print("2 no cancel mapping ->", e.code, "|", e.message[:60])

# 3 ---- failure handling (httpx patched; nothing real is called)
a = adapter(1); real = httpx.request; d = day(6)
def book(): return a.book_table("Snegha", PHONE, d, "19:00", 2)
with patch("adapter.httpx.request", side_effect=httpx.ConnectError("refused")) as p:
    expect("restaurant_unavailable", book); assert p.call_count == 1
with patch("adapter.httpx.request", side_effect=httpx.ReadTimeout("slow")) as p:
    e = expect("outcome_unknown", book); assert p.call_count == 1 and "Do NOT" in e.message      # never retried
with patch("adapter.httpx.request", side_effect=httpx.ReadTimeout("slow")) as p:
    expect("restaurant_timeout", a.get_menu); assert p.call_count == 2                           # reads retried once
calls = []
def flaky(*args, **kw):
    calls.append(1); return httpx.Response(500, text="boom") if len(calls) == 1 else real(*args, **kw)
with patch("adapter.httpx.request", side_effect=flaky):
    assert len(a.get_menu()) > 5 and len(calls) == 2
with patch("adapter.httpx.request", return_value=httpx.Response(500, text="boom")) as p:
    e = expect("restaurant_error", book); assert p.call_count == 1 and "do NOT tell" in e.message
with patch("adapter.httpx.request", return_value=httpx.Response(200, text="<html>ok</html>")):
    expect("bad_response", book)
with patch("adapter.httpx.request", return_value=httpx.Response(200, json={"reservation_id": 7, "status": "pending"})):
    assert book().confirmed is False
print("3 failures OK: down / timeout (no retry on writes, outcome_unknown) / 500 / garbage reply / pending are never 'confirmed'")

# 4 ---- MCP level
async def mcp_checks():
    params = StdioServerParameters(command=sys.executable, args=["mcp_server.py"], env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = [t.name for t in (await s.list_tools()).tools]; assert "cancel_booking" in names and len(names) == 7
        async def call(n, **kw): return json.loads((await s.call_tool(n, kw)).content[0].text)
        bk = await call("book_table", restaurant_id=2, customer_name="Snegha", phone=PHONE, date=day(7), time="20:00", guests=2)
        assert bk["booking_confirmed"] is True and bk["reservation_id"], bk
        bad = await call("book_table", restaurant_id=2, customer_name="John Doe", phone=PHONE, date=day(7), time="20:00", guests=2)
        assert bad["booking_confirmed"] is False and bad["error"]["code"] == "missing_information", bad
        wrong = await call("cancel_booking", restaurant_id=2, reservation_id=bk["reservation_id"], phone="9876509999")
        assert wrong["cancelled"] is False and wrong["error"]["code"] == "PHONE_MISMATCH", wrong
        ok = await call("cancel_booking", restaurant_id=2, reservation_id=bk["reservation_id"], phone=PHONE)
        assert ok["cancelled"] is True, ok
        unk = await call("get_menu", restaurant_id=99); msg = unk["error"]["message"]
        assert "Spice Garden" in msg and "Bella Trattoria" in msg, msg
        print("4 MCP OK: 7 tools; booking_confirmed/cancelled flags; unknown restaurant lists the valid ones")
asyncio.run(mcp_checks())

# 5 ---- agent level: scripted model drives the real graph + real MCP tools
class Scripted(BaseChatModel):
    script: list = []
    calls: int = 0
    @property
    def _llm_type(self): return "scripted"
    def bind_tools(self, tools, **kw): return self
    def _generate(self, messages, stop=None, run_manager=None, **kw):
        m = self.script[self.calls]; self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=m)])
def tc(name, args, i): return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"t{i}"}])
BOOK = dict(restaurant_id=1, customer_name="Snegha", phone=PHONE, date=day(8), time="19:00", guests=2)

async def agent_checks():
    tools = await ag.load_mcp_tools()
    async def say(script, text, sid):
        agent = await ag.build_agent(model=Scripted(script=script), tools=tools)
        return await ag.chat(agent, sid, text)

    r = await say([AIMessage(content="Great! Your table is booked for 7pm.")], "book me a table", "g1")
    assert r == ag._NOTHING["book"], r
    r = await say([tc("book_table", {**BOOK, "customer_name": "John Doe"}, 1), AIMessage(content="Your table has been booked!")], "yes", "g2")
    assert r.startswith("That booking did NOT go through") and "name" in r.lower(), r
    r = await say([tc("book_table", BOOK, 1), AIMessage(content="Your table is booked! Reservation id 1.")], "yes", "g3")
    assert r == "Your table is booked! Reservation id 1.", r
    rid = "1"
    r = await say([AIMessage(content="I've cancelled your reservation.")], "cancel it", "g4")
    assert r == ag._NOTHING["cancel"], r
    r = await say([tc("cancel_booking", dict(restaurant_id=1, reservation_id=rid, phone="9876509999"), 1),
                   AIMessage(content="Your reservation has been cancelled.")], "yes", "g5")
    assert r.startswith("That cancellation did NOT go through"), r
    r = await say([AIMessage(content="Sorry, I could not book that: the slot is full.")], "book", "g6")
    assert "could not book" in r                                    # honest failure messages pass through untouched
    r = await say([tc("get_menu", {"restaurant_id": "abc"}, 1), AIMessage(content="Which restaurant do you mean?")], "menu", "g7")
    assert r == "Which restaurant do you mean?", r                  # invalid tool arguments do not crash the chat
    print("5 guard OK: hallucinated / failed bookings and cancellations are blocked, real ones and honest errors pass, bad tool args survive")

    os.environ["CHAT_MEMORY"] = "sqlite"; os.environ["CHAT_MEMORY_DB"] = os.path.join(tempfile.mkdtemp(), "mem.sqlite")
    async with ag.checkpointer() as saver:
        ag1 = await ag.build_agent(model=Scripted(script=[AIMessage(content="Hello Snegha!")]), tools=tools, saver=saver)
        await ag.chat(ag1, "mem1", "My name is Snegha")
    async with ag.checkpointer() as saver:                          # a brand-new agent + connection = a restart
        ag2 = await ag.build_agent(model=Scripted(script=[AIMessage(content="You are Snegha.")]), tools=tools, saver=saver)
        await ag.chat(ag2, "mem1", "What is my name?")
        msgs = (await ag2.aget_state({"configurable": {"thread_id": "mem1"}})).values["messages"]
        assert len(msgs) == 4 and "Snegha" in msgs[0].content, msgs
    print("5 memory OK: conversation survived an agent/connection restart (SQLite checkpointer)")
asyncio.run(agent_checks())
print("\nPHASE 6 OK")
