"""Phase 3 check: launches mcp_server.py over stdio as a real MCP client would.
Needs restaurants A and B running and the registry seeded.   python test_phase3.py"""
import asyncio, json, os, sys
from datetime import date, timedelta
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import seed_registry; seed_registry.seed()   # make sure A and B are registered

DAY = (date.today() + timedelta(days=3)).isoformat()

def show(label, result):
    text = result.content[0].text if result.content else ""
    print(f"{label}: {text[:200]}")
    try: return json.loads(text)
    except ValueError: return text

async def main():
    params = StdioServerParameters(command=sys.executable, args=["mcp_server.py"], env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = (await s.list_tools()).tools
        print("tools:", [t.name for t in tools])
        assert len(tools) == 7
        print("order_items schema:", json.dumps(next(t for t in tools if t.name == "order_items").inputSchema)[:300], "\n")
        rs = show("list_restaurants", await s.call_tool("list_restaurants", {}))
        for rid in (1, 2):
            print(f"--- restaurant {rid}")
            menu = show("get_menu", await s.call_tool("get_menu", {"restaurant_id": rid}))["items"]
            show("availability", await s.call_tool("check_availability", {"restaurant_id": rid, "date": DAY, "time": "20:00", "guests": 4}))
            res = show("book", await s.call_tool("book_table", {"restaurant_id": rid, "customer_name": "Snegha", "phone": "9876501234", "date": DAY, "time": "20:00", "guests": 4}))
            rsv = res["reservation_id"]
            show("order", await s.call_tool("order_items", {"restaurant_id": rid, "reservation_id": rsv, "items": [{"item_id": menu[0]["id"], "qty": 2}]}))
            show("feedback", await s.call_tool("submit_feedback", {"restaurant_id": rid, "reservation_id": rsv, "rating": 5, "comment": "Lovely"}))
            show("bad item", await s.call_tool("order_items", {"restaurant_id": rid, "reservation_id": rsv, "items": [{"item_id": "9999", "qty": 1}]}))
            for _ in range(2):  # 4 + 20 + 20 > capacity at both restaurants, so the 2nd attempt must fail
                full = await s.call_tool("book_table", {"restaurant_id": rid, "customer_name": "X", "phone": "9876501234", "date": DAY, "time": "20:00", "guests": 20})
            show("not enough seats", full)
        show("unknown restaurant", await s.call_tool("get_menu", {"restaurant_id": 99}))
        show("bad rating", await s.call_tool("submit_feedback", {"restaurant_id": 1, "reservation_id": "1", "rating": 9}))
        print("\nPHASE 3 OK")
asyncio.run(main())
