"""Create tables and seed data. Safe to run repeatedly:  python seed.py"""
from datetime import date, timedelta
from sqlalchemy import select, func
from database import Base, engine, SessionLocal
import models

CATEGORIES = {
    "Starters":  [("D101", "Hummus Platter", 18000), ("D102", "Crispy Calamari", 29000), ("D103", "Stuffed Mushrooms", 22000)],
    "Mains":     [("D201", "Margherita Pizza", 35000), ("D202", "Pasta Alfredo", 32000), ("D203", "Grilled Salmon", 55000),
                  ("D204", "Lamb Chops", 62000), ("D205", "Veg Lasagna", 38000)],
    "Desserts":  [("D301", "Tiramisu", 24000), ("D302", "Chocolate Lava Cake", 26000), ("D303", "Panna Cotta", 22000)],
    "Beverages": [("D401", "Fresh Lime Soda", 9000), ("D402", "Cold Coffee", 14000)],
}
TIMES = [f"{h:02d}:00" for h in range(12, 22)]
TOTAL_SEATS = 30

def seed():
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(models.Dish)) == 0:
            for cat, dishes in CATEGORIES.items():
                c = models.Category(name=cat); db.add(c); db.flush()
                db.add_all(models.Dish(code=k, title=t, price_minor=p, category_id=c.id) for k, t, p in dishes)
        for d in range(14):
            day = (date.today() + timedelta(days=d)).isoformat()
            for t in TIMES:
                if not db.scalar(select(models.SeatSlot.id).where(models.SeatSlot.day == day, models.SeatSlot.hour == t)):
                    db.add(models.SeatSlot(day=day, hour=t, seats_left=TOTAL_SEATS))
        db.commit()

if __name__ == "__main__":
    seed()
    print("Restaurant B seeded.")
