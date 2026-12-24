"""Registry access. The MCP tools call these on EVERY request, so DB changes apply instantly."""
from sqlalchemy import select
from database import Base, engine, SessionLocal
from models import RestaurantRow
from adapter import Adapter, RestaurantError
import unified

def init_db():
    Base.metadata.create_all(engine)

def list_restaurants() -> list[unified.Restaurant]:
    with SessionLocal() as db:
        rows = db.scalars(select(RestaurantRow).where(RestaurantRow.is_active.is_(True)).order_by(RestaurantRow.id)).all()
        return [unified.Restaurant(id=r.id, name=r.name, cuisine=r.cuisine) for r in rows]

def get_adapter(restaurant_id: int) -> Adapter:
    with SessionLocal() as db:
        row = db.get(RestaurantRow, restaurant_id)
    if row is None:
        known = ", ".join(f"{x.id} = {x.name}" for x in list_restaurants()) or "none"
        raise RestaurantError("unknown_restaurant", f"No restaurant with id {restaurant_id}. Available: {known}. "
                              "Match the restaurant the user named to one of these ids, or ask them to choose.")
    if not row.is_active:
        raise RestaurantError("restaurant_disabled", f"{row.name} is currently not accepting requests.")
    return Adapter(row)
