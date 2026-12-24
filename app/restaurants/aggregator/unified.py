"""The UNIFIED schema: the only shapes the agent / MCP tools ever see."""
from pydantic import BaseModel

class Restaurant(BaseModel):
    id: int
    name: str
    cuisine: str

class MenuItem(BaseModel):
    id: str                 # always a string, even if the restaurant uses ints
    name: str
    price: float            # always major units (e.g. rupees), never paise
    currency: str
    veg: bool | None = None # None = restaurant doesn't say

class Availability(BaseModel):
    available: bool
    seats_left: int

class Reservation(BaseModel):
    reservation_id: str
    status: str
    confirmed: bool = True    # False if the restaurant answered but did not confirm (e.g. status 'pending')

class Order(BaseModel):
    order_id: str
    total: float
    status: str

class Feedback(BaseModel):
    id: str
    status: str

class Cancellation(BaseModel):
    reservation_id: str
    status: str
