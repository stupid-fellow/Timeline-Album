"""新增 webdav_configs 表以支持 WebDAV 自动同步与恢复。

Revision ID: 0003_add_webdav_sync
Revises: 0002_add_moments_and_video
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_add_webdav_sync"
down_revision = "0002_add_moments_and_video"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "webdav_configs" not in tables:
        op.create_table(
            "webdav_configs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("server_url", sa.String(500), nullable=False, server_default=""),
            sa.Column("username", sa.String(200), nullable=False, server_default=""),
            sa.Column("password_encrypted", sa.Text(), nullable=False, server_default=""),
            sa.Column("remote_path", sa.String(500), nullable=False, server_default="/时光相册"),
            sa.Column("auto_sync_interval_minutes", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("sync_on_change", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("sync_media", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("sync_delete", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("last_sync_at", sa.DateTime(), nullable=True),
            sa.Column("last_sync_status", sa.String(32), nullable=False, server_default="idle"),
            sa.Column("last_sync_message", sa.Text(), nullable=False, server_default=""),
            sa.Column("last_sync_uploaded_files", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_sync_skipped_files", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("synced_manifest_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_webdav_configs_id", "webdav_configs", ["id"])
        op.create_index("ix_webdav_configs_user_id", "webdav_configs", ["user_id"], unique=True)


def downgrade():
    op.drop_index("ix_webdav_configs_user_id", table_name="webdav_configs")
    op.drop_index("ix_webdav_configs_id", table_name="webdav_configs")
    op.drop_table("webdav_configs")
