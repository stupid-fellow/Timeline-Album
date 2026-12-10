from datetime import datetime, timezone
from sqlalchemy import Integer, String, Text, Float, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Moment(Base):
    __tablename__ = "moments"
    __table_args__ = (
        Index("ix_moments_user_happened", "user_id", "happened_at", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    happened_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    location_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    address: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    city: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    province: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    user: Mapped["User"] = relationship("User", back_populates="moments")  # noqa: F821
    photos: Mapped[list["Photo"]] = relationship(  # noqa: F821
        "Photo",
        back_populates="moment",
        order_by="Photo.sort_order, Photo.id",
        cascade="all, delete-orphan",
    )
