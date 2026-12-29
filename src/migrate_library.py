"""Copy a stopped PostgreSQL library into a new, verified desktop folder."""

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

from sqlalchemy import MetaData, Table, create_engine, func, select, text
from sqlalchemy.orm import Session

from helpers.config import Settings
from models.db_schemes import Asset, DataChunk, Project
from services.DesktopLibrary import original_path, own_library, read_manifest, replace_pages
from services.document_processing.PDFImages import PDFImageStore, image_directory
from services.document_processing.ProjectIndex import embed_chunk, embedding_metadata
from stores.llm.LLMProviderFactory import LLMProviderFactory
from stores.vectordb.Provider.QdrantDBProvider import QdrantDB


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def copy_verified(source, target, expected=None):
    if not source.is_file() or source.resolve() != source:
        raise ValueError(f"Missing or redirected source file: {source.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise ValueError("Duplicate document filename")
    shutil.copyfile(source, target)
    if digest(target) != (expected or digest(source)):
        raise ValueError(f"Copy verification failed for {source.name}")


def legacy_pages(chunks):
    # Pre-manifest projects only have chunk text. Recover page order and remove
    # overlapping characters when the splitter recorded start offsets.
    bodies = defaultdict(str)
    for chunk in chunks:
        meta = chunk.get("chunk_metadata") or {}
        number = meta.get("page_number") or (meta.get("page") or 0) + 1
        start = meta.get("start_index")
        content = chunk["chunk_text"]
        body = bodies[number]
        if isinstance(start, int) and 0 <= start <= len(body) and content.startswith(body[start:]):
            bodies[number] = body[:start] + content
        else:
            bodies[number] = (body + "\n" + content).strip()
    return [{"page_number": i, "text": body, "images": []} for i, body in sorted(bodies.items())]


def copy_document(source_files, target, row, chunks, rebuild):
    project, name = row["asset_project_id"], row["asset_name"]
    destination = original_path(target, project, name)
    source = source_files / str(project) / name
    if not source.is_relative_to(source_files) or source.stat().st_size != row["asset_size"]:
        raise ValueError(f"Source file size mismatch for {name}")
    copy_verified(source, destination)
    config = dict(row.get("asset_config") or {})
    config.update(file_id=name, file_path=destination.relative_to(target.data_root).as_posix())
    config["original_name"] = config.get("original_name") or name
    manifest = config.get("image_manifest")
    if manifest:
        pages = read_manifest(source, manifest)
        filenames = {item[key] for page in pages for item in page["images"] for key in ("file", "preview")}
        for filename in filenames | {manifest}:
            if not re.fullmatch(r"[a-f0-9]{64}\.[a-z0-9]+", filename):
                raise ValueError("Invalid image name")
            copy_verified(image_directory(source) / filename, image_directory(destination) / filename,
                          Path(filename).stem)
    elif chunks:
        pages = legacy_pages(chunks)
        store = PDFImageStore(destination)
        with store.staging:
            config["image_manifest"] = store.publish(pages)
        config["reconstructed_from_chunks"] = True
    else:
        pages = []
    config.update(page_count=len(pages), image_count=sum(len(p["images"]) for p in pages),
                  indexed=bool(chunks and rebuild))
    job = config.get("job")
    if job and job["status"] in {"queued", "processing", "indexing"}:
        raise ValueError("Finish or cancel source imports before migration")
    if job and chunks and not rebuild and job["status"] in {"indexed", "review_needed"}:
        job.update(status="awaiting_index", error="index_rebuild_required", embedded_chunks=0)
    elif job and chunks and rebuild and job["status"] == "awaiting_index":
        status = "review_needed" if (job.get("result") or {}).get("review_pages") else "indexed"
        job.update(status=status, error=None, embedded_chunks=len(chunks))
    row["asset_config"] = config
    for chunk in chunks:
        meta = dict(chunk["chunk_metadata"] or {})
        meta.pop("source", None)
        meta.update(file_id=name, title=config["original_name"], asset_id=row["asset_id"])
        chunk["chunk_metadata"] = meta
    return pages


def rebuild_vectors(settings, target, connection):
    client = LLMProviderFactory(settings).create(settings.EMBEDDING_BACKEND)
    if client is None:
        raise ValueError("Configure an embedding provider before requesting --rebuild-index")
    client.set_embedding_model(settings.EMBEDDING_MODEL_ID, settings.EMBEDDING_MODEL_SIZE)
    store = QdrantDB(str(target.data_root / "indexes" / "qdrant"), settings.VECTOR_DB_DISTANCE_METHOD)
    store.connect()
    try:
        with Session(connection) as session:
            for chunk in session.scalars(select(DataChunk).order_by(DataChunk.chunk_project_id)):
                collection = f"collection_{chunk.chunk_project_id}"
                store.create_collection(collection, client.embedding_size, metadata=embedding_metadata(settings))
                if not store.insert_one(collection, chunk.chunk_text, embed_chunk(client, chunk.chunk_text),
                                        chunk.chunk_metadata, str(chunk.chunk_uuid)):
                    raise RuntimeError("Vector rebuild failed")
    finally:
        store.disconnect()


def transfer(source, output, files, target, provider_settings, rebuild):
    # Reflect the source to support databases that predate project_name.
    metadata = MetaData()
    projects, assets, chunks = [Table(name, metadata, autoload_with=source)
                                for name in ("projects", "assets", "chunks")]
    counts = {t.name: source.scalar(select(func.count()).select_from(t)) for t in (projects, assets, chunks)}
    for row in source.execute(select(projects)).mappings():
        output.execute(Project.__table__.insert(), dict(row))
    page_count = 0
    for asset_row in source.execute(select(assets)).mappings():
        asset = dict(asset_row)
        query = select(chunks).where(chunks.c.chunk_asset_id == asset["asset_id"]).order_by(chunks.c.chunk_order)
        records = [dict(c) for c in source.execute(query).mappings()]
        if any(c["chunk_project_id"] != asset["asset_project_id"] for c in records):
            raise ValueError("Inconsistent project ownership")
        pages = copy_document(files, target, asset, records, rebuild)
        output.execute(Asset.__table__.insert(), asset)
        replace_pages(output, asset["asset_id"], pages)
        if records:
            output.execute(DataChunk.__table__.insert(), records)
        page_count += len(pages)
        for page in pages[::max(len(pages) - 1, 1)]:
            saved = output.scalar(text("SELECT body FROM pages WHERE asset_id=:asset AND page_number=:page"),
                                  {"asset": asset["asset_id"], "page": page["page_number"]})
            if saved != page["text"]:
                raise ValueError("Page text verification failed")
    counts["pages"] = page_count
    for table, expected in counts.items():
        if output.scalar(text(f"SELECT COUNT(*) FROM {table}")) != expected:
            raise ValueError(f"Record count mismatch for {table}")
    if output.exec_driver_sql("PRAGMA foreign_key_check").first():
        raise ValueError("Invalid library relationships")
    output.exec_driver_sql("INSERT INTO page_search(page_search, rank) VALUES('integrity-check', 1)")
    if rebuild:
        rebuild_vectors(provider_settings, target, output)
    return counts


def migrate(settings, files, destination, rebuild=False):
    files, destination = files.resolve(), destination.resolve()
    if destination.exists() or destination.is_relative_to(files):
        raise ValueError("Choose a new destination outside the source files directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source = create_engine(settings.database_url("postgresql+psycopg"), isolation_level="REPEATABLE READ",
                           hide_parameters=True)
    try:
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".migration-") as temp:
            root = Path(temp) / "library"
            target = settings.model_copy(update={"AISTUDY_PROFILE": "desktop", "AISTUDY_DATA_DIR": str(root)})
            with own_library(target):
                output = create_engine(target.library_url(), hide_parameters=True)
                try:
                    with source.begin() as pg, output.begin() as db:
                        pg.exec_driver_sql("SET TRANSACTION READ ONLY")
                        db.exec_driver_sql("PRAGMA foreign_keys=ON")
                        counts = transfer(pg, db, files, target, settings, rebuild)
                finally:
                    output.dispose()
            root.rename(destination)
            return counts
    finally:
        source.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-files", type=Path)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--rebuild-index", action="store_true",
                        help="Send chunk text to the configured embedding provider to build local vectors")
    options = parser.parse_args()
    settings = Settings(AISTUDY_PROFILE="postgres")
    print(json.dumps(migrate(settings, options.source_files or settings.documents,
                             options.destination, options.rebuild_index)))
