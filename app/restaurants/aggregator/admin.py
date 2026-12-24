"""ADMIN UI ("MCP as UI"): Jinja2 pages + HTMX buttons. Editing a row here is all it takes to add, change
or disable a restaurant: the MCP tools re-read the registry on every call, so there is no restart.
Adding a restaurant asks for each required input as its own field; the API mapping is built from those answers.
The raw JSON mapping box stays for restaurants whose API does not fit the standard pattern.
(No login: this is a local learning project. Add auth before exposing it anywhere.)"""
import copy
import json
from pathlib import Path
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from adapter import Adapter
from database import SessionLocal
from models import RestaurantRow

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))

OPS = ["menu", "availability", "book", "order", "feedback"]
OPTIONAL_OPS = ["cancel"]      # a restaurant without online cancellation can simply omit it
ENDPOINTS = [("menu", "Menu"), ("availability", "Seat availability"), ("book", "Book table"),
             ("order", "Order food"), ("feedback", "Feedback"), ("cancel", "Cancel booking")]
AUTH_TYPES = ["none", "api_key", "bearer"]
DATE_FORMATS = [("2026-11-20  (YYYY-MM-DD)", "%Y-%m-%d"), ("20-11-2026  (DD-MM-YYYY)", "%d-%m-%Y"),
                ("20/11/2026  (DD/MM/YYYY)", "%d/%m/%Y")]
PRICE_UNITS = ["major", "minor"]
SKELETON = {
    "options": {"date_format": "%Y-%m-%d", "time_format": "%H:%M", "price_unit": "major", "auth_header": "X-API-Key"},
    "errors": {"code": "$.error.code", "message": "$.error.message"},
    "operations": {
        "menu": {"method": "GET", "path": "/menu",
                 "response": {"items_path": "$.items[*]", "fields": {"id": "$.id", "name": "$.name", "price": "$.price", "veg": "$.veg"}}},
        "availability": {"method": "GET", "path": "/availability", "query": {"date": "{{date}}", "time": "{{time}}", "guests": "{{guests}}"},
                         "response": {"fields": {"available": "$.available", "seats_left": "$.free_seats"}}},
        "book": {"method": "POST", "path": "/book",
                 "body": {"name": "{{customer_name}}", "phone": "{{phone}}", "date": "{{date}}", "time": "{{time}}", "guests": "{{guests}}"},
                 "response": {"fields": {"reservation_id": "$.id", "status": "$.status"}}},
        "order": {"method": "POST", "path": "/order",
                  "body": {"reservation_id": "{{reservation_id}}", "items": {"$for": "items", "as": "it", "template": {"item_id": "{{it.item_id}}", "qty": "{{it.qty}}"}}},
                  "response": {"fields": {"order_id": "$.id", "total": "$.total", "status": "$.status"}}},
        "cancel": {"method": "POST", "path": "/cancel",
                   "body": {"reservation_id": "{{reservation_id}}", "phone": "{{phone}}"},
                   "response": {"fields": {"reservation_id": "$.id", "status": "$.status"}}},
        "feedback": {"method": "POST", "path": "/feedback",
                     "body": {"reservation_id": "{{reservation_id}}", "rating": "{{rating}}", "comment": "{{comment}}"},
                     "response": {"fields": {"id": "$.id", "status": "$.status"}}},
    },
}

def validate_mapping(text: str):
    """Returns (mapping, error). Catches the typical mistakes before they are saved."""
    try:
        m = json.loads(text)
    except ValueError as e:
        return None, f"Mapping is not valid JSON: {e}"
    ops = m.get("operations") if isinstance(m, dict) else None
    if not isinstance(ops, dict):
        return None, 'Mapping needs an "operations" object.'
    for op in OPS + [o for o in OPTIONAL_OPS if o in ops]:
        spec = ops.get(op)
        if not isinstance(spec, dict):
            return None, f'Missing operation "{op}" (required: {", ".join(OPS)}).'
        if spec.get("method", "").upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"} or not spec.get("path"):
            return None, f'Operation "{op}" needs a valid "method" and a "path".'
        if not isinstance(spec.get("response", {}).get("fields"), dict):
            return None, f'Operation "{op}" needs response.fields.'
    if "items_path" not in ops["menu"]["response"]:
        return None, 'menu.response needs "items_path" (JSONPath to each menu item).'
    return m, None

def defaults_from(m: dict) -> dict:
    """The form's structured fields, read from a mapping (used to pre-fill the form)."""
    o, ops = m.get("options", {}), m.get("operations", {})
    d = {f"path_{op}": ops.get(op, {}).get("path", "") for op in OPS + OPTIONAL_OPS}
    d.update(date_format=o.get("date_format", "%Y-%m-%d"), price_unit=o.get("price_unit", "major"),
             auth_header=o.get("auth_header", "X-API-Key"))
    return d

def apply_fields(base: dict, f: dict) -> dict:
    """Builds a mapping: the base mapping (SKELETON for a new restaurant, the stored one when editing) with the form's answers applied."""
    m = copy.deepcopy(base)
    o = m.setdefault("options", {})
    o["date_format"] = f.get("date_format") or o.get("date_format", "%Y-%m-%d")
    o["price_unit"] = f.get("price_unit") or o.get("price_unit", "major")
    o["auth_header"] = f.get("auth_header", "").strip() or o.get("auth_header", "X-API-Key")
    ops = m.setdefault("operations", {})
    for op in OPS + OPTIONAL_OPS:
        path = f.get(f"path_{op}", "").strip()
        if path:
            spec = ops.get(op) or copy.deepcopy(SKELETON["operations"][op])
            spec["path"] = path
            ops[op] = spec
        elif op in OPTIONAL_OPS:
            ops.pop(op, None)
    return m

def ctx(r, v: dict, mapping_text: str, error):
    return {"r": r, "v": v, "mapping_text": mapping_text, "error": error, "auth_types": AUTH_TYPES,
            "date_formats": DATE_FORMATS, "price_units": PRICE_UNITS, "endpoints": ENDPOINTS}

def get_row(db, rid):
    return db.get(RestaurantRow, rid)

@router.get("", response_class=HTMLResponse)
def list_page(request: Request):
    with SessionLocal() as db:
        rows = db.scalars(select(RestaurantRow).order_by(RestaurantRow.id)).all()
    return templates.TemplateResponse(request, "admin_list.html", {"rows": rows})

@router.get("/new", response_class=HTMLResponse)
def new_page(request: Request):
    v = {"currency": "INR", "auth_type": "none", **defaults_from(SKELETON)}
    return templates.TemplateResponse(request, "admin_form.html", ctx(None, v, "", None))

@router.get("/{rid}/edit", response_class=HTMLResponse)
def edit_page(request: Request, rid: int):
    with SessionLocal() as db:
        r = get_row(db, rid)
    if not r:
        return RedirectResponse("/admin", status_code=303)
    v = {"name": r.name, "cuisine": r.cuisine or "", "base_url": r.base_url, "auth_type": r.auth_type,
         "currency": r.currency, **defaults_from(r.api_mapping)}
    return templates.TemplateResponse(request, "admin_form.html", ctx(r, v, "", None))

def save(request: Request, rid: int | None, f: dict):
    name, base_url = f.get("name", "").strip(), f.get("base_url", "").strip()
    raw = f.get("api_mapping", "").strip()
    with SessionLocal() as db:
        row = get_row(db, rid) if rid else None
        err = None
        if not name:
            err = "Name is required."
        elif not base_url.startswith(("http://", "https://")):
            err = "Base URL must start with http:// or https:// (for example http://127.0.0.1:8003)."
        elif not raw and any(not f.get(f"path_{op}", "").strip() for op in OPS):
            err = "Fill in every endpoint marked * (menu, seat availability, book, order, feedback)."
        elif (clash := db.scalar(select(RestaurantRow).where(RestaurantRow.name == name))) and (not row or clash.id != row.id):
            err = f'A restaurant named "{name}" already exists.'
        text = raw
        mapping = None
        if not err:
            text = raw or json.dumps(apply_fields(row.api_mapping if row else SKELETON, f), indent=2)
            mapping, err = validate_mapping(text)
        if err:
            return templates.TemplateResponse(request, "admin_form.html", ctx(row, f, raw, err), status_code=422)
        if not row:
            row = RestaurantRow(is_active=True)
            db.add(row)
        row.name, row.cuisine, row.base_url = name, f.get("cuisine", "").strip(), base_url
        row.auth_type = f.get("auth_type", "none")
        row.currency = f.get("currency", "").strip().upper()[:3] or "INR"
        row.api_mapping = mapping
        if f.get("auth_value") or not rid:          # blank on edit = keep the stored secret
            row.auth_value = f.get("auth_value", "")
        db.commit()
    return RedirectResponse("/admin", status_code=303)

@router.post("/new")
async def create(request: Request):
    return save(request, None, dict(await request.form()))

@router.post("/{rid}/edit")
async def update(request: Request, rid: int):
    return save(request, rid, dict(await request.form()))

@router.post("/{rid}/toggle", response_class=HTMLResponse)
def toggle(request: Request, rid: int):
    """HTMX: flips is_active and returns just the updated table row."""
    with SessionLocal() as db:
        r = get_row(db, rid)
        r.is_active = not r.is_active
        db.commit()
    return templates.TemplateResponse(request, "_row.html", {"r": r})

@router.post("/{rid}/test", response_class=HTMLResponse)
def test_connection(rid: int):
    """HTMX: calls the restaurant's MENU endpoint through the adapter and returns a small status snippet."""
    with SessionLocal() as db:
        r = get_row(db, rid)
    res = Adapter(r, timeout=5).test_connection()
    if res["ok"]:
        return HTMLResponse(f'<span class="ok">✔ OK ({res["items"]} menu items)</span>')
    return HTMLResponse(f'<span class="bad">✘ {res["error"]}</span>')
