"""Read-only pages to browse each restaurant: /restaurants (cards) and /restaurants/{id} (menu + seat check).
They use the SAME registry + adapter as the chatbot, so a restaurant added in /admin shows up here automatically."""
from datetime import date, timedelta
from pathlib import Path
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
import registry
from adapter import RestaurantError
from database import SessionLocal
from models import RestaurantRow

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
TIMES = [f"{h:02d}:00" for h in range(12, 22)]

@router.get("/restaurants", response_class=HTMLResponse)
def restaurants_page(request: Request):
    with SessionLocal() as db:
        rows = db.scalars(select(RestaurantRow).order_by(RestaurantRow.id)).all()
    return templates.TemplateResponse(request, "restaurants.html", {"rows": rows})

@router.get("/restaurants/{rid}", response_class=HTMLResponse)
def restaurant_page(request: Request, rid: int):
    ctx = {"rid": rid, "menu": [], "error": None, "r": None, "times": TIMES,
           "tomorrow": (date.today() + timedelta(days=1)).isoformat(), "today": date.today().isoformat()}
    with SessionLocal() as db:
        ctx["r"] = db.get(RestaurantRow, rid)
    try:
        ctx["menu"] = registry.get_adapter(rid).get_menu()        # raises if unknown / disabled / unreachable
    except RestaurantError as e:
        ctx["error"] = e.message
    return templates.TemplateResponse(request, "restaurant_detail.html", ctx)

@router.post("/restaurants/{rid}/availability", response_class=HTMLResponse)
def availability(rid: int, date: str = Form(...), time: str = Form(...), guests: int = Form(...)):
    """HTMX: returns a small result snippet."""
    try:
        a = registry.get_adapter(rid).check_availability(date, time, guests)
    except RestaurantError as e:
        return HTMLResponse(f'<p class="bad">✘ {e.message}</p>')
    if a.available:
        return HTMLResponse(f'<p class="ok">✔ Table for {guests} is available ({a.seats_left} seats free at {time}).</p>')
    return HTMLResponse(f'<p class="bad">✘ Not enough seats for {guests} ({a.seats_left} free at {time}). Try another time.</p>')
