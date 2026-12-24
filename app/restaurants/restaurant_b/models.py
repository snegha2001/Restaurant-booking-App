from sqlalchemy import String, Integer, Boolean, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from database import Base

class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))

class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)   # e.g. "D101"
    title: Mapped[str] = mapped_column(String(100))
    price_minor: Mapped[int] = mapped_column(Integer)            # paise
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))

class SeatSlot(Base):
    __tablename__ = "seat_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[str] = mapped_column(String(10), index=True)     # stored as YYYY-MM-DD internally
    hour: Mapped[str] = mapped_column(String(5))
    seats_left: Mapped[int] = mapped_column(Integer)

class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(20), unique=True)    # e.g. "BK-0001"
    guest_name: Mapped[str] = mapped_column(String(100))
    mobile: Mapped[str] = mapped_column(String(20))
    party_size: Mapped[int] = mapped_column(Integer)
    slot_id: Mapped[int] = mapped_column(ForeignKey("seat_slots.id"))
    state: Mapped[str] = mapped_column(String(20), default="CONFIRMED")

class FoodOrder(Base):
    __tablename__ = "food_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(20), unique=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"))
    grand_total_minor: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(20), default="ACCEPTED")

class FoodOrderLine(Base):
    __tablename__ = "food_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("food_orders.id"))
    dish_id: Mapped[int] = mapped_column(ForeignKey("dishes.id"))
    quantity: Mapped[int] = mapped_column(Integer)

class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"))
    stars: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(500), default="")
