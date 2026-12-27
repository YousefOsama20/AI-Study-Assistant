import logging
from pathlib import Path

import aiofiles
from fastapi import APIRouter, Depends, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from controllers import DataController, ProcessController
from helpers.config import Settings, get_settings
from models import ResponseSignal
from models.AssetModel import AssetModel
from models.ChunkModel import ChunkModel
from models.ProjectModels import ProjectModel
from models.db_schemes import Asset, DataChunk
from models.enums.AssetTypeEnum import AssetTypeEnum
from services.document_processing.UploadValidation import InvalidUpload, validate_payload
from services.ocr.OCRService import OCRUnavailable
from .schemes.data import ProcessRequest

logger = logging.getLogger("uvicorn.error")
data_router = APIRouter(prefix="/api/v1/data", tags=["api_v1", "data"])


def error_response(signal: str, status_code: int = 400, **details):
    return JSONResponse(status_code=status_code, content={"signal": signal, **details})


@data_router.post("/upload/{project_id}")
async def upload_data(request: Request, project_id: int, file: UploadFile,
                      app_settings: Settings = Depends(get_settings)):
    controller = DataController()
    valid, signal = controller.validate_uploaded_file(file)
    if not valid:
        return error_response(signal)
    if not file.filename:
        return error_response(ResponseSignal.FILE_TYPE_MISMATCH.value)

    file_path, file_id = controller.generate_unique_filepath(file.filename, project_id)
    path = Path(file_path)
    size = 0
    created = False
    published = False
    try:
        async with aiofiles.open(path, "xb") as target:
            created = True
            while chunk := await file.read(app_settings.FILE_DEFAULT_CHUNK_SIZE):
                size += len(chunk)
                if size > app_settings.FILE_MAX_SIZE * controller.size_scale:
                    raise InvalidUpload(ResponseSignal.FILE_SIZE_EXCEEDED.value)
                await target.write(chunk)

        await run_in_threadpool(validate_payload, path, file.content_type)
        projects = await ProjectModel.create_instance(request.app.db_client)
        await projects.get_project_or_create_one(project_id)
        assets = await AssetModel.create_instance(request.app.db_client)
        asset = await assets.create_asset(Asset(
            asset_project_id=project_id,
            asset_type=AssetTypeEnum.FILE.value,
            asset_name=file_id,
            asset_size=size,
            asset_config={"file_path": str(path), "file_id": file_id, "original_name": file.filename},
        ))
        published = True
    except InvalidUpload as error:
        return error_response(str(error))
    except OSError:
        logger.exception("Upload failed for project %s", project_id)
        return error_response(ResponseSignal.FILE_UPLOAD_FAILED.value)
    finally:
        if created and not published:
            path.unlink(missing_ok=True)

    return {"signal": ResponseSignal.FILE_UPLOAD_SUCCESS.value, "file_id": file_id, "asset_id": asset.asset_id}


@data_router.post("/process/{project_id}")
async def process_endpoint(request: Request, project_id: int, process_request: ProcessRequest):
    assets = await AssetModel.create_instance(request.app.db_client)
    if process_request.file_id:
        asset = await assets.get_asset_record(project_id, process_request.file_id)
        if asset is None:
            return error_response(ResponseSignal.FILE_ID_ERROR.value)
        files = [asset]
    else:
        files = await assets.get_all_project_assets(project_id, AssetTypeEnum.FILE.value)
        if not files:
            return error_response(ResponseSignal.NO_FILES_ERROR.value)

    controller = ProcessController(project_id)
    records = []
    ocr_pages = 0
    review_pages = 0
    for asset in files:
        try:
            documents = await run_in_threadpool(controller.get_file_content, asset.asset_name)
            if not documents:
                return error_response(ResponseSignal.FILE_PROCESS_FAILED.value, asset_id=asset.asset_id)
            chunks = await run_in_threadpool(
                controller.process_file_content, documents, asset.asset_name,
                process_request.chunk_size, process_request.overlap_size,
            )
        except OCRUnavailable as error:
            return error_response(ResponseSignal.OCR_UNAVAILABLE.value, 503, detail=str(error), asset_id=asset.asset_id)
        except (ValueError, OSError, RuntimeError):
            logger.exception("Failed to process asset %s", asset.asset_id)
            return error_response(ResponseSignal.FILE_PROCESS_FAILED.value, asset_id=asset.asset_id)

        if not chunks:
            return error_response(ResponseSignal.FILE_PROCESS_FAILED.value, asset_id=asset.asset_id)
        ocr_pages += sum(doc.metadata.get("ocr_status") in {"ok", "review", "empty"} for doc in documents)
        review_pages += sum(bool(doc.metadata.get("needs_ocr_review")) for doc in documents)
        records.extend(
            DataChunk(
                chunk_text=chunk.page_content,
                chunk_metadata=chunk.metadata,
                chunk_order=index,
                chunk_project_id=project_id,
                chunk_asset_id=asset.asset_id,
            )
            for index, chunk in enumerate(chunks, start=1)
        )

    chunks_model = await ChunkModel.create_instance(request.app.db_client)
    inserted = await chunks_model.insert_many_chunks(
        records, reset_project_id=project_id if process_request.do_reset else None,
    )
    return {
        "signal": ResponseSignal.PROCESSING_SUCCESS.value,
        "inserted_chunks": inserted,
        "processed_files": len(files),
        "ocr_pages": ocr_pages,
        "review_pages": review_pages,
    }
