"""Restaurant C (demo for the admin UI): a THIRD API style, deliberately unlike A and B.
JSON-RPC 2.0 over ONE endpoint (POST /rpc), no auth, dates like "16/11/2026 19:00" (one string),
prices as decimal STRINGS in USD, and errors returned with HTTP 200 inside {"error": {...}}.
Uses SQLite (C_DATABASE_URL to override). Run:  uvicorn main:app --port 8003"""
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from fastapi import FastAPI, Request
from sqlalchemy import create_engine, inspect, text, String, Integer, Boolean, select, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

URL = os.getenv("C_DATABASE_URL", "sqlite:///restaurant_c.db")
engine = create_engine(URL, connect_args={"check_same_thread": False} if URL.startswith("sqlite") else {})
Session = sessionmaker(bind=engine, autoflush=False)

class Base(DeclarativeBase): pass
class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(10), unique=True)
    label: Mapped[str] = mapped_column(String(100))
    cents: Mapped[int] = mapped_column(Integer)
    vegetarian: Mapped[bool] = mapped_column(Boolean)
class Seat(Base):
    __tablename__ = "seats"
    id: Mapped[int] = mapped_column(primary_key=True)
    when: Mapped[str] = mapped_column(String(16), unique=True)      # "YYYY-MM-DD HH:MM"
    free: Mapped[int] = mapped_column(Integer)
class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    who: Mapped[str] = mapped_column(String(100)); phone: Mapped[str] = mapped_column(String(20))
    people: Mapped[int] = mapped_column(Integer); seat_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="booked")
class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(Integer); cents: Mapped[int] = mapped_column(Integer)
class Score(Base):
    __tablename__ = "scores"
    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(Integer); score: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(500))

MENU = [("S01", "Salmon Nigiri (2pc)", 650, False), ("S02", "Tuna Sashimi", 900, False), ("S03", "Dragon Roll", 1450, False),
        ("S04", "Veg Maki Roll", 800, True), ("S05", "Edamame", 500, True), ("S06", "Miso Soup", 400, True),
        ("S07", "Chicken Katsu Curry", 1350, False), ("S08", "Vegetable Tempura", 900, True),
        ("S09", "Ramen Shoyu", 1250, False), ("S10", "Matcha Ice Cream", 600, True)]

def seed():
    Base.metadata.create_all(engine)
    # older restaurant_c databases have no bookings.status column: add it in place
    if "status" not in [c["name"] for c in inspect(engine).get_columns("bookings")]:
        with engine.begin() as cx:
            cx.execute(text("ALTER TABLE bookings ADD COLUMN status VARCHAR(20) DEFAULT 'booked'"))
    with Session() as db:
        if db.scalar(select(func.count()).select_from(Dish)) == 0:
            db.add_all(Dish(sku=a, label=b, cents=c, vegetarian=d) for a, b, c, d in MENU)
        for d in range(14):
            for h in range(12, 22):
                w = f"{date.today() + timedelta(days=d)} {h:02d}:00"
                if not db.scalar(select(Seat.id).where(Seat.when == w)):
                    db.add(Seat(when=w, free=16))
        db.commit()

class Rpc(Exception):
    def __init__(self, code, message, data): self.code, self.message, self.data = code, message, data

def money(c): return f"{c / 100:.2f}"
def seat_for(db, when: str, lock=False):
    try: iso = datetime.strptime(when, "%d/%m/%Y %H:%M").strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError): raise Rpc(-32602, f"'{when}' is not DD/MM/YYYY HH:MM", "bad_date")
    q = select(Seat).where(Seat.when == iso)
    return db.scalar(q.with_for_update() if lock else q)
def booking_for(db, ref):
    b = db.get(Booking, int(str(ref).removeprefix("C-") or 0)) if str(ref).removeprefix("C-").isdigit() else None
    if not b: raise Rpc(-32001, f"Booking {ref} not found", "unknown_booking")
    return b

def menu_list(db, p):
    return {"dishes": [{"sku": d.sku, "label": d.label, "cost": money(d.cents), "vegetarian": d.vegetarian}
                       for d in db.scalars(select(Dish).order_by(Dish.id))]}
def seats_query(db, p):
    s = seat_for(db, p.get("when")); return {"free": s.free if s else 0}
def booking_create(db, p):
    s = seat_for(db, p.get("when"), lock=True); n = int(p.get("people", 0))
    if not s: raise Rpc(-32002, "No bookable slot at that time", "no_such_slot")
    if n < 1: raise Rpc(-32602, "people must be at least 1", "bad_params")
    if s.free < n: raise Rpc(-32003, f"Only {s.free} seats left at that time", "slot_full")
    s.free -= n
    b = Booking(who=p["who"]["name"], phone=p["who"]["phone"], people=n, seat_id=s.id, status="booked"); db.add(b); db.commit()
    return {"ref": f"C-{b.id:03d}", "state": "booked"}
def booking_cancel(db, p):
    b = booking_for(db, p.get("ref"))
    if (b.status or "booked") == "cancelled": raise Rpc(-32005, f"Booking C-{b.id:03d} is already cancelled", "already_cancelled")
    dg = lambda x: "".join(ch for ch in str(x) if ch.isdigit())[-6:]
    if dg(p.get("phone", "")) != dg(b.phone): raise Rpc(-32006, "That phone number does not match the booking", "phone_mismatch")
    s = db.scalar(select(Seat).where(Seat.id == b.seat_id).with_for_update())
    if datetime.strptime(s.when, "%Y-%m-%d %H:%M") < datetime.now(): raise Rpc(-32007, "That booking time has already passed", "too_late")
    s.free += b.people; b.status = "cancelled"; db.commit()
    return {"ref": f"C-{b.id:03d}", "state": "cancelled", "released": b.people}
def order_create(db, p):
    b = booking_for(db, p.get("ref")); total = 0
    if (b.status or "booked") == "cancelled": raise Rpc(-32008, "This booking was cancelled, so food cannot be ordered for it", "booking_cancelled")
    for ln in p.get("lines", []):
        d = db.scalar(select(Dish).where(Dish.sku == ln.get("sku")))
        if not d: raise Rpc(-32004, f"Unknown dish {ln.get('sku')}", "invalid_dish")
        total += d.cents * int(ln.get("n", 1))
    o = Order(booking_id=b.id, cents=total); db.add(o); db.commit()
    return {"order": f"O-{o.id:03d}", "amount": money(total), "state": "received"}
def booking_list(db, p):
    day = str(p.get("day", ""))
    rows = db.execute(select(Booking, Seat).join(Seat, Booking.seat_id == Seat.id)
                      .where(Seat.when.like(f"{day} %")).order_by(Seat.when)).all()
    return {"bookings": [{"ref": f"C-{b.id:03d}", "time": s.when[11:], "who": b.who, "phone": b.phone,
                          "people": b.people, "status": b.status or "booked"} for b, s in rows]}
def feedback_add(db, p):
    b = booking_for(db, p.get("ref")); sc = int(p.get("score", 0))
    if not 1 <= sc <= 5: raise Rpc(-32602, "score must be 1-5", "bad_params")
    f = Score(booking_id=b.id, score=sc, note=p.get("note", "")); db.add(f); db.commit()
    return {"id": f.id, "state": "saved"}

METHODS = {"menu.list": menu_list, "seats.query": seats_query, "booking.create": booking_create,
           "booking.cancel": booking_cancel, "order.create": order_create, "feedback.add": feedback_add,
           "booking.list": booking_list}

@asynccontextmanager
async def lifespan(app):
    seed(); yield

app = FastAPI(title="Restaurant C (JSON-RPC)", lifespan=lifespan)

@app.post("/rpc")
async def rpc(request: Request):
    body = await request.json(); rid = body.get("id")
    fn = METHODS.get(body.get("method"))
    if not fn:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found", "data": "no_such_method"}}
    try:
        with Session() as db:
            return {"jsonrpc": "2.0", "id": rid, "result": fn(db, body.get("params") or {})}
    except Rpc as e:       # note: HTTP 200 even for errors (JSON-RPC convention)
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": e.code, "message": e.message, "data": e.data}}
