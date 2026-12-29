import asyncio
from contextlib import asynccontextmanager
import logging
import secrets

from fastapi import FastAPI, Request, Response
from sqlalchemy.ext.asyncio import async_sessionmaker

from controllers.BassController import BassController
from helpers.config import get_settings
from routes import base, data, nlp, library
from services.DesktopLibrary import library_engine, own_library, finish_deletions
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
    app.state.launch_token = secrets.token_urlsafe(32) if settings.desktop else None
    with own_library(settings):
        async with run_backend(app, settings):
            yield


@asynccontextmanager
async def run_backend(app, settings):
    app.settings = settings
    app.ocr_ready = settings.OCR_ENABLED
    app.ocr_languages = []
    if settings.OCR_ENABLED and "tesseract" in (settings.OCR_PROVIDER, settings.OCR_FALLBACK_PROVIDER):
        try:
            app.ocr_languages = TesseractProvider(settings).check_installation() or []
        except RuntimeError as error:
            app.ocr_ready = False
            logging.getLogger("uvicorn.error").warning("%s", error)
    app.db_engine = library_engine(settings)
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
        app.manual_imports = set()
        if settings.desktop:
            await finish_deletions(app)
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
app.include_router(library.router)


@app.middleware("http")
async def desktop_access(request: Request, call_next):
    token = request.app.state.launch_token
    if token:
        supplied = request.headers.get("authorization", "").encode("utf-8")
        if not secrets.compare_digest(supplied, f"Bearer {token}".encode("ascii")):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return await call_next(request)


@app.get("/api/v1/ready")
async def ready(request: Request):
    backend = request.app
    return {"ready": True, "profile": backend.settings.AISTUDY_PROFILE,
            "ocr": backend.ocr_ready, "language": backend.settings.OCR_DEFAULT_LANGUAGE,
            "ocr_languages": backend.ocr_languages, "file_limit_mb": backend.settings.FILE_MAX_SIZE,
            "keyword_search": backend.settings.desktop, "embeddings": backend.embedding_client is not None,
            "generation": backend.generation_client is not None}


if __name__ == "__main__":
    if get_settings().desktop:
        from desktop import launch
        launch()
    else:
        import uvicorn
        uvicorn.run("main:app", host="127.0.0.1", port=5000, reload=True)
