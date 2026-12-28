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
from services.document_processing.Jobs import JobStore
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
    monkeypatch.setattr(JobStore, "next_job", AsyncMock(return_value=None))
    assets, chunks = [], []

    async def create(asset):
        asset.asset_id = len(assets) + 1
        assets.append(asset)
        return asset

    async def insert(records, reset_project_id, image_manifests):
        for asset in assets:
            if asset.asset_id in image_manifests:
                asset.asset_config["image_manifest"] = image_manifests[asset.asset_id]
        chunks.extend(records)
        return len(records)

    async def lookup(project_id, filename):
        return next((a for a in assets if a.asset_project_id == project_id and a.asset_name == filename), None)

    monkeypatch.setattr(AssetModel, "get_asset_record", AsyncMock(side_effect=lookup))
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
        OCRBlock("Example", [[10, 20], [90, 20], [90, 40], [10, 40]], 0.92, "line"),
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


def test_placements_reuse_ocr_and_survive_api_round_trip(library, monkeypatch, tmp_path):
    client, _, chunks = library
    calls = []
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")

    def recognize(self, pixels, language):
        calls.append(pixels.shape)
        return [OCRBlock("IMAGE", [[2, 5], [62, 5], [62, 30], [2, 30]], 0.92, "line")]

    monkeypatch.setattr(TesseractProvider, "recognize", recognize)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=300, height=300)
        pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 100, 50), False)
        pix.clear_with(200)
        page.insert_text((10, 30), "Before")
        xref = page.insert_image((10, 50, 110, 100), pixmap=pix)
        page.insert_text((10, 150), "Between")
        page.insert_image((10, 180, 110, 230), xref=xref)
        file_id = upload(client, pdf.tobytes()).json()["file_id"]

    result = client.post("/api/v1/data/process/7", json={"file_id": file_id}).json()
    assert result["image_count"] == 2 and result["unique_images"] == 1
    assert calls == [(50, 100, 3)]
    assert chunks[0].chunk_text == "Before\nIMAGE\nBetween\nIMAGE"
    assert chunks[0].chunk_metadata["placement_ids"] == ["p1-i1", "p1-i2"]
    url = f"/api/v1/data/images/7/{file_id}"
    page = client.get(url).json()["pages"][0]
    first, second = page["images"]
    assert first["image_id"] == second["image_id"]
    assert first["raw_text"] == second["raw_text"] == "IMAGE"
    assert [word["bounding_box"][1] for word in page["ocr_blocks"]] == [55, 185]
    assert len(list(tmp_path.rglob(first["file"]))) == 1
    response = client.get(f"{url}/{first['image_id']}")
    assert response.content == next(tmp_path.rglob(first["file"])).read_bytes()
    assert client.get(f"/api/v1/data/images/8/{file_id}").status_code == 404
    assert client.get(f"{url}/unknown").status_code == 404


def test_inline_and_transparent_images_without_text(library, monkeypatch):
    client, _, chunks = library
    monkeypatch.setattr(TesseractProvider, "recognize", lambda *args: [])
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=300, height=300)
        page.insert_text((10, 30), "Placeholder")
        inline = b"q 50 0 0 50 50 150 cm BI /W 2 /H 2 /CS /RGB /BPC 8 ID "
        pdf.update_stream(page.get_contents()[0], inline + b"\xff\x00\x00" * 4 + b" EI Q")
        alpha = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 40, 40), True)
        alpha.clear_with(120)
        alpha.set_alpha(bytes([127]) * 1600)
        page.insert_image((10, 10, 50, 50), pixmap=alpha)
        pdf.new_page(width=100, height=100)
        file_id = upload(client, pdf.tobytes()).json()["file_id"]
    result = client.post("/api/v1/data/process/7", json={}).json()
    assert result["image_count"] == 2
    assert result["inserted_chunks"] == 0 and not chunks
    url = f"/api/v1/data/images/7/{file_id}"
    page, blank = client.get(url).json()["pages"]
    assert blank["images"] == []
    inline, transparent = page["images"]
    assert inline["source"] == "inline" and inline["ocr_status"] == "empty"
    response = client.get(f"{url}/{transparent['image_id']}")
    assert pymupdf.Pixmap(response.content).alpha
    original = client.get(f"{url}/{transparent['image_id']}?preview=false")
    assert original.content != response.content


def test_rotated_scan_maps_to_unrotated_coordinates(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")
    monkeypatch.setattr(TesseractProvider, "recognize", lambda *args: [
        OCRBlock("Label", [[10, 30], [60, 30], [60, 50], [10, 50]], 0.45, "line")
    ])
    path = tmp_path / "rotated.pdf"
    with pymupdf.open(stream=pdf_bytes(image="Label"), filetype="pdf") as pdf:
        pdf[0].set_rotation(90)
        pdf.save(path)
    doc = load_pdf(str(path))[0]
    assert doc.metadata["ocr_blocks"][0]["bounding_box"] == [30, 140, 50, 190]
    assert doc.metadata["images"][0]["needs_ocr_review"]


def test_native_layer_suppresses_only_overlapping_words(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")
    monkeypatch.setattr(TesseractProvider, "recognize", lambda *args: [
        OCRBlock("Room", [[20, 30], [70, 30], [70, 50], [20, 50]], 0.95, "line"),
        OCRBlock("Room", [[20, 65], [70, 65], [70, 85], [20, 85]], 0.95, "line"),
    ])
    path = tmp_path / "layered.pdf"
    with pymupdf.open(stream=pdf_bytes(image="Room"), filetype="pdf") as pdf:
        pdf[0].insert_text((20, 148), "Room!", fontsize=20, render_mode=3)
        pdf.save(path)
    doc = load_pdf(str(path))[0]
    assert doc.page_content == "Room!\nRoom"
    assert doc.metadata["images"][0]["raw_text"] == "Room\nRoom"


def test_tiled_scan_links_a_crossing_word_to_both_images(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")
    calls = []

    def recognize(self, pixels, language):
        calls.append(pixels.shape)
        return [OCRBlock("Across", [[60, 10], [140, 10], [140, 30], [60, 30]], 0.91, "line")]

    monkeypatch.setattr(TesseractProvider, "recognize", recognize)
    path = tmp_path / "tiles.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=100)
        pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 100, 100), False)
        for x in (0, 100):
            pix.clear_with(x + 100)
            page.insert_image((x, 0, x + 100, 100), pixmap=pix)
        pdf.save(path)
    doc = load_pdf(str(path))[0]
    assert calls == [(100, 200, 3)]
    assert doc.page_content == "Across"
    assert doc.metadata["ocr_blocks"][0]["placement_ids"] == ["p1-i1", "p1-i2"]


def test_rendered_fallback_and_disabled_ocr(tmp_path, monkeypatch):
    monkeypatch.setenv("OCR_ENABLED", "false")
    monkeypatch.setattr(pymupdf.Document, "extract_image", lambda *args: None)
    path = tmp_path / "fallback.pdf"
    path.write_bytes(pdf_bytes(native="Keep this", image="Figure"))
    doc = load_pdf(str(path))[0]
    placement = doc.metadata["images"][0]
    assert placement["source"] == "crop"
    assert placement["ocr_status"] == "disabled"
    assert doc.page_content.strip() == "Keep this"
    assert next(tmp_path.rglob(placement["file"])).read_bytes().startswith(b"\x89PNG")
