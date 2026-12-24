"""
GENERIC ADAPTER ENGINE.
It knows nothing about any specific restaurant. For each operation it reads the
restaurant's `api_mapping` and does:
    unified inputs --(Jinja2 templates)--> that restaurant's HTTP request
    that restaurant's JSON response --(JSONPath)--> unified output

Safety rules built in here (so every caller, MCP tools and web pages alike, gets them):
- inputs are validated BEFORE calling the restaurant (past dates, silly party sizes, placeholder names/phones),
  with messages that tell the LLM to ask the user instead of guessing;
- read-only calls (menu, availability) are retried once; calls that CHANGE data (book, order, cancel, feedback)
  are never retried, because a retry could double-book;
- if a changing call times out we cannot know whether it happened: that is reported as `outcome_unknown`;
- a booking only counts as confirmed if the restaurant returned a reservation id and a non-pending status.
"""
import re
import time
from datetime import datetime
import httpx
from jinja2 import Environment, StrictUndefined
from jsonpath_ng.ext import parse as jp_parse
import unified
from models import RestaurantRow

MAX_GUESTS = 20
SAFE_OPS = {"menu", "availability"}                       # read-only: safe to retry
LABELS = {"book": "booking", "order": "order", "cancel": "cancellation", "feedback": "feedback"}
NOT_CONFIRMED = {"pending", "failed", "rejected", "declined", "cancelled", "waitlisted", "error"}
PLACEHOLDER_NAMES = {"", "name", "your name", "user", "customer", "guest", "unknown", "n/a", "na", "none",
                     "test", "anonymous", "john doe", "jane doe", "john smith", "abc"}


class RestaurantError(Exception):
    """The restaurant answered with an error (slot full, bad item...) or we could not complete the call.
    The message is written to be read by the LLM, so it says what to do next."""
    def __init__(self, code: str, message: str, http_status: int | None = None):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.http_status = code, message, http_status


class RestaurantUnavailable(RestaurantError):
    """Could not reach the restaurant (nothing was sent / processed)."""


_env = Environment(undefined=StrictUndefined)
_EXACT = re.compile(r"^\s*\{\{(.+?)\}\}\s*$")


def render(node, ctx):
    """Fill {{placeholders}} anywhere inside a JSON-like template.
    - "{{guests}}" alone keeps its TYPE (int stays int); mixed text becomes a string.
    - {"$for": "items", "as": "item", "template": {...}} repeats the template per list element."""
    if isinstance(node, dict):
        if "$for" in node:
            return [render(node["template"], {**ctx, node.get("as", "item"): x}) for x in ctx[node["$for"]]]
        return {k: render(v, ctx) for k, v in node.items()}
    if isinstance(node, list):
        return [render(v, ctx) for v in node]
    if isinstance(node, str):
        m = _EXACT.match(node)
        if m and "{{" not in m.group(1):
            return _env.compile_expression(m.group(1))(**ctx)
        return _env.from_string(node).render(**ctx)
    return node


def jp_first(path, data, default=None):
    found = jp_parse(path).find(data)
    return found[0].value if found else default


def pick_fields(obj, fields: dict) -> dict:
    """fields = {"price": "$.price_minor", "veg": null}.  Strings starting with $ are JSONPaths; else literals."""
    out = {}
    for key, spec in fields.items():
        out[key] = jp_first(spec, obj) if isinstance(spec, str) and spec.startswith("$") else spec
    return out


class Adapter:
    def __init__(self, row: RestaurantRow, timeout: float = 10.0):
        self.row, self.timeout = row, timeout
        self.map = row.api_mapping
        self.opts = self.map.get("options", {})

    # ---------- input validation (runs BEFORE any request is sent) ----------
    def _headers(self):
        t, v = self.row.auth_type, self.row.auth_value
        if t == "api_key":
            return {self.opts.get("auth_header", "X-API-Key"): v}
        if t == "bearer":
            return {"Authorization": f"Bearer {v}"}
        return {}

    def _money(self, value) -> float:
        if value is None:
            return 0.0
        return round(float(value) / (100 if self.opts.get("price_unit") == "minor" else 1), 2)

    def _fmt_date(self, d: str) -> str:
        try:
            return datetime.strptime(d, "%Y-%m-%d").strftime(self.opts.get("date_format", "%Y-%m-%d"))
        except (ValueError, TypeError):
            raise RestaurantError("invalid_input", f"date must be YYYY-MM-DD, got '{d}'. Work it out from today's date or ask the user.")

    def _fmt_time(self, t: str) -> str:
        try:
            return datetime.strptime(t, "%H:%M").strftime(self.opts.get("time_format", "%H:%M"))
        except (ValueError, TypeError):
            raise RestaurantError("invalid_input", f"time must be 24-hour HH:MM (e.g. 19:00), got '{t}'.")

    def _validate_slot(self, date: str, time_: str, guests: int) -> tuple[str, str]:
        d, t = self._fmt_date(date), self._fmt_time(time_)
        if datetime.strptime(f"{date} {time_}", "%Y-%m-%d %H:%M") < datetime.now():
            raise RestaurantError("invalid_input", f"{date} {time_} is in the past. Ask the user for a future date and time.")
        if not isinstance(guests, int) or not 1 <= guests <= MAX_GUESTS:
            raise RestaurantError("invalid_input", f"guests must be a number from 1 to {MAX_GUESTS}. "
                                  "For bigger groups the user should call the restaurant.")
        return d, t

    @staticmethod
    def _check_name(name: str):
        if len((name or "").strip()) < 2 or name.strip().lower() in PLACEHOLDER_NAMES:
            raise RestaurantError("missing_information", "A real customer name is required. Do NOT guess one: ask the user for their name.")

    @staticmethod
    def _check_phone(phone: str):
        digits = "".join(c for c in (phone or "") if c.isdigit())
        if not 7 <= len(digits) <= 15 or len(set(digits)) == 1 or digits in {"1234567890", "0123456789", "9876543210", "123456789"}:
            raise RestaurantError("missing_information", "A real phone number is required. Do NOT guess one: ask the user for their phone number.")

    def _require(self, fields: dict, *keys, what: str):
        """The restaurant answered, but not with what we need: never treat that as success."""
        if any(fields.get(k) in (None, "") for k in keys):
            raise RestaurantError("bad_response", f"{self.row.name} sent an unexpected reply to the {what}, so it cannot be "
                                  "treated as done. Tell the user you could not confirm it and suggest checking with the restaurant.")

    # ---------- HTTP plumbing ----------
    def _call(self, op: str, ctx: dict) -> dict:
        spec = self.map["operations"].get(op)
        if not spec:
            raise RestaurantError("unsupported", f"{self.row.name} does not support '{op}' through this system. "
                                  "Suggest the user contacts the restaurant directly.")
        url = self.row.base_url.rstrip("/") + render(spec["path"], ctx)
        name, label = self.row.name, LABELS.get(op, op)
        attempts = 2 if op in SAFE_OPS else 1           # NEVER retry calls that change data
        resp = None
        for attempt in range(attempts):
            last = attempt == attempts - 1
            try:
                resp = httpx.request(spec["method"], url, headers=self._headers(), timeout=self.timeout,
                                     params=render(spec.get("query"), ctx) if spec.get("query") else None,
                                     json=render(spec.get("body"), ctx) if spec.get("body") is not None else None)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                # The request never reached the restaurant, so nothing happened there.
                if not last:
                    time.sleep(0.3); continue
                raise RestaurantUnavailable("restaurant_unavailable", f"{name} cannot be reached right now. Nothing was changed. "
                                            "Offer to try again in a moment or use another restaurant.")
            except httpx.HTTPError:
                # Timeout / dropped connection AFTER sending: we cannot know if it was processed.
                if op in SAFE_OPS:
                    if not last:
                        time.sleep(0.3); continue
                    raise RestaurantUnavailable("restaurant_timeout", f"{name} took too long to answer. Offer to try again.")
                raise RestaurantError("outcome_unknown", f"{name} did not answer in time, so the {label} may or may not have gone "
                                      "through. Do NOT tell the user it succeeded. Ask them to check with the restaurant before trying again.")
            if resp.status_code >= 500 and not last:
                time.sleep(0.3); continue
            break
        if resp.status_code >= 500:
            hint = "Offer to try again." if op in SAFE_OPS else f"The {label} may not have been processed: do NOT tell the user it succeeded."
            raise RestaurantError("restaurant_error", f"{name} had an internal problem (HTTP {resp.status_code}). {hint}", resp.status_code)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        ep = self.map.get("errors", {})
        if resp.status_code >= 400:
            raise RestaurantError(str(jp_first(ep.get("code", "$.none"), data, f"http_{resp.status_code}")),
                                  str(jp_first(ep.get("message", "$.none"), data, "Request failed")), resp.status_code)
        # Some APIs (JSON-RPC) report errors inside a normal HTTP 200. `errors.detect` is a JSONPath that
        # is present only on failure.
        if ep.get("detect") and jp_first(ep["detect"], data) is not None:
            raise RestaurantError(str(jp_first(ep.get("code", "$.none"), data, "error")),
                                  str(jp_first(ep.get("message", "$.none"), data, "Request failed")), resp.status_code)
        return data

    # ---------- the unified operations ----------
    def get_menu(self) -> list[unified.MenuItem]:
        r = self.map["operations"]["menu"]["response"]
        data = self._call("menu", {})
        items = []
        for m in jp_parse(r["items_path"]).find(data):
            f = pick_fields(m.value, r["fields"])
            if f.get("id") in (None, "") or not f.get("name"):
                continue                                  # skip malformed entries rather than show junk
            items.append(unified.MenuItem(id=str(f["id"]), name=f["name"], price=self._money(f["price"]),
                                          currency=self.row.currency, veg=f.get("veg")))
        return items

    def check_availability(self, date: str, time: str, guests: int) -> unified.Availability:
        d, t = self._validate_slot(date, time, guests)
        data = self._call("availability", {"date": d, "time": t, "guests": guests})
        f = pick_fields(data, self.map["operations"]["availability"]["response"]["fields"])
        self._require(f, "seats_left", what="seat check")
        seats = int(f["seats_left"])
        # Some restaurants return no "available" flag; derive it from seats.
        available = bool(f["available"]) if f.get("available") is not None else seats >= guests
        return unified.Availability(available=available, seats_left=seats)

    def book_table(self, customer_name: str, phone: str, date: str, time: str, guests: int) -> unified.Reservation:
        self._check_name(customer_name); self._check_phone(phone)
        d, t = self._validate_slot(date, time, guests)
        data = self._call("book", {"customer_name": customer_name.strip(), "phone": phone.strip(),
                                   "guests": guests, "date": d, "time": t})
        f = pick_fields(data, self.map["operations"]["book"]["response"]["fields"])
        self._require(f, "reservation_id", what="booking request")       # no id from the restaurant = no booking
        status = str(f.get("status") or "confirmed").lower()
        return unified.Reservation(reservation_id=str(f["reservation_id"]), status=status, confirmed=status not in NOT_CONFIRMED)

    def cancel_booking(self, reservation_id: str, phone: str) -> unified.Cancellation:
        self._check_phone(phone)
        if not str(reservation_id or "").strip():
            raise RestaurantError("missing_information", "The reservation id is required. Do NOT guess: ask the user for it.")
        data = self._call("cancel", {"reservation_id": str(reservation_id).strip(), "phone": phone.strip()})
        f = pick_fields(data, self.map["operations"]["cancel"]["response"]["fields"])
        self._require(f, "reservation_id", "status", what="cancellation")
        return unified.Cancellation(reservation_id=str(f["reservation_id"]), status=str(f["status"]).lower())

    def order_items(self, reservation_id: str, items: list[dict]) -> unified.Order:
        if not items or any(int(i.get("qty", 0)) < 1 for i in items):
            raise RestaurantError("missing_information", "At least one item with a quantity of 1 or more is required. Ask the user what they want.")
        data = self._call("order", {"reservation_id": reservation_id, "items": items})
        f = pick_fields(data, self.map["operations"]["order"]["response"]["fields"])
        self._require(f, "order_id", what="order")
        return unified.Order(order_id=str(f["order_id"]), total=self._money(f["total"]), status=str(f["status"]).lower())

    def submit_feedback(self, reservation_id: str, rating: int, comment: str) -> unified.Feedback:
        if not isinstance(rating, int) or not 1 <= rating <= 5:
            raise RestaurantError("invalid_input", "rating must be a whole number from 1 to 5")
        data = self._call("feedback", {"reservation_id": reservation_id, "rating": rating, "comment": comment})
        f = pick_fields(data, self.map["operations"]["feedback"]["response"]["fields"])
        self._require(f, "id", what="feedback")
        return unified.Feedback(id=str(f["id"]), status=str(f["status"]).lower())

    def test_connection(self) -> dict:
        """Used by the admin UI's 'Test connection' button: just fetch the menu."""
        try:
            return {"ok": True, "items": len(self.get_menu())}
        except RestaurantError as e:
            return {"ok": False, "error": e.message}
