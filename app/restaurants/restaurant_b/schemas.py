from pydantic import BaseModel, Field

HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
DMY = r"^\d{2}-\d{2}-\d{4}$"      # Restaurant B uses DD-MM-YYYY

class Slot(BaseModel):
    day: str = Field(pattern=DMY)
    hour: str = Field(pattern=HHMM)

class Guest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    mobile: str = Field(min_length=5, max_length=20)

class CheckSeatsIn(BaseModel):
    slot: Slot
    party_size: int = Field(ge=1)

class ReserveIn(BaseModel):
    guest: Guest
    slot: Slot
    party_size: int = Field(ge=1, le=20)

class Line(BaseModel):
    code: str
    quantity: int = Field(ge=1, le=50)

class PlaceOrderIn(BaseModel):
    booking_ref: str
    lines: list[Line] = Field(min_length=1)

class CancelIn(BaseModel):
    booking_ref: str
    mobile: str = Field(min_length=5, max_length=20)

class ReviewIn(BaseModel):
    booking_ref: str
    stars: int = Field(ge=1, le=5)
    text: str = Field(default="", max_length=500)

class ListBookingsIn(BaseModel):
    day: str = Field(pattern=DMY)
