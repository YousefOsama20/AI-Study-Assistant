"""Reserve deleted project identifiers against stale requests."""
from alembic import op

revision = "c217de9118ab"
down_revision = "19ba6df01bce"


def upgrade():
    if op.get_context().dialect.name == "sqlite":
        op.execute("""CREATE TABLE equation_corrections (
            asset_id INTEGER REFERENCES assets(asset_id) ON DELETE CASCADE,
            page_number INTEGER, placement_id TEXT, corrected TEXT NOT NULL,
            PRIMARY KEY(asset_id,page_number,placement_id))""")
        op.execute("CREATE TABLE retired_projects (project_id INTEGER PRIMARY KEY)")


def downgrade():
    if op.get_context().dialect.name == "sqlite":
        op.execute("DROP TABLE equation_corrections")
        op.execute("DROP TABLE retired_projects")
