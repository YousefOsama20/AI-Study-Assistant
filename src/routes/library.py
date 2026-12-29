"""Project-scoped library endpoints for the desktop client."""

import asyncio
import json
import re

import pymupdf
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, text

from models.db_schemes import Asset, DataChunk, Project
from services.DesktopLibrary import finish_deletions, original_path
from services.document_processing.Jobs import load_job
from services.document_processing.parsers.PDFParser import _pdf_lock

router = APIRouter(prefix="/api/v1/projects", tags=["Library"])


class ProjectName(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)


class KeywordQuery(BaseModel):
    text: str = Field(min_length=1, max_length=512)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


def project_info(project):
    return {"project_id": project.project_id, "name": project.project_name or f"Project {project.project_id}"}


def desktop(request):
    if not request.app.settings.desktop:
        raise HTTPException(409, "This operation requires the desktop library")


async def find_asset(session, project_id, asset_id):
    asset = await session.scalar(select(Asset).where(
        Asset.asset_project_id == project_id, Asset.asset_id == asset_id,
    ))
    if asset is None:
        raise HTTPException(404, "Document not found")
    return asset


@router.post("", status_code=201)
async def create_project(request: Request, body: ProjectName):
    async with request.app.db_client.begin() as session:
        # Existing imports can supply explicit IDs ahead of the PostgreSQL sequence.
        if not request.app.settings.desktop:
            await session.execute(text("LOCK TABLE projects IN SHARE ROW EXCLUSIVE MODE"))
        last_id = await session.scalar(select(func.max(Project.project_id)))
        if request.app.settings.desktop:
            retired = await session.scalar(text("SELECT max(project_id) FROM retired_projects"))
            last_id = max(last_id or 0, retired or 0)
        project = Project(project_name=body.name, project_id=max(last_id or 0, 0) + 1)
        session.add(project)
        return project_info(project)


@router.get("")
async def projects(request: Request):
    async with request.app.db_client() as session:
        rows = await session.execute(
            select(Project, func.count(Asset.asset_id)).outerjoin(Asset)
            .group_by(Project.project_id).order_by(Project.project_id.desc())
        )
        return {"projects": [dict(project_info(project), document_count=count) for project, count in rows]}


@router.patch("/{project_id}")
async def rename_project(request: Request, project_id: int, body: ProjectName):
    async with request.app.db_client.begin() as session:
        project = await session.get(Project, project_id)
        if not project:
            raise HTTPException(404, "Project not found")
        project.project_name = body.name
        return project_info(project)


@router.get("/{project_id}/documents")
async def documents(request: Request, project_id: int):
    async with request.app.index.publication, request.app.db_client() as session:
        if not await session.get(Project, project_id):
            raise HTTPException(404, "Project not found")
        assets = await session.scalars(select(Asset).where(
            Asset.asset_project_id == project_id).order_by(Asset.asset_id.desc()))
        items = []
        for asset in assets:
            config = asset.asset_config or {}
            items.append({
                "asset_id": asset.asset_id, "file_id": asset.asset_name, "size": asset.asset_size,
                "title": config.get("original_name") or asset.asset_name, "job": config.get("job"),
                "page_count": config.get("page_count"), "image_count": config.get("image_count"),
                "processed": bool(config.get("image_manifest")),
                "indexed": config.get("indexed"),
            })
        return {"documents": items, "requires_rebuild": request.app.index.requires_rebuild(project_id)}


@router.get("/{project_id}/documents/{asset_id}/original")
async def original(request: Request, project_id: int, asset_id: int):
    async with request.app.db_client() as session:
        asset = await find_asset(session, project_id, asset_id)
    path = original_path(request.app.settings, project_id, asset.asset_name)
    if not path.is_file():
        raise HTTPException(404, "Original file missing")
    return FileResponse(path, filename=(asset.asset_config or {}).get("original_name") or path.name)


@router.get("/{project_id}/documents/{asset_id}/pages/{page_number}")
async def page(request: Request, project_id: int, asset_id: int, page_number: int):
    desktop(request)
    args = {"asset": asset_id, "number": page_number}
    async with request.app.db_client() as session:
        await find_asset(session, project_id, asset_id)
        row = (await session.execute(text("""
            SELECT body,metadata FROM pages WHERE asset_id=:asset AND page_number=:number
        """), args)).first()
        if row is None:
            raise HTTPException(404, "Page unavailable")
        images = await session.execute(text("""
            SELECT p.evidence,i.file,i.preview FROM placements p JOIN images i USING(asset_id,image_id)
            WHERE p.asset_id=:asset AND p.page_number=:number ORDER BY p.rowid
        """), args)
        edits = dict((await session.execute(text("""
            SELECT placement_id, corrected FROM equation_corrections
            WHERE asset_id=:asset AND page_number=:number
        """), args)).all())
        return {**json.loads(row.metadata), "corrections": edits, "text": row.body, "images": [
            dict(json.loads(item.evidence), file=item.file, preview=item.preview) for item in images
        ]}


class EquationEdit(BaseModel):
    placement_id: str = Field(default="", max_length=128)
    corrected: str = Field(max_length=4096)


@router.post("/{project_id}/documents/{asset_id}/pages/{page_number}/equation")
async def edit_equation(request: Request, project_id: int, asset_id: int, page_number: int, body: EquationEdit):
    desktop(request)
    params = dict(asset=asset_id, number=page_number, key=body.placement_id, value=body.corrected.strip())
    async with request.app.db_client.begin() as session:
        await find_asset(session, project_id, asset_id)
        row = (await session.execute(text("""
            SELECT body, metadata FROM pages WHERE asset_id=:asset AND page_number=:number
        """), params)).first()
        if not row or (body.placement_id and not await session.scalar(text("""
            SELECT 1 FROM placements WHERE asset_id=:asset AND page_number=:number AND placement_id=:key
        """), params)):
            raise HTTPException(404, "Source unavailable")
        metadata = json.loads(row.metadata)
        raw = metadata.setdefault("raw_page_text", row.body)
        await session.execute(text("""DELETE FROM equation_corrections
            WHERE asset_id=:asset AND page_number=:number AND placement_id=:key"""), params)
        if params["value"]:
            await session.execute(text("INSERT INTO equation_corrections VALUES (:asset,:number,:key,:value)"), params)
        edits = await session.scalars(text("""SELECT corrected FROM equation_corrections
            WHERE asset_id=:asset AND page_number=:number ORDER BY placement_id"""), params)
        params.update(body="\n".join([raw, *edits]), metadata=json.dumps(metadata, ensure_ascii=False))
        await session.execute(text("""UPDATE pages SET body=:body, metadata=:metadata
            WHERE asset_id=:asset AND page_number=:number"""), params)
        return {"text": params["body"]}


def render_preview(path, number, thumbnail=False):
    with _pdf_lock, pymupdf.open(path) as pdf:
        if not 1 <= number <= len(pdf):
            raise HTTPException(404, "Page not found")
        page = pdf[number - 1]
        scale = min(2.0, (240 if thumbnail else 1800) / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")


@router.get("/{project_id}/documents/{asset_id}/pages/{page_number}/preview")
async def preview(request: Request, project_id: int, asset_id: int, page_number: int, thumbnail: bool = False):
    async with request.app.db_client() as session:
        asset = await find_asset(session, project_id, asset_id)
    path = original_path(request.app.settings, project_id, asset.asset_name)
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise HTTPException(404, "PDF preview unavailable")
    png = await asyncio.to_thread(render_preview, path, page_number, thumbnail)
    return Response(png, media_type="image/png")


@router.post("/{project_id}/search")
async def keyword_search(request: Request, project_id: int, body: KeywordQuery):
    desktop(request)
    # Only allow literal terms. FTS operators and punctuation are user text.
    terms = re.findall(r"[^\W_]+", body.text)
    if not terms:
        raise HTTPException(422, "Enter a word to search for")
    query = " AND ".join(f'"{term}"' for term in terms)
    async with request.app.db_client() as session:
        if not await session.get(Project, project_id):
            raise HTTPException(404, "Project not found")
        rows = await session.execute(text("""
            SELECT a.asset_id, a.asset_name AS file_id, p.page_number,
                   coalesce(json_extract(a.asset_config,'$.original_name'), a.asset_name) AS title,
                   snippet(page_search,0,'','', ' … ',32) AS excerpt
              FROM page_search JOIN pages p ON page_search.rowid=p.page_id
              JOIN assets a ON a.asset_id=p.asset_id
             WHERE page_search MATCH :query AND a.asset_project_id=:project
             ORDER BY rank, p.page_id LIMIT :limit OFFSET :offset
        """), {"project": project_id, "query": query, "limit": body.limit, "offset": body.offset})
        return {"results": [dict(row) for row in rows.mappings()]}


@router.delete("/{project_id}/documents/{asset_id}", status_code=204)
async def remove_one(request: Request, project_id: int, asset_id: int):
    return await remove_document(request, project_id, asset_id)


@router.delete("/{project_id}", status_code=204)
async def remove_project(request: Request, project_id: int):
    return await remove_document(request, project_id)


async def remove_document(request: Request, project_id: int, asset_id: int | None = None):
    desktop(request)
    app = request.app
    async with app.index.lock:
        async with app.db_client.begin() as session:
            if asset_id is None:
                if not await session.get(Project, project_id):
                    raise HTTPException(404, "Project not found")
                assets = list(await session.scalars(select(Asset).where(Asset.asset_project_id == project_id)))
            else:
                assets = [await find_asset(session, project_id, asset_id)]
            for asset in assets:
                job = load_job(asset)
                if (job and job.active) or app.imports.running_asset == asset.asset_id or asset.asset_id in app.manual_imports:
                    raise HTTPException(409, "Cancel active imports and wait for processing to stop before deleting.")
                await session.execute(text("INSERT INTO pending_deletions VALUES (:project, :file)"),
                                      {"project": project_id, "file": asset.asset_name})
                await session.execute(delete(DataChunk).where(DataChunk.chunk_asset_id == asset.asset_id))
                await session.delete(asset)
            if asset_id is None:
                await session.flush()
                await session.execute(text("INSERT INTO retired_projects VALUES (:id)"), {"id": project_id})
                await session.execute(text("INSERT INTO pending_deletions VALUES (:id, '')"), {"id": project_id})
                await session.execute(delete(Project).where(Project.project_id == project_id))
        app.index.clean.discard(project_id)
        if not await finish_deletions(app):
            return Response(status_code=202)
    return Response(status_code=204)


@router.post("/cleanup/retry")
async def retry_cleanup(request: Request):
    desktop(request)
    async with request.app.index.lock:
        if not await finish_deletions(request.app):
            raise HTTPException(409, "Cleanup pending. Close open files and retry.")
    return {"complete": True}
