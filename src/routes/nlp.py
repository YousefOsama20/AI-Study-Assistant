import asyncio
import logging
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from controllers import NLPController
from models import ResponseSignal
from models.ChunkModel import ChunkModel
from models.ProjectModels import ProjectModel
from routes.schemes.nlp import PushRequest, SearchRequest
from services.document_processing.ProjectIndex import embed_chunk

logger = logging.getLogger("uvicorn.error")
nlp_router = APIRouter(prefix="/api/v1/nlp", tags=["api_v1", "nlp"])


async def _context(request, project_id):
    app = request.app
    projects = await ProjectModel.create_instance(app.db_client)
    project = await projects.get_project_or_create_one(project_id)
    return project, NLPController(
        vectordb_client=app.vectordb_client, embedding_client=app.embedding_client,
        generation_client=app.generation_client, template_parser=app.template_parser,
    )


@nlp_router.post("/index/push/{project_id}")
async def index_project(request: Request, project_id: int, push_request: PushRequest):
    app = request.app
    if app.embedding_client is None:
        raise HTTPException(503, "Embedding provider is not configured")
    await _context(request, project_id)
    model = await ChunkModel.create_instance(app.db_client)
    index = app.index
    async with index.lock:
        if not push_request.do_reset:
            index.check_model(project_id)
        records = []
        page = 1
        while True:
            batch = await model.get_poject_chunks(project_id, page_no=page)
            if not batch:
                break
            records.extend(batch)
            page += 1
        try:
            vectors = [await asyncio.to_thread(embed_chunk, app.embedding_client, chunk.chunk_text)
                       for chunk in records]
            index.clean.discard(project_id)
            if records:
                await asyncio.to_thread(index.write, project_id, records, vectors, bool(push_request.do_reset))
            await index.reconcile(project_id)
            if app.settings.desktop and records:
                await index.mark_rebuilt(project_id, records)
        except HTTPException:
            raise
        except Exception:
            logger.exception("Failed to index project %s", project_id)
            return JSONResponse(status_code=500, content={"signal": ResponseSignal.INSERT_INTO_VECTORDB_ERROR.value})
    return {"signal": ResponseSignal.INSERT_INTO_VECTORDB_SUCCESS.value, "inserted_items_count": len(records)}


@nlp_router.get("/index/info/{project_id}")
async def get_project_index_info(request: Request, project_id: int):
    project, controller = await _context(request, project_id)
    async with request.app.index.lock:
        await request.app.index.reconcile(project_id)
        if not request.app.vectordb_client.is_collection_exists(controller.create_collection_name(project_id)):
            raise HTTPException(404, "Index unavailable")
        info = controller.get_vector_db_collection_info(project)
    return {"signal": ResponseSignal.VECTORDB_COLLECTION_RETRIEVED.value, "collection_info": info}


async def _retrieve(request, project_id, query):
    if request.app.embedding_client is None:
        raise HTTPException(503, "Embedding provider is not configured")
    project, controller = await _context(request, project_id)
    async with request.app.index.lock:
        request.app.index.check_model(project_id)
        await request.app.index.reconcile(project_id)
        results = await asyncio.to_thread(
            controller.search_vector_db_collection, project, query.text, query.limit,
        )
    return controller, results


@nlp_router.post("/index/search/{project_id}")
async def search_index(request: Request, project_id: int, search_request: SearchRequest):
    _, results = await _retrieve(request, project_id, search_request)
    if not results:
        return JSONResponse(status_code=400, content={"signal": ResponseSignal.VECTORDB_SEARCH_ERROR.value})
    return {"signal": ResponseSignal.VECTORDB_SEARCH_SUCCESS.value, "results": results}


@nlp_router.post("/index/answer/{project_id}")
async def answer_rag(request: Request, project_id: int, search_request: SearchRequest):
    if request.app.generation_client is None:
        raise HTTPException(503, "Generation provider is not configured")
    controller, results = await _retrieve(request, project_id, search_request)
    answer, full_prompt, chat_history = await asyncio.to_thread(
        controller.answer_from_documents, search_request.text, results,
    )
    if not answer:
        return JSONResponse(status_code=400, content={"signal": ResponseSignal.RAG_ANSWER_ERROR.value})
    sources = [
        {"number": i, "excerpt": controller.generation_client.process_text(doc.text),
         **doc.model_dump(exclude={"text"})}
        for i, doc in enumerate(results, 1)
    ]
    cited = {int(number) for number in re.findall(r"\[(\d{1,9})\]", answer)}
    return {
        "signal": ResponseSignal.RAG_ANSWER_SUCCESS.value,
        "answer": answer,
        "sources": sources,
        "citations": [source for source in sources if source["number"] in cited],
        "full_prompt": full_prompt,
        "chat_history": chat_history,
    }
