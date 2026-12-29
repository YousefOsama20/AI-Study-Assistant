"""Exercise offline library APIs without a provider or a development .env file."""

import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from helpers.config import get_settings
from main import app
from models.schemas.OCRBlock import OCRBlock
from services.document_processing.PDFImages import image_directory
from services.ocr.providers.TesseractProvider import TesseractProvider

PROJECTS = "/api/v1/projects"


@pytest.fixture
def offline(tmp_path, monkeypatch):
    monkeypatch.setenv("AISTUDY_PROFILE", "desktop")
    monkeypatch.delenv("AISTUDY_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "دراسة space"))
    for provider in ("GEMINI", "OPENAI", "COHERE"):
        monkeypatch.delenv(provider + "_API_KEY", raising=False)
    monkeypatch.setenv("OCR_PROVIDER", "tesseract")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")
    monkeypatch.setattr(TesseractProvider, "check_installation", lambda self: None)
    monkeypatch.setattr(TesseractProvider, "recognize", lambda *args: [
        OCRBlock("مختبر", [[2, 5], [62, 5], [62, 30], [2, 30]], 0.98, "line"),
    ])
    return get_settings().data_root


def pdf_bytes():
    with pymupdf.open() as pdf, pymupdf.open() as art:
        image = art.new_page(width=200, height=70)
        image.insert_text((15, 45), "figure")
        for label in ("Intro", "Chapter"):
            page = pdf.new_page(width=320, height=200)
            page.insert_text((15, 35), label)
            page.insert_image((5, 65, 205, 135), stream=image.get_pixmap().tobytes())
        return pdf.tobytes()


def upload(client, project_id, name, data, mime):
    response = client.post(f"/api/v1/data/upload/{project_id}?auto_process=true",
                           files={"file": (name, data, mime)})
    assert response.status_code == 202
    job = response.json()
    for _ in range(150):
        state = client.get(f"/api/v1/data/jobs/{project_id}/{job['job_id']}").json()
        if state["status"] == "awaiting_index":
            return job
        time.sleep(0.05)
    pytest.fail(str(state))


def test_desktop_offline_library(offline):
    assert offline.name == "AIStudyAssistant"
    with TestClient(app) as client:
        assert client.get(PROJECTS).status_code == 401
        token = app.state.launch_token
        client.headers["Authorization"] = "Bearer " + token
        ready = client.get("/api/v1/ready").json()
        assert ready["keyword_search"] and not ready["embeddings"] and not ready["generation"]
        assert client.post(PROJECTS, json={"name": " "}).status_code == 422
        first = client.post(PROJECTS, json={"name": "Math"}).json()["project_id"]
        second = client.post(PROJECTS, json={"name": "English"}).json()["project_id"]
        project = f"{PROJECTS}/{first}"
        other = f"{PROJECTS}/{second}"
        assert client.patch(project, json={"name": "علوم"}).json()["name"] == "علوم"
        pdf = pdf_bytes()
        job = upload(client, first, "كتاب.pdf", pdf, "application/pdf")
        upload(client, first, "second.txt", b"untouched text", "text/plain")
        doc = f"{project}/documents/{job['asset_id']}"
        page = client.get(doc + "/pages/2").json()
        assert "مختبر" in page["text"] and page["images"][0]["placement_id"] == "p2-i1"
        assert client.get(doc + "/pages/3").status_code == 404
        assert client.get(doc + "/pages/2/preview").content.startswith(b"\x89PNG")
        assert client.get(doc + "/original").content == pdf
        assert client.get(project + "/documents").json()["documents"][1]["image_count"] == 2
        assert client.get(doc.replace(project, other) + "/pages/1").status_code == 404
        assert client.delete(doc.replace(project, other)).status_code == 404
        assert client.post(other + "/search", json={"text": "مختبر"}).json()["results"] == []
        assert client.post(project + "/search", json={"text": '""'}).status_code == 422
        assert client.post(project + "/search", json={"text": 'intro OR "test"'}).json()["results"] == []
        image = f"/api/v1/data/images/{first}/{job['file_id']}/{page['images'][0]['image_id']}"
        assert client.get(image).status_code == 200

    original = offline / "documents" / str(first) / job["file_id"]
    assert original.exists() and image_directory(original).exists()
    with closing(sqlite3.connect(offline / "library.sqlite3")) as db:
        path = db.execute("SELECT json_extract(asset_config, '$.file_path') FROM assets WHERE asset_id=?",
                          (job["asset_id"],)).fetchone()[0]
        assert offline / path == original and not Path(path).is_absolute()
        assert db.execute("SELECT count(*) FROM images").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM placements").fetchone()[0] == 2

    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + token
        assert client.get(PROJECTS).status_code == 401
        client.headers["Authorization"] = "Bearer " + app.state.launch_token
        found = client.post(project + "/search", json={"text": "Chapter مختبر"}).json()["results"]
        assert len(found) == 1 and found[0]["page_number"] == 2 and found[0]["title"] == "كتاب.pdf"
        assert client.delete(doc).status_code == 204
        assert client.get(image).status_code == 404
        assert not original.exists() and not image_directory(original).exists()
        assert not client.post(project + "/search", json={"text": "مختبر"}).json()["results"]
        assert len(client.post(project + "/search", json={"text": "untouched"}).json()["results"]) == 1
        assert client.get(PROJECTS).json()["projects"][1]["document_count"] == 1
        with closing(sqlite3.connect(offline / "library.sqlite3")) as db:
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            for table in ("images", "placements", "pending_deletions"):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.skipif(os.name != "nt", reason="Requires the Windows .NET Framework compiler and DPAPI")
def test_dotnet_host(tmp_path):
    root = Path(__file__).resolve().parents[2]
    exe = tmp_path / "Smoke.exe"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler, "/nologo", "/r:System.Net.Http.dll", "/r:System.Web.Extensions.dll",
                    "/r:System.Security.dll", "/out:" + str(exe), root / "desktop/BackendClient.cs",
                    root / "desktop/tests/BackendSmoke.cs"], check=True)
    subprocess.run([exe, sys.executable, root / "src/desktop.py", tmp_path], check=True, timeout=210)
