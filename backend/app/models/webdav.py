from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.core.database import Base


class WebDavConfig(Base):
    __tablename__ = "webdav_configs"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    enabled = Column(Boolean, nullable=False, default=False)
    server_url = Column(String(500), nullable=False, default="")
    username = Column(String(200), nullable=False, default="")
    password_encrypted = Column(Text, nullable=False, default="")
    remote_path = Column(String(500), nullable=False, default="/时光相册")
    auto_sync_interval_minutes = Column(Integer, nullable=False, default=60)
    sync_on_change = Column(Boolean, nullable=False, default=True)
    sync_media = Column(Boolean, nullable=False, default=True)
    sync_delete = Column(Boolean, nullable=False, default=False)
    last_sync_at = Column(DateTime, nullable=True)
    last_sync_status = Column(String(32), nullable=False, default="idle")
    last_sync_message = Column(Text, nullable=False, default="")
    last_sync_uploaded_files = Column(Integer, nullable=False, default=0)
    last_sync_skipped_files = Column(Integer, nullable=False, default=0)
    synced_manifest_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
