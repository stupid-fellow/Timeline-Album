"""新增 photos.content_hash 字段与索引以支持 SHA-256 上传去重。

Revision ID: 0004_add_photo_content_hash
Revises: 0003_add_webdav_sync
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_add_photo_content_hash"
down_revision = "0003_add_webdav_sync"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("photos")}
    if "content_hash" not in cols:
        op.add_column("photos", sa.Column("content_hash", sa.String(64), nullable=True))
    idxs = {i["name"] for i in inspector.get_indexes("photos")}
    if "ix_photos_content_hash" not in idxs:
        op.create_index("ix_photos_content_hash", "photos", ["content_hash"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    idxs = {i["name"] for i in inspector.get_indexes("photos")}
    if "ix_photos_content_hash" in idxs:
        op.drop_index("ix_photos_content_hash", table_name="photos")
    cols = {c["name"] for c in inspector.get_columns("photos")}
    if "content_hash" in cols:
        op.drop_column("photos", "content_hash")
