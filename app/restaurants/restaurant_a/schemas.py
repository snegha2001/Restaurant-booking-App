from pydantic import BaseModel, Field

HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
YMD = r"^\d{4}-\d{2}-\d{2}$"

class ReservationIn(BaseModel):
    customer_name: str = Field(min_length=1, max_length=100)
    phone: str = Field(min_length=5, max_length=20)
    date: str = Field(pattern=YMD)
    time: str = Field(pattern=HHMM)
    guests: int = Field(ge=1, le=20)

class OrderItemIn(BaseModel):
    item_id: int
    qty: int = Field(ge=1, le=50)

class OrderIn(BaseModel):
    reservation_id: int
    items: list[OrderItemIn] = Field(min_length=1)

class CancelIn(BaseModel):
    phone: str = Field(min_length=5, max_length=20)   # must match the phone used to book

class FeedbackIn(BaseModel):
    reservation_id: int
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=500)
