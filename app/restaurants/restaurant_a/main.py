"""Restaurant A: REST / resource style, auth via X-API-Key header."""
import os
from datetime import datetime
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from database import get_db
from seed import seed
import models, schemas

API_KEY = os.getenv("A_API_KEY", "restaurant-a-secret")

def err(status: int, code: str, message: str):
    # Every error has a machine-readable code plus a human message.
    return HTTPException(status, detail={"code": code, "message": message})

def require_key(x_api_key: str | None = Header(default=None)):
    if x_api_key != API_KEY:
        raise err(401, "unauthorized", "Missing or invalid X-API-Key")

@asynccontextmanager
async def lifespan(app):
    seed()
    yield

app = FastAPI(title="Restaurant A", lifespan=lifespan, dependencies=[Depends(require_key)])

@app.exception_handler(HTTPException)
async def http_err(_, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})

@app.exception_handler(RequestValidationError)
async def validation_err(_, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": str(exc.errors())}})

def find_slot(db: Session, date: str, time: str, lock: bool = False):
    q = select(models.Slot).where(models.Slot.date == date, models.Slot.time == time)
    if lock:
        q = q.with_for_update()   # row lock so two bookings can't both take the last seats
    return db.scalar(q)

@app.get("/menu")
def get_menu(db: Session = Depends(get_db)):
    items = db.scalars(select(models.MenuItem).order_by(models.MenuItem.id)).all()
    return {"items": [{"id": i.id, "name": i.name, "price": i.price, "veg": i.veg} for i in items]}

@app.get("/tables/availability")
def availability(date: str = Query(pattern=schemas.YMD), time: str = Query(pattern=schemas.HHMM),
                 guests: int = Query(ge=1), db: Session = Depends(get_db)):
    slot = find_slot(db, date, time)
    free = slot.free_seats if slot else 0
    return {"available": free >= guests, "free_seats": free}

@app.post("/reservations", status_code=201)
def reserve(body: schemas.ReservationIn, db: Session = Depends(get_db)):
    slot = find_slot(db, body.date, body.time, lock=True)
    if not slot:
        raise err(404, "no_such_slot", f"No bookable slot at {body.date} {body.time}")
    if slot.free_seats < body.guests:
        raise err(409, "slot_full", f"Only {slot.free_seats} seats left at {body.date} {body.time}")
    slot.free_seats -= body.guests
    r = models.Reservation(customer_name=body.customer_name, phone=body.phone, guests=body.guests, slot_id=slot.id)
    db.add(r); db.commit()
    return {"reservation_id": r.id, "status": r.status}

def get_reservation(db, rid: int):
    r = db.get(models.Reservation, rid)
    if not r:
        raise err(404, "unknown_reservation", f"Reservation {rid} not found")
    return r

def digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())

@app.post("/reservations/{rid}/cancel")
def cancel(rid: int, body: schemas.CancelIn, db: Session = Depends(get_db)):
    """Cancel a reservation. Needs the phone number used to book (stops people cancelling each other's bookings)."""
    r = get_reservation(db, rid)
    if r.status == "cancelled":
        raise err(409, "already_cancelled", f"Reservation {rid} is already cancelled")
    if digits(body.phone)[-6:] != digits(r.phone)[-6:]:
        raise err(403, "phone_mismatch", "That phone number does not match the reservation")
    slot = db.scalar(select(models.Slot).where(models.Slot.id == r.slot_id).with_for_update())
    if datetime.strptime(f"{slot.date} {slot.time}", "%Y-%m-%d %H:%M") < datetime.now():
        raise err(409, "too_late", "That reservation time has already passed")
    slot.free_seats += r.guests          # give the seats back
    r.status = "cancelled"
    db.commit()
    return {"reservation_id": r.id, "status": "cancelled", "seats_released": r.guests}

@app.post("/orders", status_code=201)
def order(body: schemas.OrderIn, db: Session = Depends(get_db)):
    if get_reservation(db, body.reservation_id).status == "cancelled":
        raise err(409, "reservation_cancelled", "This reservation was cancelled, so food cannot be ordered for it")
    total, lines = 0.0, []
    for it in body.items:
        m = db.get(models.MenuItem, it.item_id)
        if not m:
            raise err(422, "invalid_item", f"Menu item {it.item_id} does not exist")
        total += m.price * it.qty
        lines.append((m.id, it.qty))
    o = models.Order(reservation_id=body.reservation_id, total=total)
    db.add(o); db.flush()
    db.add_all(models.OrderLine(order_id=o.id, item_id=i, qty=q) for i, q in lines)
    db.commit()
    return {"order_id": o.id, "total": o.total, "status": o.status}

@app.post("/feedback", status_code=201)
def feedback(body: schemas.FeedbackIn, db: Session = Depends(get_db)):
    get_reservation(db, body.reservation_id)
    f = models.Feedback(reservation_id=body.reservation_id, rating=body.rating, comment=body.comment)
    db.add(f); db.commit()
    return {"id": f.id, "status": "received"}

@app.get("/reservations")
def list_reservations(date: str = Query(pattern=schemas.YMD), db: Session = Depends(get_db)):
    rows = db.execute(select(models.Reservation, models.Slot)
                      .join(models.Slot, models.Reservation.slot_id == models.Slot.id)
                      .where(models.Slot.date == date).order_by(models.Slot.time)).all()
    return {"date": date, "reservations": [
        {"id": r.id, "time": s.time, "customer_name": r.customer_name, "phone": r.phone, "guests": r.guests, "status": r.status}
        for r, s in rows]}
