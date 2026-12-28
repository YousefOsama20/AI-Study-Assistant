import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from controllers.BassController import BassController
from helpers.config import get_settings
from routes import base, data, nlp
from services.document_processing.PDFImages import clean_staging
from services.document_processing.ProjectIndex import ProjectIndex
from services.document_processing.Worker import ImportWorker
from services.ocr.providers.TesseractProvider import TesseractProvider
from stores.llm.LLMProviderFactory import LLMProviderFactory
from stores.llm.templates.template_perser import TemplateParser
from stores.vectordb.VectorDBProviderFactory import VectorDBProviderFactory


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if settings.OCR_ENABLED and "tesseract" in (settings.OCR_PROVIDER, settings.OCR_FALLBACK_PROVIDER):
        try:
            TesseractProvider(settings).check_installation()
        except RuntimeError as error:
            logging.getLogger("uvicorn.error").warning("%s", error)
    app.db_engine = create_async_engine(settings.database_url("postgresql+asyncpg"))
    app.db_client = async_sessionmaker(app.db_engine, expire_on_commit=False)
    app.vectordb_client = VectorDBProviderFactory(settings).create(settings.VECTOR_DB_BACKEND)
    try:
        factory = LLMProviderFactory(settings)
        app.generation_client = factory.create(settings.GENERATION_BACKEND)
        if app.generation_client:
            app.generation_client.set_generation_model(settings.GENERATION_MODEL_ID)
        app.embedding_client = factory.create(settings.EMBEDDING_BACKEND)
        if app.embedding_client:
            app.embedding_client.set_embedding_model(settings.EMBEDDING_MODEL_ID, settings.EMBEDDING_MODEL_SIZE)
        app.vectordb_client.connect()
        await asyncio.to_thread(clean_staging, BassController().files_dir)
        app.template_parser = TemplateParser(settings.PRIMARY_LANG, settings.DEFAULT_LANG)
        app.index = ProjectIndex(app)
        app.imports = ImportWorker(app)
        task = asyncio.create_task(app.imports.run())
        try:
            yield
        finally:
            app.imports.stop()
            await task
    finally:
        app.vectordb_client.disconnect()
        await app.db_engine.dispose()


app = FastAPI(lifespan=lifespan)
app.include_router(base.base_router)
app.include_router(data.data_router)
app.include_router(nlp.nlp_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=5000, reload=True)
