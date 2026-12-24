"""Create tables and seed data. Safe to run repeatedly:  python seed.py"""
from datetime import date, timedelta
from sqlalchemy import select, func
from database import Base, engine, SessionLocal
import models

MENU = [
    ("Paneer Tikka", 220, True), ("Veg Spring Rolls", 160, True), ("Dal Makhani", 240, True),
    ("Palak Paneer", 250, True), ("Butter Naan", 45, True), ("Jeera Rice", 120, True),
    ("Veg Biryani", 230, True), ("Chicken Tikka", 280, False), ("Butter Chicken", 320, False),
    ("Mutton Rogan Josh", 420, False), ("Chicken Biryani", 300, False), ("Gulab Jamun", 90, True),
    ("Masala Chai", 40, True),
]
TABLES = [("T1", 2), ("T2", 2), ("T3", 4), ("T4", 4), ("T5", 8)]   # 20 seats total
TIMES = [f"{h:02d}:00" for h in range(12, 22)]                      # 12:00 .. 21:00

def seed():
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(models.MenuItem)) == 0:
            db.add_all(models.MenuItem(name=n, price=p, veg=v) for n, p, v in MENU)
            db.add_all(models.DiningTable(name=n, capacity=c) for n, c in TABLES)
        capacity = sum(c for _, c in TABLES)
        # top up slots for the next 14 days (idempotent)
        for d in range(14):
            day = (date.today() + timedelta(days=d)).isoformat()
            for t in TIMES:
                exists = db.scalar(select(models.Slot.id).where(models.Slot.date == day, models.Slot.time == t))
                if not exists:
                    db.add(models.Slot(date=day, time=t, free_seats=capacity))
        db.commit()

if __name__ == "__main__":
    seed()
    print("Restaurant A seeded.")
