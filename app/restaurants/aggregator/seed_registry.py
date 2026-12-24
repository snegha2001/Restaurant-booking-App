"""Register restaurants A and B through the SAME mechanism an admin would use: rows + JSON mapping.
Nothing in adapter.py knows about either of them.   python seed_registry.py"""
import os
from sqlalchemy import select
from database import SessionLocal
from models import RestaurantRow
from registry import init_db

# ---- Restaurant A: REST/resource style ----
MAPPING_A = {
    "options": {"date_format": "%Y-%m-%d", "time_format": "%H:%M", "price_unit": "major", "auth_header": "X-API-Key"},
    "errors": {"code": "$.error.code", "message": "$.error.message"},
    "operations": {
        "menu": {"method": "GET", "path": "/menu",
                 "response": {"items_path": "$.items[*]",
                              "fields": {"id": "$.id", "name": "$.name", "price": "$.price", "veg": "$.veg"}}},
        "availability": {"method": "GET", "path": "/tables/availability",
                         "query": {"date": "{{date}}", "time": "{{time}}", "guests": "{{guests}}"},
                         "response": {"fields": {"available": "$.available", "seats_left": "$.free_seats"}}},
        "book": {"method": "POST", "path": "/reservations",
                 "body": {"customer_name": "{{customer_name}}", "phone": "{{phone}}",
                          "date": "{{date}}", "time": "{{time}}", "guests": "{{guests}}"},
                 "response": {"fields": {"reservation_id": "$.reservation_id", "status": "$.status"}}},
        "order": {"method": "POST", "path": "/orders",
                  "body": {"reservation_id": "{{reservation_id | int}}",
                           "items": {"$for": "items", "as": "it",
                                     "template": {"item_id": "{{it.item_id | int}}", "qty": "{{it.qty}}"}}},
                  "response": {"fields": {"order_id": "$.order_id", "total": "$.total", "status": "$.status"}}},
        "cancel": {"method": "POST", "path": "/reservations/{{reservation_id | int}}/cancel",
                   "body": {"phone": "{{phone}}"},
                   "response": {"fields": {"reservation_id": "$.reservation_id", "status": "$.status"}}},
        "feedback": {"method": "POST", "path": "/feedback",
                     "body": {"reservation_id": "{{reservation_id | int}}", "rating": "{{rating}}", "comment": "{{comment}}"},
                     "response": {"fields": {"id": "$.id", "status": "$.status"}}},
    },
}

# ---- Restaurant B: RPC style, nested envelope, DD-MM-YYYY, paise ----
MAPPING_B = {
    "options": {"date_format": "%d-%m-%Y", "time_format": "%H:%M", "price_unit": "minor"},
    "errors": {"code": "$.code", "message": "$.message"},
    "operations": {
        "menu": {"method": "POST", "path": "/api/v2/getMenu",
                 "response": {"items_path": "$.data.categories[*].dishes[*]",
                              "fields": {"id": "$.code", "name": "$.title", "price": "$.price_minor", "veg": None}}},
        "availability": {"method": "POST", "path": "/api/v2/checkSeats",
                         "body": {"slot": {"day": "{{date}}", "hour": "{{time}}"}, "party_size": "{{guests}}"},
                         "response": {"fields": {"available": None, "seats_left": "$.data.seats_left"}}},
        "book": {"method": "POST", "path": "/api/v2/reserve",
                 "body": {"guest": {"name": "{{customer_name}}", "mobile": "{{phone}}"},
                          "slot": {"day": "{{date}}", "hour": "{{time}}"}, "party_size": "{{guests}}"},
                 "response": {"fields": {"reservation_id": "$.data.booking_ref", "status": "$.data.state"}}},
        "order": {"method": "POST", "path": "/api/v2/placeOrder",
                  "body": {"booking_ref": "{{reservation_id}}",
                           "lines": {"$for": "items", "as": "it",
                                     "template": {"code": "{{it.item_id}}", "quantity": "{{it.qty}}"}}},
                  "response": {"fields": {"order_id": "$.data.order_no", "total": "$.data.grand_total_minor", "status": "$.data.state"}}},
        "cancel": {"method": "POST", "path": "/api/v2/cancelBooking",
                   "body": {"booking_ref": "{{reservation_id}}", "mobile": "{{phone}}"},
                   "response": {"fields": {"reservation_id": "$.data.booking_ref", "status": "$.data.state"}}},
        "feedback": {"method": "POST", "path": "/api/v2/submitReview",
                     "body": {"booking_ref": "{{reservation_id}}", "stars": "{{rating}}", "text": "{{comment}}"},
                     "response": {"fields": {"id": "$.data.review_id", "status": "$.data.state"}}},
    },
}

RESTAURANTS = [
    dict(name="Spice Garden", cuisine="North Indian", base_url=os.getenv("A_URL", "http://127.0.0.1:8001"),
         auth_type="api_key", auth_value=os.getenv("A_API_KEY", "restaurant-a-secret"), api_mapping=MAPPING_A),
    dict(name="Bella Trattoria", cuisine="Italian", base_url=os.getenv("B_URL", "http://127.0.0.1:8002"),
         auth_type="bearer", auth_value=os.getenv("B_BEARER_TOKEN", "restaurant-b-secret"), api_mapping=MAPPING_B),
]

def seed():
    init_db()
    with SessionLocal() as db:
        for r in RESTAURANTS:
            row = db.scalar(select(RestaurantRow).where(RestaurantRow.name == r["name"]))
            if row:
                for k, v in r.items():
                    setattr(row, k, v)
            else:
                db.add(RestaurantRow(**r))
        db.commit()

if __name__ == "__main__":
    seed()
    print("Registry seeded with Spice Garden (A) and Bella Trattoria (B).")
