"""Name projects and index desktop pages and image placements for offline reading."""

import sqlalchemy as sa
from alembic import op

revision = "19ba6df01bce"
down_revision = "7d4f92ce160b"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("projects", sa.Column("project_name", sa.String(160)))
    if op.get_context().dialect.name != "sqlite":
        return
    op.execute("""CREATE TABLE pending_deletions (
        project_id INTEGER NOT NULL, file_id TEXT NOT NULL,
        PRIMARY KEY(project_id, file_id))""")
    op.execute("""CREATE TABLE pages (
        page_id INTEGER PRIMARY KEY,
        asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
        page_number INTEGER NOT NULL CHECK(page_number > 0),
        body TEXT NOT NULL, metadata TEXT NOT NULL,
        UNIQUE(asset_id, page_number))""")
    op.execute("""CREATE TABLE images (
        asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
        image_id TEXT NOT NULL, file TEXT NOT NULL, preview TEXT NOT NULL,
        PRIMARY KEY(asset_id, image_id))""")
    op.execute("""CREATE TABLE placements (
        asset_id INTEGER NOT NULL, page_number INTEGER NOT NULL,
        placement_id TEXT NOT NULL, image_id TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(asset_id, page_number, placement_id),
        FOREIGN KEY(asset_id, page_number) REFERENCES pages(asset_id, page_number) ON DELETE CASCADE,
        FOREIGN KEY(asset_id, image_id) REFERENCES images(asset_id, image_id) ON DELETE CASCADE)""")
    op.execute("""CREATE VIRTUAL TABLE page_search USING fts5(
        body, content='pages', content_rowid='page_id', tokenize='unicode61 remove_diacritics 2')""")
    op.execute("""CREATE TRIGGER pages_insert AFTER INSERT ON pages BEGIN
        INSERT INTO page_search(rowid, body) VALUES (new.page_id, new.body);
    END""")
    op.execute("""CREATE TRIGGER pages_delete AFTER DELETE ON pages BEGIN
        INSERT INTO page_search(page_search, rowid, body) VALUES ('delete', old.page_id, old.body);
    END""")
    op.execute("""CREATE TRIGGER pages_update AFTER UPDATE OF body ON pages BEGIN
        INSERT INTO page_search(page_search, rowid, body) VALUES ('delete', old.page_id, old.body);
        INSERT INTO page_search(rowid, body) VALUES (new.page_id, new.body);
    END""")


def downgrade():
    if op.get_context().dialect.name == "sqlite":
        for table in ("placements", "images", "pages", "page_search", "pending_deletions"):
            op.drop_table(table)
    op.drop_column("projects", "project_name")
