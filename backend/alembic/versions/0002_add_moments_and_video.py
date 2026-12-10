"""新增时光节点 moments 表，并向后兼容扩展 photos 表支持 moment_id、视频与 EXIF 字段。

Revision ID: 0002_add_moments_and_video
Revises: 0001_baseline
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_add_moments_and_video"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "moments" not in tables:
        op.create_table(
            "moments",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("happened_at", sa.DateTime(), nullable=False),
            sa.Column("location_name", sa.String(200), nullable=False, server_default=""),
            sa.Column("address", sa.String(500), nullable=False, server_default=""),
            sa.Column("city", sa.String(50), nullable=False, server_default=""),
            sa.Column("province", sa.String(50), nullable=False, server_default=""),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_moments_user_id", "moments", ["user_id"])
        op.create_index("ix_moments_happened_at", "moments", ["happened_at"])
        op.create_index("ix_moments_user_happened", "moments", ["user_id", "happened_at", "id"])

    photo_cols = {c["name"]: c for c in inspector.get_columns("photos")}
    needs_photo_alter = (
        "moment_id" not in photo_cols
        or not photo_cols["location_id"].get("nullable", True)
    )
    if needs_photo_alter:
        with op.batch_alter_table("photos", recreate="always") as batch_op:
            batch_op.alter_column("location_id", existing_type=sa.Integer(), nullable=True)
            batch_op.alter_column(
                "thumbnail_path",
                existing_type=sa.String(500),
                nullable=False,
                server_default="",
            )
            if "moment_id" not in photo_cols:
                batch_op.add_column(sa.Column("moment_id", sa.Integer(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_photos_moment_id",
                    "moments",
                    ["moment_id"],
                    ["id"],
                    ondelete="CASCADE",
                )
                batch_op.create_index("ix_photos_moment_id", ["moment_id"])
            if "media_type" not in photo_cols:
                batch_op.add_column(
                    sa.Column("media_type", sa.String(16), nullable=False, server_default="image")
                )
            if "mime_type" not in photo_cols:
                batch_op.add_column(
                    sa.Column(
                        "mime_type", sa.String(100), nullable=False, server_default="image/jpeg"
                    )
                )
            if "duration" not in photo_cols:
                batch_op.add_column(sa.Column("duration", sa.Float(), nullable=True))
            if "taken_at" not in photo_cols:
                batch_op.add_column(sa.Column("taken_at", sa.DateTime(), nullable=True))
            if "latitude" not in photo_cols:
                batch_op.add_column(sa.Column("latitude", sa.Float(), nullable=True))
            if "longitude" not in photo_cols:
                batch_op.add_column(sa.Column("longitude", sa.Float(), nullable=True))
            if "sort_order" not in photo_cols:
                batch_op.add_column(
                    sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0")
                )
            batch_op.create_check_constraint(
                "ck_photos_owner_xor",
                "(location_id IS NOT NULL) != (moment_id IS NOT NULL)",
            )


def downgrade():
    with op.batch_alter_table("photos", recreate="always") as batch_op:
        batch_op.drop_constraint("ck_photos_owner_xor", type_="check")
        batch_op.drop_index("ix_photos_moment_id")
        batch_op.drop_constraint("fk_photos_moment_id", type_="foreignkey")
        for col in (
            "sort_order",
            "longitude",
            "latitude",
            "taken_at",
            "duration",
            "mime_type",
            "media_type",
            "moment_id",
        ):
            batch_op.drop_column(col)
        batch_op.alter_column("location_id", existing_type=sa.Integer(), nullable=False)
    op.drop_index("ix_moments_user_happened", table_name="moments")
    op.drop_index("ix_moments_happened_at", table_name="moments")
    op.drop_index("ix_moments_user_id", table_name="moments")
    op.drop_table("moments")
