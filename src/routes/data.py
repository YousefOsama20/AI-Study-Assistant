import base64
import json
import logging
import re
from pathlib import Path
from uuid import UUID

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from controllers import DataController, ProcessController
from helpers.config import Settings, get_settings
from models import ResponseSignal
from models.AssetModel import AssetModel
from models.ProjectModels import ProjectModel
from models.db_schemes import Asset
from models.schemas.ProcessingJob import ProcessingJob, ProcessingResult
from models.enums.AssetTypeEnum import AssetTypeEnum
from services.document_processing.Jobs import JobInterrupted, load_job
from services.document_processing.UploadValidation import InvalidUpload, validate_payload
from services.document_processing.PDFImages import image_directory
from services.ocr.OCRService import OCRUnavailable
from .schemes.data import ProcessRequest

logger = logging.getLogger("uvicorn.error")
data_router = APIRouter(prefix="/api/v1/data", tags=["api_v1", "data"])


def error_response(signal: str, status_code: int = 400, **details):
    return JSONResponse(status_code=status_code, content={"signal": signal, **details})


@data_router.post("/upload/{project_id}")
async def upload_data(request: Request, project_id: int, file: UploadFile,
                      auto_process: bool = False,
                      app_settings: Settings = Depends(get_settings)):
    controller = DataController()
    valid, signal = controller.validate_uploaded_file(file)
    if not valid:
        return error_response(signal)
    if not file.filename:
        return error_response(ResponseSignal.FILE_TYPE_MISMATCH.value)

    # .NET Framework sends non-ASCII filenames as UTF-8 encoded words.
    filename = file.filename
    encoded = re.fullmatch(r"=\?utf-8\?B\?([A-Za-z0-9+/=]+)\?=", filename, re.IGNORECASE)
    if encoded:
        try:
            filename = base64.b64decode(encoded[1], validate=True).decode("utf-8")
        except ValueError:
            return error_response(ResponseSignal.FILE_TYPE_MISMATCH.value)
    if not filename or any(ord(c) < 32 for c in filename):
        return error_response(ResponseSignal.FILE_TYPE_MISMATCH.value)
    file_path, file_id = controller.generate_unique_filepath(filename, project_id)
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
        config = {"file_path": path.relative_to(app_settings.data_root).as_posix(),
                  "file_id": file_id, "original_name": filename}
        if auto_process:
            config["job"] = ProcessingJob().model_dump(mode="json")
        asset = await assets.create_asset(Asset(
            asset_project_id=project_id,
            asset_type=AssetTypeEnum.FILE.value,
            asset_name=file_id,
            asset_size=size,
            asset_config=config,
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

    response = {"signal": ResponseSignal.FILE_UPLOAD_SUCCESS.value, "file_id": file_id, "asset_id": asset.asset_id}
    if auto_process:
        request.app.imports.wake.set()
        return JSONResponse(status_code=202, content={**response, **config["job"]})
    return response


@data_router.post("/jobs/{project_id}", status_code=202)
async def enqueue(request: Request, project_id: int, options: ProcessRequest):
    if not options.file_id or options.do_reset:
        raise HTTPException(422, "Specify one file_id for background processing")
    async with request.app.index.publication:
        result = await request.app.imports.jobs.enqueue(project_id, options)
    if result is None:
        raise HTTPException(404, "Document not found")
    request.app.imports.wake.set()
    return result


async def _job(request, project_id, job_id, action=None):
    async with request.app.index.publication:
        result = await request.app.imports.jobs.find(project_id, job_id, action)
    if result is None:
        raise HTTPException(404, "Import job not found")
    if action == "retry":
        request.app.imports.wake.set()
    return result


@data_router.get("/jobs/{project_id}/{job_id}")
async def job_status(request: Request, project_id: int, job_id: UUID):
    return await _job(request, project_id, job_id)


@data_router.get("/jobs/{project_id}")
async def list_jobs(request: Request, project_id: int):
    async with request.app.index.publication:
        return {"jobs": await request.app.imports.jobs.list_jobs(project_id)}


@data_router.post("/jobs/{project_id}/{job_id}/cancel")
async def cancel_job(request: Request, project_id: int, job_id: UUID):
    return await _job(request, project_id, job_id, "cancel")


@data_router.post("/jobs/{project_id}/{job_id}/retry")
async def retry_job(request: Request, project_id: int, job_id: UUID):
    return await _job(request, project_id, job_id, "retry")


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

    ids = {asset.asset_id for asset in files}
    if request.app.manual_imports.intersection(ids):
        raise HTTPException(409, "Manual import already in progress")
    request.app.manual_imports.update(ids)
    try:
        return await _process_files(request, project_id, process_request, files)
    finally:
        request.app.manual_imports.difference_update(ids)


async def _process_files(request, project_id, process_request, files):
    controller = ProcessController(project_id)
    records, manifests = [], {}
    totals = dict.fromkeys(ProcessingResult.model_fields, 0)
    for asset in files:
        current = load_job(asset)
        if current and current.active:
            raise HTTPException(409, "A background import is active for this file")
        try:
            chunks, manifest, result = await run_in_threadpool(controller.prepare_asset, asset, process_request)
        except OCRUnavailable as error:
            return error_response(ResponseSignal.OCR_UNAVAILABLE.value, 503, detail=str(error), asset_id=asset.asset_id)
        except (ValueError, OSError, RuntimeError):
            logger.exception("Failed to process asset %s", asset.asset_id)
            return error_response(ResponseSignal.FILE_PROCESS_FAILED.value, asset_id=asset.asset_id)
        records.extend(chunks)
        manifests[asset.asset_id] = manifest
        for key, count in result.model_dump().items():
            totals[key] += count
    try:
        await request.app.index.publish(
            project_id, records, manifests, reset=process_request.do_reset and not process_request.file_id,
        )
    except JobInterrupted:
        raise HTTPException(409, "A background import is active for this file") from None
    return {"signal": ResponseSignal.PROCESSING_SUCCESS.value, **totals}


async def _read_images(request, project_id, file_id):
    assets = await AssetModel.create_instance(request.app.db_client)
    asset = await assets.get_asset_record(project_id, file_id)
    if asset is None or Path(file_id).name != file_id:
        raise HTTPException(404, "Document not found")
    manifest = (asset.asset_config or {}).get("image_manifest", "")
    if not re.fullmatch(r"[a-f0-9]{64}\.json", manifest):
        raise HTTPException(404, "Process this PDF to extract its images")
    directory = image_directory(Path(ProcessController(project_id).project_path) / file_id)
    try:
        async with aiofiles.open(directory / manifest, encoding="utf-8") as stream:
            return directory, json.loads(await stream.read())
    except FileNotFoundError:
        raise HTTPException(404, "Image metadata unavailable") from None


@data_router.get("/images/{project_id}/{file_id}")
async def list_images(request: Request, project_id: int, file_id: str):
    """Return all placements and OCR evidence, including pages without text."""
    _, data = await _read_images(request, project_id, file_id)
    return data


@data_router.get("/images/{project_id}/{file_id}/{image_id}")
async def get_image(request: Request, project_id: int, file_id: str, image_id: str, preview: bool = True):
    directory, data = await _read_images(request, project_id, file_id)
    for page in data["pages"]:
        for image in page["images"]:
            if image["image_id"] == image_id:
                filename = image["preview" if preview else "file"]
                if re.fullmatch(r"[a-f0-9]{64}\.[a-z0-9]+", filename) and (directory / filename).is_file():
                    return FileResponse(directory / filename)
    raise HTTPException(404, "Image not found")
