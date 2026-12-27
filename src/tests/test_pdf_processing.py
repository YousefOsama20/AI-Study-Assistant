"""Run from src with python -m pytest. All test documents are synthetic."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pymupdf
import pytest
from fastapi.testclient import TestClient

from helpers.config import get_settings
from main import app
from models.AssetModel import AssetModel
from models.ChunkModel import ChunkModel
from models.ProjectModels import ProjectModel
from models.schemas.ExtractedTable import ExtractedTable, TableCell
from models.schemas.OCRBlock import OCRBlock
from models.schemas.OCRResult import OCRResult
from services.document_processing.parsers.PDFParser import load_pdf
from services.ocr.providers.TesseractProvider import TesseractProvider


@pytest.fixture(autouse=True)
def settings(monkeypatch, tmp_path):
    for key, value in {
        "APP_NAME": "Test", "APP_VERSION": "1", "AISTUDY_DATA_DIR": str(tmp_path),
        "FILE_MAX_SIZE": "10", "FILE_DEFAULT_CHUNK_SIZE": "512000",
        "FILE_UPLOAD_TYPES": '["application/pdf","text/plain"]',
        "GENERATION_BACKEND": "COHERE", "EMBEDDING_BACKEND": "COHERE", "COHERE_API_KEY": "",
        "VECTOR_DB_BACKEND": "QDRANT", "VECTOR_DB_PATH": "vectors",
        "POSTGRES_USERNAME": "test", "POSTGRES_PASSWORD": "test", "POSTGRES_HOST": "localhost",
        "POSTGRES_PORT": "5432", "POSTGRES_MAIN_DATABASE": "test",
        "OCR_ENABLED": "true", "OCR_PROVIDER": "tesseract", "OCR_DEFAULT_LANGUAGE": "en+ar",
    }.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def library(monkeypatch):
    assets, chunks = [], []

    async def create(asset):
        asset.asset_id = len(assets) + 1
        assets.append(asset)
        return asset

    async def insert(records, reset_project_id):
        chunks.extend(records)
        return len(records)

    monkeypatch.setattr(ProjectModel, "get_project_or_create_one", AsyncMock())
    monkeypatch.setattr(AssetModel, "create_asset", AsyncMock(side_effect=create))
    monkeypatch.setattr(AssetModel, "get_all_project_assets", AsyncMock(return_value=assets))
    monkeypatch.setattr(ChunkModel, "insert_many_chunks", AsyncMock(side_effect=insert))
    with TestClient(app) as client:
        yield client, assets, chunks


def pdf_bytes(native="", image="", pages=1, protected=False):
    with pymupdf.open() as pdf, pymupdf.open() as artwork:
        if image:
            banner = artwork.new_page(width=420, height=100)
            banner.insert_text((25, 60), image, fontsize=24)
            png = banner.get_pixmap(matrix=pymupdf.Matrix(3, 3)).tobytes("png")
        for _ in range(pages):
            page = pdf.new_page(width=420, height=230)
            if native:
                page.insert_text((25, 45), native, fontsize=20)
            if image:
                page.insert_image((0, 100, 420, 200), stream=png)
        if protected:
            return pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="fixture", owner_pw="owner")
        return pdf.tobytes()


def upload(client, content, name="sample.PDF", mime="application/pdf"):
    return client.post("/api/v1/data/upload/7", files={"file": (name, content, mime)})


@pytest.mark.parametrize("content,signal", [
    (b"", "file_empty"),
    (b"not a PDF", "file_type_mismatch"),
    (b"%PDF-1.7\ntruncated", "file_corrupted"),
    (pdf_bytes(protected=True), "file_password_protected"),
])
def test_invalid_upload_is_never_published(library, tmp_path, content, signal):
    client, assets, _ = library
    response = upload(client, content)
    assert response.status_code == 400
    assert response.json()["signal"] == signal
    assert not assets
    assert not list((tmp_path / "files" / "7").iterdir())


def test_native_pdf_and_txt_do_not_need_ocr(library, monkeypatch):
    client, assets, chunks = library
    monkeypatch.setenv("TESSERACT_CMD", "missing-test-engine.exe")
    assert upload(client, pdf_bytes(native="Text layer")).json()["asset_id"] == 1
    assert upload(client, b"Plain text", "notes.txt", "text/plain").json()["file_id"]
    result = client.post("/api/v1/data/process/7", json={}).json()
    assert result["processed_files"] == 2
    assert result["ocr_pages"] == 0
    assert [(c.chunk_text, c.chunk_asset_id) for c in chunks] == [("Text layer", 1), ("Plain text", 2)]
    assert chunks[0].chunk_metadata["page_number"] == 1
    assert chunks[0].chunk_metadata["page"] == 0


def test_ocr_unavailable_preserves_previous_chunks(library, monkeypatch):
    client, _, chunks = library
    monkeypatch.setenv("TESSERACT_CMD", "missing-test-engine.exe")
    assert upload(client, pdf_bytes(image="Scanned notes")).status_code == 200
    response = client.post("/api/v1/data/process/7", json={"do_reset": True})
    assert response.status_code == 503
    assert response.json()["signal"] == "ocr_unavailable"
    assert "TESSERACT_CMD" in response.json()["detail"]
    assert not chunks
    ChunkModel.insert_many_chunks.assert_not_awaited()


def test_each_page_reaches_ocr_and_coordinates_survive_json(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_MAX_OCR_PAGES", "1")
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")
    monkeypatch.setattr(TesseractProvider, "recognize", lambda *args: [
        OCRBlock("Example", [[10, 120], [90, 120], [90, 140], [10, 140]], 0.92, "line"),
    ])
    path = tmp_path / "multi.pdf"
    path.write_bytes(pdf_bytes(image="Example", pages=3))
    docs = load_pdf(str(path))
    assert [doc.page_content for doc in docs] == ["Example"] * 3
    assert [doc.metadata["page_number"] for doc in docs] == [1, 2, 3]
    metadata = json.loads(json.dumps(docs[-1].metadata))
    assert metadata["ocr_blocks"][0]["bounding_box"] == [10, 120, 90, 140]
    assert metadata["ocr_confidence"] == pytest.approx(0.92)
    assert metadata["ocr_status"] == "ok"


def test_evidence_models():
    assert OCRResult().metadata()["ocr_status"] == "disabled"
    cell = TableCell(row=0, column=0, value="Title", bounding_box=[10, 10, 90, 50])
    table = ExtractedTable(table_index=0, row_count=1, column_count=1, cells=[cell])
    assert json.loads(table.model_dump_json())["cells"][0]["bounding_box"] == [10, 10, 90, 50]


@pytest.fixture
def tesseract():
    try:
        TesseractProvider(get_settings()).check_installation()
    except RuntimeError as error:
        pytest.skip(str(error))


def test_real_tesseract_scan_and_mixed_pdf(library, tesseract):
    client, _, chunks = library
    for native in ("", "Course handout"):
        assert upload(client, pdf_bytes(native=native, image="The solar lab is in room 482.")).status_code == 200
    response = client.post("/api/v1/data/process/7", json={})
    assert response.json()["ocr_pages"] == 2
    assert len(chunks) == 2
    assert all("room 482" in chunk.chunk_text for chunk in chunks)
    assert chunks[1].chunk_text.count("Course handout") == 1


def test_arabic_scan(library, tesseract):
    font = Path("C:/Windows/Fonts/arial.ttf")
    if not font.is_file():
        pytest.skip("This fixture uses Windows Arial for Arabic shaping")
    client, _, chunks = library
    phrase = "مرحبا بالعالم"
    with pymupdf.open() as artwork, pymupdf.open() as pdf:
        banner = artwork.new_page(width=420, height=120)
        banner.insert_htmlbox(
            banner.rect, f'<div dir="rtl">{phrase}</div>',
            css="@font-face {font-family: Arial; src: url(arial.ttf);} "
                "* {font-family: Arial; font-size: 35pt; text-align: center;}",
            archive=pymupdf.Archive(str(font.parent)),
        )
        png = banner.get_pixmap(matrix=pymupdf.Matrix(3, 3)).tobytes("png")
        page = pdf.new_page(width=420, height=200)
        page.insert_image((0, 30, 420, 150), stream=png)
        assert upload(client, pdf.tobytes()).status_code == 200
    response = client.post("/api/v1/data/process/7", json={})
    assert response.json()["ocr_pages"] == 1
    assert chunks[0].chunk_text == phrase
