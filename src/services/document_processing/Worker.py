"""Single local background worker tied to the FastAPI lifespan."""

import asyncio
import logging
from pathlib import Path
from fastapi import HTTPException

from controllers.ProcessController import ProcessController
from services.ocr.OCRService import OCRUnavailable
from .Jobs import JobInterrupted, JobStore, PageCheckpoints, load_job
from .ProjectIndex import embed_chunk

logger = logging.getLogger("uvicorn.error")


class ImportWorker:
    def __init__(self, app):
        self.app = app
        self.jobs = JobStore(app.db_client)
        self.wake = asyncio.Event()
        self.stopping = False
        self.running_asset = None

    async def run(self):
        # Scan on startup and after every notification. Clear before querying so
        # an upload committed during the query cannot be missed.
        while not self.stopping:
            self.wake.clear()
            try:
                asset = await self.jobs.next_job()
                if asset is None:
                    await self.wake.wait()
                else:
                    self.running_asset = asset.asset_id
                    try:
                        await self.process(asset)
                    finally:
                        self.running_asset = None
            except JobInterrupted:
                continue
            except Exception as error:
                logger.warning("Import queue unavailable (%s). Retrying.", type(error).__name__)
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass

    def stop(self):
        self.stopping = True
        self.wake.set()

    async def process(self, asset):
        job = load_job(asset)
        controller = ProcessController(asset.asset_project_id)
        loop = asyncio.get_running_loop()

        def progress(completed, total, saved_images=0):
            if self.stopping:
                raise JobInterrupted()
            if job.total_pages == total and job.completed_pages == completed:
                return
            job.completed_pages, job.total_pages = completed, total
            job.saved_images = saved_images
            asyncio.run_coroutine_threadsafe(self.jobs.save(asset.asset_id, job), loop).result()

        try:
            loader = controller.get_file_loader(asset.asset_name)
            if loader is None:
                raise FileNotFoundError(asset.asset_name)
            cache = await asyncio.to_thread(
                PageCheckpoints, Path(loader.file_path), job.job_id, controller.app_setting, progress,
            )
            records, manifest, result = await asyncio.to_thread(controller.prepare_asset, asset, job, cache)
            job.completed_pages = job.total_pages
            job.result = result
            job.status = "indexing"
            await self.jobs.save(asset.asset_id, job)
            vectors = []
            if records:
                client = self.app.embedding_client
                if client is None:
                    job.error = "embedding_provider_missing"
                elif self.app.index.requires_rebuild(asset.asset_project_id):
                    job.error = "embedding_model_changed"
                else:
                    for record in records:
                        if self.stopping:
                            raise JobInterrupted()
                        try:
                            vector = await asyncio.to_thread(embed_chunk, client, record.chunk_text)
                        except HTTPException as error:
                            job.error = error.detail
                            break
                        except Exception as error:
                            logger.warning("Embedding failed (%s)", type(error).__name__)
                            job.error = "embedding_failed"
                            break
                        vectors.append(vector)
                        job.embedded_chunks = len(vectors)
                        await self.jobs.save(asset.asset_id, job)

            if self.stopping:
                raise JobInterrupted()
            if job.error:
                job.status = "awaiting_index"
                # Keep a previous successful revision searchable while its replacement waits.
                config = asset.asset_config or {}
                if config.get("image_manifest") and config.get("indexed", True):
                    await self.jobs.save(asset.asset_id, job)
                    return
                vectors = []
            elif result.review_pages:
                job.status = "review_needed"
            else:
                job.status = "indexed" if records else "completed"
            await self.app.index.publish(
                asset.asset_project_id, records, {asset.asset_id: manifest}, job=job, vectors=vectors,
            )
        except JobInterrupted:
            raise
        except Exception as error:
            logger.exception("Import failed for asset %s", asset.asset_id)
            job.status = "failed"
            job.error = "ocr_unavailable" if isinstance(error, OCRUnavailable) else "processing_failed"
            await self.jobs.save(asset.asset_id, job)
            return

        if job.status != "awaiting_index":
            await asyncio.to_thread(cache.clear)
