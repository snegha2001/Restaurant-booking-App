"""
MCP SERVER  (Model Context Protocol)

MCP is a standard way to expose "tools" to an LLM app. A server lists tools (name, description,
typed arguments); a client (our LangChain agent) discovers them and calls them.
FastMCP builds that from plain Python functions: the function name becomes the tool name, the
type hints become the argument schema, and the DOCSTRING becomes the description the LLM reads
to decide when/how to call the tool. So write docstrings for the model, not for humans.

This layer is also where restaurant formats get STANDARDISED: every restaurant (REST, RPC, JSON-RPC...)
looks the same to the agent, because the adapter converts to/from the unified schema.

Why GENERIC tools (restaurant_id as an argument) instead of one tool per restaurant?
The tool list never changes when a restaurant is added; the registry row does the work.
Every call goes through registry.get_adapter(), which re-reads the DB, so no restart is needed.

Truthful results: tools that change data return an explicit flag (`booking_confirmed`, `cancelled`).
Only the restaurant's own API can set it to true; failures always carry false plus a readable error.

Transport: stdio by default (the client launches this file as a subprocess and talks over
stdin/stdout, so NEVER print() to stdout here; logs go to stderr).
"""
import functools
import logging
import os
import sys
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field
import registry
from adapter import RestaurantError

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
registry.init_db()

mcp = FastMCP("restaurant-aggregator")


class OrderItem(BaseModel):
    item_id: str = Field(description="Menu item id exactly as returned by get_menu")
    qty: int = Field(ge=1, description="Quantity, 1 or more")


def safe(**on_error):
    """Turn failures into a normal tool RESULT like {"error": {...}, **on_error} instead of raising.
    The LLM can read that and explain it ("that slot is full, try 8pm?") rather than the call crashing.
    `on_error` adds flags to failures, e.g. booking_confirmed=False."""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except RestaurantError as e:
                return {"error": {"code": e.code, "message": e.message}, **on_error}
            except Exception as e:  # never leak a stack trace into the conversation
                logging.exception("tool failed")
                return {"error": {"code": "internal_error", "message": f"Unexpected error ({e.__class__.__name__}). "
                                  "Do not confirm anything to the user; apologise and offer to retry."}, **on_error}
        return wrapper
    return decorator


@mcp.tool()
@safe()
def list_restaurants() -> dict:
    """List all restaurants currently available for ordering and booking.
    Returns id, name and cuisine for each. Call this FIRST whenever the user has not
    already chosen a restaurant; the id it returns is required by every other tool.
    Use it to match a restaurant NAME the user mentions to its id."""
    # Return ONE object (not a bare list): FastMCP would split a list into one content block per element.
    return {"restaurants": [r.model_dump() for r in registry.list_restaurants()]}


@mcp.tool()
@safe()
def get_menu(restaurant_id: int) -> dict:
    """Get the full menu of one restaurant: item id, name, price, currency and veg (true/false/null if unknown).
    Use this to show the menu and to look up valid item ids before order_items.
    Never guess menu items or prices; only report what this tool returns."""
    return {"items": [i.model_dump() for i in registry.get_adapter(restaurant_id).get_menu()]}


@mcp.tool()
@safe()
def check_availability(restaurant_id: int, date: str, time: str, guests: int) -> dict:
    """Check whether a restaurant has enough free seats for a party at a given date and time.
    date must be YYYY-MM-DD, time must be 24-hour HH:MM (restaurants take hourly slots such as 19:00),
    guests is the party size (1-20). Returns {available, seats_left}. Does NOT book anything.
    Use it before booking, and when the user only asks whether there is space."""
    return registry.get_adapter(restaurant_id).check_availability(date, time, guests).model_dump()


@mcp.tool()
@safe(booking_confirmed=False)
def book_table(restaurant_id: int, customer_name: str, phone: str, date: str, time: str, guests: int) -> dict:
    """Book a table. This CHANGES data: only call it after the user has explicitly confirmed
    the restaurant, date, time, party size, name and phone number, and never with guessed values.
    date is YYYY-MM-DD, time is 24-hour HH:MM. The booking exists ONLY if the result has
    booking_confirmed = true; then it includes reservation_id (needed to order food, leave feedback
    or cancel). If the result has an error or booking_confirmed = false, nothing was booked."""
    res = registry.get_adapter(restaurant_id).book_table(customer_name, phone, date, time, guests)
    msg = ("The restaurant confirmed the booking. Give the user the reservation_id."
           if res.confirmed else
           f"The restaurant answered with status '{res.status}', which is NOT a confirmed booking. Do not tell the user it is booked.")
    return {"booking_confirmed": res.confirmed, "reservation_id": res.reservation_id, "status": res.status, "message": msg}


@mcp.tool()
@safe(cancelled=False)
def cancel_booking(restaurant_id: int, reservation_id: str, phone: str) -> dict:
    """Cancel an existing reservation. This CHANGES data: only call it after the user has confirmed
    which reservation to cancel. Needs the restaurant, the reservation_id from the original booking and
    the phone number used for that booking (the restaurant checks it). Never guess these: ask the user.
    The booking is cancelled ONLY if the result has cancelled = true; otherwise it is still active."""
    res = registry.get_adapter(restaurant_id).cancel_booking(reservation_id, phone)
    return {"cancelled": True, "reservation_id": res.reservation_id, "status": res.status,
            "message": "The restaurant confirmed the cancellation."}


@mcp.tool()
@safe()
def order_items(restaurant_id: int, reservation_id: str, items: list[OrderItem]) -> dict:
    """Order food for an existing, active reservation. This CHANGES data: only call it after the user has
    confirmed the exact items and quantities. reservation_id comes from book_table; each item_id
    must be an id returned by get_menu for the SAME restaurant. Returns {order_id, total, status}."""
    return registry.get_adapter(restaurant_id).order_items(
        reservation_id, [i.model_dump() for i in items]).model_dump()


@mcp.tool()
@safe()
def submit_feedback(restaurant_id: int, reservation_id: str, rating: int, comment: str = "") -> dict:
    """Submit feedback for a reservation: rating is an integer 1 (poor) to 5 (excellent), comment is optional text.
    Use it after a booking or order is completed and the user wants to leave a review.
    Returns {id, status}."""
    return registry.get_adapter(restaurant_id).submit_feedback(reservation_id, rating, comment).model_dump()


if __name__ == "__main__":
    mcp.run(transport=os.getenv("MCP_TRANSPORT", "stdio"))
