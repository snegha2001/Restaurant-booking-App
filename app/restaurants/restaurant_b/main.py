"""Restaurant B: RPC / action style, Bearer token, DD-MM-YYYY dates, prices in paise,
and every response wrapped in {"status": ..., "data": ...}."""
import os
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI, Depends, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from database import get_db
from seed import seed
import models, schemas

TOKEN = os.getenv("B_BEARER_TOKEN", "restaurant-b-secret")

class ApiError(Exception):
    def __init__(self, http: int, code: str, message: str):
        self.http, self.code, self.message = http, code, message

def ok(data):                      # the "nested response envelope"
    return {"status": "ok", "data": data}

def require_token(authorization: str | None = Header(default=None)):
    if authorization != f"Bearer {TOKEN}":
        raise ApiError(401, "AUTH_FAILED", "Missing or invalid bearer token")

@asynccontextmanager
async def lifespan(app):
    seed()
    yield

app = FastAPI(title="Restaurant B", lifespan=lifespan)
rpc = dict(dependencies=[Depends(require_token)])

@app.exception_handler(ApiError)
async def api_err(_: Request, e: ApiError):
    return JSONResponse(status_code=e.http, content={"status": "error", "code": e.code, "message": e.message})

@app.exception_handler(RequestValidationError)
async def validation_err(_: Request, e: RequestValidationError):
    return JSONResponse(status_code=422, content={"status": "error", "code": "BAD_REQUEST", "message": str(e.errors())})

def to_iso(day: str) -> str:
    """B talks DD-MM-YYYY; we store YYYY-MM-DD so it sorts nicely."""
    try:
        return datetime.strptime(day, "%d-%m-%Y").strftime("%Y-%m-%d")
    except ValueError:
        raise ApiError(422, "BAD_DATE", f"'{day}' is not a valid DD-MM-YYYY date")

def find_slot(db: Session, slot: schemas.Slot, lock=False):
    q = select(models.SeatSlot).where(models.SeatSlot.day == to_iso(slot.day), models.SeatSlot.hour == slot.hour)
    return db.scalar(q.with_for_update() if lock else q)

def find_booking(db: Session, ref: str):
    b = db.scalar(select(models.Booking).where(models.Booking.ref == ref))
    if not b:
        raise ApiError(404, "UNKNOWN_BOOKING", f"Booking {ref} not found")
    return b

@app.post("/api/v2/getMenu", **rpc)
def get_menu(db: Session = Depends(get_db)):
    cats = db.scalars(select(models.Category).order_by(models.Category.id)).all()
    out = []
    for c in cats:
        dishes = db.scalars(select(models.Dish).where(models.Dish.category_id == c.id)).all()
        out.append({"name": c.name, "dishes": [{"code": d.code, "title": d.title, "price_minor": d.price_minor} for d in dishes]})
    return ok({"categories": out})

@app.post("/api/v2/checkSeats", **rpc)
def check_seats(body: schemas.CheckSeatsIn, db: Session = Depends(get_db)):
    s = find_slot(db, body.slot)
    return ok({"seats_left": s.seats_left if s else 0})

@app.post("/api/v2/reserve", **rpc)
def reserve(body: schemas.ReserveIn, db: Session = Depends(get_db)):
    s = find_slot(db, body.slot, lock=True)
    if not s:
        raise ApiError(404, "NO_SUCH_SLOT", f"No bookable slot at {body.slot.day} {body.slot.hour}")
    if s.seats_left < body.party_size:
        raise ApiError(409, "SLOT_FULL", f"Only {s.seats_left} seats left at {body.slot.day} {body.slot.hour}")
    s.seats_left -= body.party_size
    b = models.Booking(ref="TMP", guest_name=body.guest.name, mobile=body.guest.mobile,
                       party_size=body.party_size, slot_id=s.id)
    db.add(b); db.flush()
    b.ref = f"BK-{b.id:04d}"
    db.commit()
    return ok({"booking_ref": b.ref, "state": b.state})

def digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())

@app.post("/api/v2/cancelBooking", **rpc)
def cancel_booking(body: schemas.CancelIn, db: Session = Depends(get_db)):
    b = find_booking(db, body.booking_ref)
    if b.state == "CANCELLED":
        raise ApiError(409, "ALREADY_CANCELLED", f"Booking {b.ref} is already cancelled")
    if digits(body.mobile)[-6:] != digits(b.mobile)[-6:]:
        raise ApiError(403, "PHONE_MISMATCH", "That mobile number does not match the booking")
    s = db.scalar(select(models.SeatSlot).where(models.SeatSlot.id == b.slot_id).with_for_update())
    if datetime.strptime(f"{s.day} {s.hour}", "%Y-%m-%d %H:%M") < datetime.now():
        raise ApiError(409, "TOO_LATE", "That booking time has already passed")
    s.seats_left += b.party_size
    b.state = "CANCELLED"
    db.commit()
    return ok({"booking_ref": b.ref, "state": b.state, "seats_released": b.party_size})

@app.post("/api/v2/placeOrder", **rpc)
def place_order(body: schemas.PlaceOrderIn, db: Session = Depends(get_db)):
    b = find_booking(db, body.booking_ref)
    if b.state == "CANCELLED":
        raise ApiError(409, "BOOKING_CANCELLED", "This booking was cancelled, so food cannot be ordered for it")
    total, lines = 0, []
    for ln in body.lines:
        d = db.scalar(select(models.Dish).where(models.Dish.code == ln.code))
        if not d:
            raise ApiError(422, "INVALID_DISH", f"Dish code {ln.code} does not exist")
        total += d.price_minor * ln.quantity
        lines.append((d.id, ln.quantity))
    o = models.FoodOrder(order_no="TMP", booking_id=b.id, grand_total_minor=total)
    db.add(o); db.flush()
    o.order_no = f"ORD-{o.id:04d}"
    db.add_all(models.FoodOrderLine(order_id=o.id, dish_id=i, quantity=q) for i, q in lines)
    db.commit()
    return ok({"order_no": o.order_no, "grand_total_minor": total, "state": o.state})

@app.post("/api/v2/submitReview", **rpc)
def submit_review(body: schemas.ReviewIn, db: Session = Depends(get_db)):
    b = find_booking(db, body.booking_ref)
    r = models.Review(booking_id=b.id, stars=body.stars, text=body.text)
    db.add(r); db.commit()
    return ok({"review_id": r.id, "state": "PUBLISHED"})

@app.post("/api/v2/listBookings", **rpc)
def list_bookings(body: schemas.ListBookingsIn, db: Session = Depends(get_db)):
    rows = db.execute(select(models.Booking, models.SeatSlot)
                      .join(models.SeatSlot, models.Booking.slot_id == models.SeatSlot.id)
                      .where(models.SeatSlot.day == to_iso(body.day)).order_by(models.SeatSlot.hour)).all()
    return ok({"bookings": [{"ref": b.ref, "time": s.hour, "guest_name": b.guest_name, "mobile": b.mobile,
                             "party_size": b.party_size, "state": b.state} for b, s in rows]})
