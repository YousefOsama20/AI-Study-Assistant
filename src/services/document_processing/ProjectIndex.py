"""Keep the local vector cache aligned with committed SQL chunks."""

import asyncio
from pathlib import PureWindowsPath

from sqlalchemy import select
from fastapi import HTTPException

from models.ChunkModel import ChunkModel
from models.db_schemes import Asset, DataChunk
from stores.llm.LLMEnums import DocumentTypeEnum
from .Jobs import load_job, set_job


def embed_chunk(client, text):
    vector = client.embed_text(text=text, document_type=DocumentTypeEnum.DOCUMENT.value)
    if not vector or len(vector) != client.embedding_size:
        raise ValueError("Invalid embedding size")
    return vector


def embedding_metadata(settings):
    return {"embedding_provider": settings.EMBEDDING_BACKEND,
            "embedding_model": settings.EMBEDDING_MODEL_ID}


class ProjectIndex:
    def __init__(self, app):
        self.app = app
        self.lock = asyncio.Lock()
        # Job readers need only wait for the short commit and cleanup window.
        # The main index lock can also span slow provider calls.
        self.publication = asyncio.Lock()
        self.clean = set()

    def requires_rebuild(self, project_id):
        client = self.app.embedding_client
        store = self.app.vectordb_client
        name = f"collection_{project_id}"
        if client is None or not store.is_collection_exists(name):
            return False
        config = store.get_collection_info(name).config
        if config.params.vectors.size != client.embedding_size:
            return True
        expected = embedding_metadata(self.app.settings)
        metadata = config.metadata or {}
        if "embedding_provider" not in metadata:
            # Older collections lack model information. Require explicit migration to OpenRouter.
            return expected["embedding_provider"] == "OPENROUTER"
        return any(metadata.get(key) != value for key, value in expected.items())

    def check_model(self, project_id):
        if self.requires_rebuild(project_id):
            raise HTTPException(409, "Embedding model changed. Rebuild the project index before using AI.")

    async def reconcile(self, project_id):
        """Recover after a crash between the Qdrant write and the SQL commit."""
        if project_id in self.clean:
            return
        store = self.app.vectordb_client
        collection = f"collection_{project_id}"
        if store.is_collection_exists(collection):
            async with self.app.db_client() as session:
                ids = await session.scalars(select(DataChunk.chunk_uuid).where(
                    DataChunk.chunk_project_id == project_id
                ))
                active = {str(uid) for uid in ids}
                legacy, missing = await asyncio.to_thread(store.remove_stale, collection, active)
                if legacy:
                    # Older indexes used numeric positions instead of chunk UUIDs.
                    rows = await session.execute(
                        select(DataChunk, Asset).join(Asset, DataChunk.chunk_asset_id == Asset.asset_id)
                        .where(DataChunk.chunk_project_id == project_id)
                    )
                    sources = {}
                    for chunk, asset in rows:
                        if str(chunk.chunk_uuid) not in missing:
                            continue
                        metadata = chunk.chunk_metadata or {}
                        key = (asset.asset_name, chunk.chunk_text, metadata.get("page"))
                        sources.setdefault(key, []).append((chunk, asset))
                    for point in legacy:
                        metadata = point.payload.get("metadata") or {}
                        file_id = metadata.get("file_id") or PureWindowsPath(metadata.get("source") or "").name
                        key = (file_id, point.payload["text"], metadata.get("page"))
                        if sources.get(key):
                            chunk, asset = sources[key].pop()
                            updated = dict(chunk.chunk_metadata or {}, file_id=file_id, asset_id=asset.asset_id,
                                           title=(asset.asset_config or {}).get("original_name") or file_id)
                            if not await asyncio.to_thread(store.insert_one, collection, chunk.chunk_text,
                                                           point.vector, updated, str(chunk.chunk_uuid)):
                                raise RuntimeError("Legacy index migration failed")
                    await asyncio.to_thread(store.delete_points, collection, [point.id for point in legacy])
        self.clean.add(project_id)

    async def publish(self, project_id, chunks, manifests, *, job=None, vectors=None, reset=False):
        # Readers and writers share the lock. SQL remains the source of truth if either write fails.
        async with self.lock:
            self.clean.discard(project_id)
            if vectors:
                await asyncio.to_thread(self.write, project_id, chunks, vectors)
            model = await ChunkModel.create_instance(self.app.db_client)
            kwargs = {"job": job} if job else {}
            async with self.publication:
                await model.insert_many_chunks(
                    chunks, reset_project_id=project_id if reset else None,
                    image_manifests=manifests, **kwargs,
                )
                await self.reconcile(project_id)

    def write(self, project_id, chunks, vectors, reset=False):
        collection = f"collection_{project_id}"
        store = self.app.vectordb_client
        if not reset:
            self.check_model(project_id)
        store.create_collection(collection, self.app.embedding_client.embedding_size, do_reset=reset,
                                metadata=embedding_metadata(self.app.settings))
        if not store.insert_many(
            collection, texts=[chunk.chunk_text for chunk in chunks], vectors=vectors,
            metadata=[chunk.chunk_metadata for chunk in chunks],
            record_ids=[str(chunk.chunk_uuid) for chunk in chunks],
        ):
            if reset:
                # A partial rebuild must never be served as a completed collection.
                store.delete_collection(collection)
            raise RuntimeError("Vector write failed")

    async def mark_rebuilt(self, project_id, records):
        """Record a successful manual rebuild of previously offline documents."""
        counts = {}
        for record in records:
            counts[record.chunk_asset_id] = counts.get(record.chunk_asset_id, 0) + 1
        async with self.app.db_client.begin() as session:
            assets = await session.scalars(select(Asset).where(Asset.asset_project_id == project_id))
            for asset in assets:
                config = asset.asset_config or {}
                if asset.asset_id not in counts or config.get("indexed"):
                    continue
                job = load_job(asset)
                if job and job.status == "awaiting_index":
                    job.status = "review_needed" if job.result and job.result.review_pages else "indexed"
                    job.embedded_chunks = counts[asset.asset_id]
                    job.error = None
                    set_job(asset, job)
                asset.asset_config = dict(asset.asset_config or {}, indexed=True)
