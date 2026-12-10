from datetime import datetime, timezone
from sqlalchemy import Integer, String, BigInteger, Float, DateTime, ForeignKey, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.core.database import Base
from app.utils.storage import validate_stored_path


class Photo(Base):
    __tablename__ = "photos"
    __table_args__ = (
        CheckConstraint(
            "(location_id IS NOT NULL) != (moment_id IS NOT NULL)",
            name="ck_photos_owner_xor",
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    location_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("locations.id"), nullable=True, index=True
    )
    moment_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("moments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    original_path: Mapped[str] = mapped_column(String(500), nullable=False)
    thumbnail_path: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", server_default=""
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    media_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="image", server_default="image"
    )
    mime_type: Mapped[str] = mapped_column(
        String(100), nullable=False, default="image/jpeg", server_default="image/jpeg"
    )
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    location: Mapped["Location | None"] = relationship("Location", back_populates="photos")  # noqa: F821
    moment: Mapped["Moment | None"] = relationship("Moment", back_populates="photos")  # noqa: F821

    @validates("original_path")
    def validate_original_path(self, _key: str, value: str) -> str:
        return validate_stored_path(value)

    @validates("thumbnail_path")
    def validate_thumbnail_path(self, _key: str, value: str) -> str:
        if value == "":
            return ""
        return validate_stored_path(value)
