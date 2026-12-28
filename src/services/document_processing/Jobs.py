"""Durable job state on the asset and project-local page checkpoints."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from langchain_core.documents import Document
from sqlalchemy import select

from models.db_schemes import Asset
from models.schemas.ProcessingJob import ProcessingJob


class JobInterrupted(Exception):
    """A cancellation, restart or newer attempt superseded this worker."""


def load_job(asset):
    data = (asset.asset_config or {}).get("job")
    return ProcessingJob.model_validate(data) if data else None


def set_job(asset, job):
    asset.asset_config = {**(asset.asset_config or {}), "job": job.model_dump(mode="json")}


def describe(asset):
    return {
        "asset_id": asset.asset_id,
        "file_id": asset.asset_name,
        **load_job(asset).model_dump(mode="json"),
    }


class JobStore:
    """One current import per asset. Serialize transitions on the asset row."""

    def __init__(self, db_client):
        self.sessions = db_client

    async def next_job(self):
        # Qdrant local mode gives the desktop process exclusive ownership of its library.
        # A processing/indexing row left by a previous process is resumable.
        async with self.sessions.begin() as session:
            query = (
                select(Asset)
                .where(Asset.asset_config["job"]["status"].as_string().in_(
                    ["queued", "processing", "indexing"]
                ))
                .order_by(Asset.asset_id).limit(1).with_for_update()
            )
            asset = await session.scalar(query)
            if asset is None:
                return None
            job = load_job(asset)
            job.status = "processing"
            job.attempts += 1
            job.embedded_chunks = 0
            job.error = None
            set_job(asset, job)
            return asset

    async def list_jobs(self, project_id):
        async with self.sessions() as session:
            assets = await session.scalars(select(Asset).where(
                Asset.asset_project_id == project_id,
                Asset.asset_config["job"]["job_id"].as_string().is_not(None),
            ).order_by(Asset.asset_id.desc()))
            return [describe(asset) for asset in assets]

    async def find(self, project_id, job_id, action=None):
        async with self.sessions.begin() as session:
            query = select(Asset).where(
                Asset.asset_project_id == project_id,
                Asset.asset_config["job"]["job_id"].as_string() == str(job_id),
            )
            if action:
                query = query.with_for_update()
            asset = await session.scalar(query)
            if asset is None:
                return None
            job = load_job(asset)
            if action == "cancel" and job.active:
                job.status = "cancelled"
            elif action == "retry" and job.status in {"cancelled", "failed", "awaiting_index"}:
                job.status = "queued"
                job.error = None
            if action:
                set_job(asset, job)
            return describe(asset)

    async def enqueue(self, project_id, options):
        async with self.sessions.begin() as session:
            asset = await session.scalar(select(Asset).where(
                Asset.asset_project_id == project_id, Asset.asset_name == options.file_id,
            ).with_for_update())
            if asset is None:
                return None
            job = load_job(asset)
            if not job or not job.active:
                set_job(asset, ProcessingJob(chunk_size=options.chunk_size, overlap_size=options.overlap_size))
            return describe(asset)

    async def save(self, asset_id, job):
        async with self.sessions.begin() as session:
            asset = await session.get(Asset, asset_id, with_for_update=True)
            verify_attempt(asset, job)
            set_job(asset, job)


def verify_attempt(asset, job):
    current = load_job(asset) if asset else None
    if (not current or current.job_id != job.job_id or current.attempts != job.attempts
            or current.status not in {"processing", "indexing"}):
        raise JobInterrupted()


class PageCheckpoints:
    """Persist parsed pages after their image files have been flushed to disk."""

    def __init__(self, path: Path, job_id, settings, progress):
        self.database = path.parent / ".jobs.sqlite3"
        self.job_id = str(job_id)
        self.progress = progress
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        options = {key: value for key, value in settings.model_dump(mode="json").items()
                   if key.startswith(("OCR_", "IMAGE_", "TESSERACT_", "PADDLE_", "PDF_"))}
        digest.update(json.dumps(options, sort_keys=True).encode())
        self.version = digest.hexdigest()
        with closing(sqlite3.connect(self.database)) as db, db:
            # The worker processes one job at a time. A fresh import supersedes
            # any abandoned checkpoint set for this file, even after a restart.
            db.execute("CREATE TABLE IF NOT EXISTS owners (file_id TEXT PRIMARY KEY, job_id TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS pages (
                job_id TEXT, version TEXT, page INTEGER, document TEXT,
                PRIMARY KEY(job_id, page))""")
            db.execute("""DELETE FROM pages WHERE job_id IN (
                        SELECT job_id FROM owners WHERE file_id=? AND job_id<>?)""",
                       (path.name, self.job_id))
            db.execute("INSERT OR REPLACE INTO owners VALUES (?, ?)", (path.name, self.job_id))
            db.execute("DELETE FROM pages WHERE job_id=? AND version<>?", (self.job_id, self.version))

    def restore(self, number, directory):
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute("SELECT document FROM pages WHERE job_id=? AND version=? AND page=?",
                             (self.job_id, self.version, number)).fetchone()
        if row is None:
            return None
        document = Document.model_validate_json(row[0])
        for image in document.metadata.get("images", []):
            if any(not (directory / image[key]).is_file() for key in ("file", "preview")):
                return None
        return document

    def save(self, number, document):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?)",
                       (self.job_id, self.version, number, document.model_dump_json()))

    def clear(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM pages WHERE job_id=?", (self.job_id,))
            db.execute("DELETE FROM owners WHERE job_id=?", (self.job_id,))
