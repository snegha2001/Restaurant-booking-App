from sqlalchemy import String, Boolean, JSON
from sqlalchemy.orm import Mapped, mapped_column
from database import Base

class RestaurantRow(Base):
    """The REGISTRY. One row = one restaurant the agent can talk to.
    Adding a restaurant means inserting a row; no code change, no restart."""
    __tablename__ = "restaurants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    cuisine: Mapped[str] = mapped_column(String(100), default="")
    base_url: Mapped[str] = mapped_column(String(300))
    auth_type: Mapped[str] = mapped_column(String(20), default="none")     # api_key | bearer | none
    auth_value: Mapped[str] = mapped_column(String(300), default="")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    api_mapping: Mapped[dict] = mapped_column(JSON)                          # see mappings.py for the shape
