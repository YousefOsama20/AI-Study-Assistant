"""Create the original project tables or adopt an existing matching schema."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "7d4f92ce160b"
down_revision = "a599361d0859"
branch_labels = None
depends_on = None


def _timestamps():
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )


def upgrade():
    # Older installations created these tables directly before the empty first revision.
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        required = {
            "projects": {"project_id", "project_uuid"},
            "assets": {"asset_id", "asset_uuid", "asset_type", "asset_name", "asset_size",
                       "asset_config", "asset_project_id"},
            "chunks": {"chunk_id", "chunk_uuid", "chunk_text", "chunk_metadata", "chunk_order",
                       "chunk_project_id", "chunk_asset_id"},
        }
        for table, columns in required.items():
            if inspector.has_table(table):
                present = {col["name"] for col in inspector.get_columns(table)}
                missing = (columns | {"created_at", "updated_at"}) - present
                if missing:
                    raise RuntimeError(f"Existing {table} is missing columns {sorted(missing)}")

    op.create_table(
        "projects",
        sa.Column("project_id", sa.Integer(), primary_key=True),
        sa.Column("project_uuid", sa.Uuid(), unique=True, nullable=False),
        *_timestamps(),
        if_not_exists=True,
    )
    op.create_table(
        "assets",
        sa.Column("asset_id", sa.Integer(), primary_key=True),
        sa.Column("asset_uuid", sa.Uuid(), unique=True, nullable=False),
        sa.Column("asset_type", sa.String(), nullable=False),
        sa.Column("asset_name", sa.String(), nullable=False),
        sa.Column("asset_size", sa.Integer(), nullable=False),
        sa.Column("asset_config", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("asset_project_id", sa.Integer(), sa.ForeignKey("projects.project_id"), nullable=False),
        *_timestamps(),
        sqlite_autoincrement=True,
        if_not_exists=True,
    )
    op.create_table(
        "chunks",
        sa.Column("chunk_id", sa.Integer(), primary_key=True),
        sa.Column("chunk_uuid", sa.Uuid(), unique=True, nullable=False),
        sa.Column("chunk_text", sa.String(), nullable=False),
        sa.Column("chunk_metadata", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("chunk_order", sa.Integer(), nullable=False),
        sa.Column("chunk_project_id", sa.Integer(), sa.ForeignKey("projects.project_id"), nullable=False),
        sa.Column("chunk_asset_id", sa.Integer(), sa.ForeignKey("assets.asset_id"), nullable=False),
        *_timestamps(),
        if_not_exists=True,
    )
    for table, column, name in (
        ("assets", "asset_project_id", "ix_asset_project_id"),
        ("assets", "asset_type", "ix_asset_type"),
        ("chunks", "chunk_project_id", "ix_chunk_project_id"),
        ("chunks", "chunk_asset_id", "ix_chunk_asset_id"),
    ):
        op.create_index(name, table, [column], if_not_exists=True)


def downgrade():
    # These tables may predate Alembic. A rollback only releases the version stamp.
    pass
