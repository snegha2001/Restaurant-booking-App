"""Phase 2 check: needs restaurants A and B running.   python test_phase2.py"""
from datetime import date, timedelta
from sqlalchemy import select
import seed_registry, registry
from adapter import RestaurantError
from database import SessionLocal
from models import RestaurantRow

seed_registry.seed()
day = (date.today() + timedelta(days=2)).isoformat()
rs = registry.list_restaurants()
print("restaurants:", rs)
for r in rs:
    a = registry.get_adapter(r.id)
    menu = a.get_menu()
    print(f"\n== {r.name}: {len(menu)} items, first: {menu[0]}")
    print("availability:", a.check_availability(day, "19:00", 4))
    res = a.book_table("Snegha", "9876501234", day, "19:00", 4)
    print("booked:", res)
    item = menu[0].id
    order = a.order_items(res.reservation_id, [{"item_id": item, "qty": 2}])
    print("order:", order, "(expected total", round(menu[0].price * 2, 2), ")")
    assert order.total == round(menu[0].price * 2, 2)
    print("feedback:", a.submit_feedback(res.reservation_id, 5, "Great"))
    for label, fn in [("slot full", lambda: [a.book_table("X", "9876501234", day, "19:00", 20) for _ in range(3)]),
                      ("invalid item", lambda: a.order_items(res.reservation_id, [{"item_id": "9999", "qty": 1}])),
                      ("unknown reservation", lambda: a.order_items("999999" if r.id == 1 else "BK-9999", [{"item_id": item, "qty": 1}])),
                      ("bad date", lambda: a.check_availability("15/11/2026", "19:00", 2))]:
        try:
            fn(); print("!! no error for", label)
        except RestaurantError as e:
            print(f"  error [{label}] ->", e.code, "|", e.message[:70])

# disable + unreachable
with SessionLocal() as db:
    row = db.scalar(select(RestaurantRow).where(RestaurantRow.name == "Bella Trattoria"))
    row.is_active = False; db.commit(); bid = row.id
print("\nactive after disabling B:", [r.name for r in registry.list_restaurants()])
try: registry.get_adapter(bid)
except RestaurantError as e: print("  disabled ->", e.code)
with SessionLocal() as db:
    row = db.get(RestaurantRow, bid); row.is_active = True; row.base_url = "http://127.0.0.1:9"; db.commit()
try: registry.get_adapter(bid).get_menu()
except RestaurantError as e: print("  down ->", e.code, "|", e.message)
with SessionLocal() as db:
    row = db.get(RestaurantRow, bid); row.base_url = "http://127.0.0.1:8002"; db.commit()
print("test_connection:", registry.get_adapter(bid).test_connection())
print("\nPHASE 2 OK")
