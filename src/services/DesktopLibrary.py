"""SQLite library lifecycle and transactional page indexing."""

import asyncio
import json
import logging
import re
import sqlite3
from contextlib import closing, contextmanager

import portalocker
from alembic import command
from alembic.config import Config
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from helpers.config import SRC_ROOT
from services.document_processing.PDFImages import image_directory


@contextmanager
def own_library(settings):
    if not settings.desktop:
        yield
        return
    root = settings.data_root
    root.mkdir(exist_ok=True, parents=True)
    with portalocker.Lock(root / ".library.lock", timeout=0, fail_when_locked=True):
        for folder in ("documents", "indexes", "settings", "logs"):
            (root / folder).mkdir(exist_ok=True)
        config = Config()
        config.set_main_option("script_location", str(SRC_ROOT / "models/db_schemes/minirag/alembic").replace("%", "%%"))
        config.set_main_option("sqlalchemy.url", settings.library_url().render_as_string().replace("%", "%%"))
        command.upgrade(config, "head")
        yield


def library_engine(settings):
    url = settings.library_url(asynchronous=True)
    if not settings.desktop:
        return create_async_engine(url)
    # SQLite ignores FOR UPDATE. Serialize transactions for the single local
    # process so job cancellation and publication cannot race on an asset row.
    engine = create_async_engine(url, pool_size=1, max_overflow=0)

    @event.listens_for(engine.sync_engine, "connect")
    def configure(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    return engine


def original_path(settings, project_id, file_id):
    directory = settings.documents / str(int(project_id))
    path = directory / file_id
    if (not file_id or path.name != file_id or file_id in {".", ".."} or ":" in file_id
            or path.resolve() != path or not path.is_relative_to(settings.documents)):
        raise ValueError("Invalid library path")
    return path


def read_manifest(original, manifest):
    if not re.fullmatch(r"[a-f0-9]{64}\.json", manifest):
        raise ValueError("Invalid manifest")
    directory = image_directory(original)
    path = directory / manifest
    if path.resolve() != path:
        raise ValueError("Invalid manifest path")
    return json.loads(path.read_text(encoding="utf-8"))["pages"]


def replace_pages(connection, asset_id, pages):
    """Called inside the same SQL transaction that publishes the chunks."""
    params = {"asset": asset_id}
    connection.execute(text("DELETE FROM pages WHERE asset_id=:asset"), params)
    connection.execute(text("DELETE FROM images WHERE asset_id=:asset"), params)
    page_rows, images, placements = [], {}, []
    corrections = {(r.page_number, r.placement_id): r.corrected for r in connection.execute(
        text("SELECT * FROM equation_corrections WHERE asset_id=:asset"), params)}
    for page in pages:
        number = page["page_number"]
        metadata = {k: v for k, v in page.items() if k not in {"text", "images"}}
        metadata["raw_page_text"] = page["text"]
        identifiers = [""] + [item["placement_id"] for item in page.get("images", [])]
        edits = [corrections[number, key] for key in identifiers if (number, key) in corrections]
        body = "\n".join([page["text"], *edits])
        page_rows.append(dict(asset=asset_id, number=number, body=body,
                              metadata=json.dumps(metadata, ensure_ascii=False)))
        for item in page.get("images", []):
            key = item["image_id"]
            images[key] = dict(asset=asset_id, key=key, file=item["file"], preview=item["preview"])
            evidence = {k: v for k, v in item.items() if k not in {"file", "preview"}}
            placements.append(dict(asset=asset_id, number=number, placement=item["placement_id"],
                                   key=key, evidence=json.dumps(evidence, ensure_ascii=False)))
    if page_rows:
        connection.execute(text("""INSERT INTO pages(asset_id,page_number,body,metadata)
                                VALUES (:asset,:number,:body,:metadata)"""), page_rows)
    if images:
        connection.execute(text("""INSERT INTO images(asset_id,image_id,file,preview)
                                VALUES (:asset,:key,:file,:preview)"""), list(images.values()))
        connection.execute(text("""INSERT INTO placements(asset_id,page_number,placement_id,image_id,evidence)
                                VALUES (:asset,:number,:placement,:key,:evidence)"""), placements)


def _remove_files(settings, project_id, file_id):
    original = original_path(settings, project_id, file_id)
    directory = image_directory(original)
    if directory.resolve() != directory:
        raise ValueError("Invalid image folder")
    checkpoint = original.parent / ".jobs.sqlite3"
    if checkpoint.is_file() and checkpoint.resolve() == checkpoint:
        with closing(sqlite3.connect(checkpoint)) as db, db:
            db.execute("DELETE FROM pages WHERE job_id IN (SELECT job_id FROM owners WHERE file_id=?)",
                       (file_id,))
            db.execute("DELETE FROM owners WHERE file_id=?", (file_id,))
    original.unlink(missing_ok=True)
    if directory.is_dir():
        for file in directory.iterdir():
            if re.fullmatch(r"[a-f0-9]{64}\.[a-z0-9]+", file.name) and file.is_file():
                file.unlink()
        directory.rmdir()


async def finish_deletions(app):
    """Retry deferred Windows file cleanup after a viewer releases its file handle."""
    async with app.db_client() as session:
        pending = (await session.execute(text("SELECT project_id, file_id FROM pending_deletions"))).all()
    complete = True
    for project_id, file_id in pending:
        try:
            if file_id:
                await app.index.reconcile(project_id)
            else:
                collection = f"collection_{project_id}"
                store = app.vectordb_client
                if store.is_collection_exists(collection):
                    await asyncio.to_thread(store.delete_collection, collection)
                if store.is_collection_exists(collection):
                    raise RuntimeError("Collection still present")
        except Exception:
            complete = False
            logging.getLogger("uvicorn.error").warning("Index cleanup pending for project %s", project_id)
            continue
        try:
            if file_id:
                await asyncio.to_thread(_remove_files, app.settings, project_id, file_id)
        except (OSError, ValueError, sqlite3.Error):
            complete = False
            logging.getLogger("uvicorn.error").warning("Document cleanup deferred for project %s", project_id)
            continue
        async with app.db_client.begin() as session:
            await session.execute(text("DELETE FROM pending_deletions WHERE project_id=:project AND file_id=:file"),
                                  {"project": project_id, "file": file_id})
    return complete
