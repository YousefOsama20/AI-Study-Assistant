import asyncio

from helpers.config import get_settings
from services.DesktopLibrary import original_path, read_manifest, replace_pages
from .BaseDataModel import BaseDataModel
from .db_schemes import Asset, DataChunk
from services.document_processing.Jobs import JobInterrupted, load_job, set_job, verify_attempt
from sqlalchemy.future import select
from sqlalchemy import delete

class ChunkModel(BaseDataModel):
    def __init__(self, db_client: object):
        super().__init__(db_client=db_client)
        self.db_client = self.db_client

    @classmethod
    async def create_instance(cls, db_client: object):
        instance = cls(db_client)
        return instance

    async def create_chunk(self, chunk: DataChunk):

        async with self.db_client() as session:
            async with session.begin():
                session.add(chunk)
            await session.commit()
            await session.refresh(chunk)
        return chunk


    async def get_chunk(self, chunk_id: str):

        async with self.db_client() as session:
            result = await session.execute(select(DataChunk).where(DataChunk.chunk_id == chunk_id))
            chunk = result.scalar_one_or_none()
        return chunk


    async def insert_many_chunks(self, chunks: list, batch_size: int = 100,
                                 reset_project_id: int | None = None,
                                 image_manifests: dict[int, str] | None = None, job=None):

        async with self.db_client() as session:
            async with session.begin():
                # Publish each immutable manifest with its chunks, including textless PDFs.
                for asset_id, manifest in sorted((image_manifests or {}).items()):
                    asset = await session.get(Asset, asset_id, with_for_update=True)
                    if asset is None:
                        raise ValueError("Document disappeared during processing")
                    current = load_job(asset)
                    if job:
                        verify_attempt(asset, job)
                        set_job(asset, job)
                    elif current and current.active:
                        raise JobInterrupted()
                    elif current:
                        asset.asset_config = {k: v for k, v in asset.asset_config.items() if k != "job"}
                    asset.asset_config = {**(asset.asset_config or {}), "image_manifest": manifest}
                    if session.get_bind().dialect.name == "sqlite":
                        original = original_path(get_settings(), asset.asset_project_id, asset.asset_name)
                        pages = await asyncio.to_thread(read_manifest, original, manifest)
                        await session.run_sync(lambda db: replace_pages(db, asset_id, pages))
                        asset.asset_config = dict(asset.asset_config, page_count=len(pages),
                                                  indexed=bool(job and job.status in {"indexed", "review_needed"}),
                                                  image_count=sum(len(p.get("images", [])) for p in pages))
                if reset_project_id is not None:
                    await session.execute(delete(DataChunk).where(DataChunk.chunk_project_id == reset_project_id))
                elif image_manifests:
                    await session.execute(delete(DataChunk).where(
                        DataChunk.chunk_asset_id.in_(list(image_manifests))
                    ))
                for i in range(0, len(chunks), batch_size):
                    batch = chunks[i:i+batch_size]
                    session.add_all(batch)
        return len(chunks)
        
    async def delete_chunks_by_project_id(self, project_id: int):
        async with self.db_client() as session:
            stmt = delete(DataChunk).where(DataChunk.chunk_project_id == project_id)
            result = await session.execute(stmt)
            await session.commit()
        return result.rowcount
    
    async def get_poject_chunks(self, project_id: int, page_no: int=1, page_size: int=50):
        async with self.db_client() as session:
            stmt = (select(DataChunk).where(DataChunk.chunk_project_id == project_id)
                    .order_by(DataChunk.chunk_id).offset((page_no - 1) * page_size).limit(page_size))
            result = await session.execute(stmt)
            records = result.scalars().all()
        return records



