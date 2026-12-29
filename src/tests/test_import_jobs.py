"""SQLite and opt-in PostgreSQL integration checks against disposable libraries."""

import os
import sqlite3
from contextlib import closing, contextmanager
import threading
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import pymupdf
import pytest
from fastapi.testclient import TestClient

from helpers.config import get_settings
from main import app
from models.ChunkModel import ChunkModel
from models.schemas.OCRBlock import OCRBlock
from services.document_processing.parsers import PDFParser
from services.ocr.providers.TesseractProvider import TesseractProvider
from stores.llm.LLMProviderFactory import LLMProviderFactory

DATA = "/api/v1/data"
INDEX = "/api/v1/nlp/index"
requires_postgres = pytest.mark.skipif(os.getenv("RUN_IMPORT_DB_TESTS") != "1",
                                reason="Requires a local PostgreSQL user with CREATEDB")


class TestProvider:
    embedding_size = 4
    enums = SimpleNamespace(SYSTEM=SimpleNamespace(value="system"))

    def set_generation_model(self, *args):
        pass

    def set_embedding_model(self, *args):
        pass

    def embed_text(self, text, document_type):
        for i, term in enumerate(("FIRST", "LAST", "SECOND", "")):
            if term in text:
                return [float(i == j) for j in range(self.embedding_size)]

    def process_text(self, text):
        return text

    def construct_prompt(self, prompt, role):
        return {"role": role, "content": prompt}

    def generate_text(self, prompt, chat_history):
        return "LAST [1] [99]"


@contextmanager
def library_client():
    with TestClient(app) as client:
        if app.settings.desktop:
            client.headers["Authorization"] = "Bearer " + app.state.launch_token
        yield client


@pytest.fixture(params=["desktop", pytest.param("postgres", marks=requires_postgres)])
def library(tmp_path, monkeypatch, request):
    monkeypatch.setenv("AISTUDY_PROFILE", request.param)
    import psycopg
    from alembic import command
    from alembic.config import Config
    from psycopg import sql

    name = "test_import_" + uuid4().hex
    monkeypatch.setenv("AISTUDY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VECTOR_DB_PATH", "vectors")
    monkeypatch.setenv("VECTOR_DB_BACKEND", "QDRANT")
    monkeypatch.setenv("OCR_ENABLED", "true")
    monkeypatch.setenv("OCR_PROVIDER", "tesseract")
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    monkeypatch.setenv("IMAGE_PREPROCESSING_ENABLED", "false")
    monkeypatch.setenv("POSTGRES_MAIN_DATABASE", name)
    monkeypatch.setattr(LLMProviderFactory, "create", lambda self, provider: TestProvider())
    monkeypatch.setattr(TesseractProvider, "check_installation", lambda self: None)
    monkeypatch.setattr(TesseractProvider, "recognize", lambda *args: [
        OCRBlock("FIGURE", [[2, 5], [62, 5], [62, 30], [2, 30]], 0.98, "line"),
    ])
    if request.param == "desktop":
        with closing(sqlite3.connect(tmp_path / "library.sqlite3")) as db:
            yield db
        return
    url = get_settings().database_url("postgresql").set(database="postgres")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            command.upgrade(Config("models/db_schemes/minirag/alembic.ini.example"), "head")
            with psycopg.connect(url.set(database=name).render_as_string(hide_password=False),
                                 autocommit=True) as db:
                yield db
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def make_pdf(pages):
    with pymupdf.open() as pdf, pymupdf.open() as art:
        figure = art.new_page(width=200, height=70)
        figure.insert_text((10, 25), "FIGURE", fontsize=18)
        png = figure.get_pixmap().tobytes()
        for text in pages:
            page = pdf.new_page(width=320, height=200)
            page.insert_text((15, 35), text)
            page.insert_image((5, 65, 205, 135), stream=png)
        return pdf.tobytes()


def upload(client, pdf, name="notes.pdf"):
    response = client.post(f"{DATA}/upload/51?auto_process=true",
                           files={"file": (name, pdf, "application/pdf")})
    assert response.status_code == 202, response.text
    return response.json()


def status_url(job):
    return f"{DATA}/jobs/51/{job['job_id']}"


def wait_for(client, job, expected="indexed"):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        response = client.get(status_url(job))
        response.raise_for_status()
        state = response.json()
        if state["status"] not in ("processing", "queued", "indexing"):
            assert state["status"] == expected, state
            return state
        time.sleep(0.06)
    pytest.fail(f"Timed out waiting for import {state}")


def search(client, term):
    response = client.post(f"{INDEX}/search/51", json={"text": term, "limit": 1})
    response.raise_for_status()
    return response.json()["results"][0]


def test_long_import_restart_and_replacement(library, monkeypatch):
    long_pdf = make_pdf(["FIRST", *[f"Page {i}" for i in range(2, 52)], "LAST"])
    second_pdf = make_pdf(["SECOND", "Middle", "End", "Appendix"])
    calls = []
    started, release = threading.Event(), threading.Event()
    parse = PDFParser._parse_page

    def gated(page, number, *args):
        calls.append(number)
        if number == 2:
            started.set()
            assert release.wait(20)
        return parse(page, number, *args)

    with library_client() as client:
        first = upload(client, long_pdf)
        state = wait_for(client, first)
        assert state["completed_pages"] == state["total_pages"] == state["result"]["ocr_pages"] == 52
        assert state["embedded_chunks"] == state["result"]["inserted_chunks"] > 50
        assert search(client, "FIRST")["page_number"] == 1
        assert search(client, "LAST")["page_number"] == 52
        answer = client.post(f"{INDEX}/answer/51", json={"text": "LAST", "limit": 1}).json()
        assert answer["answer"] == "LAST [1]"
        assert answer["citations"] == answer["sources"]
        source = answer["citations"][0]
        assert source["page_number"] == 52 and source["title"] == "notes.pdf"
        assert "LAST" in source["excerpt"] and source["image_ids"]

        monkeypatch.setattr(PDFParser, "_parse_page", gated)
        second = upload(client, second_pdf, "other.pdf")
        try:
            assert started.wait(15)
            assert client.get(status_url(second)).json()["completed_pages"] == 1
            client.portal.call(app.imports.stop)
        finally:
            release.set()

    with library_client() as client:
        state = wait_for(client, second)
        assert state["attempts"] == 2
        jobs = client.get(f"{DATA}/jobs/51").json()["jobs"]
        assert [job["job_id"] for job in jobs] == [second["job_id"], first["job_id"]]
        assert calls == [1, 2, 3, 4]
        assert search(client, "SECOND")["title"] == "other.pdf"
        assert search(client, "LAST")["page_number"] == 52
        previous = None
        for _ in range(2):
            job = client.post(f"{DATA}/jobs/51", json={
                "file_id": second["file_id"], "chunk_size": 8, "overlap_size": 0,
            }).json()
            state = wait_for(client, job)
            ids = {str(UUID(str(row[0]))) for row in library.execute("SELECT chunk_uuid FROM chunks")}
            assert len(ids) == 52 + state["result"]["inserted_chunks"]
            assert previous is None or previous == ids
            previous = ids
            points, _ = app.vectordb_client.client.scroll("collection_51", limit=200)
            assert {str(point.id) for point in points} == ids
            assert search(client, "FIRST")["page_number"] == 1
            assert search(client, "SECOND")["title"] == "other.pdf"


def test_offline_cancel_failure_and_retry(library, monkeypatch):
    pdf = make_pdf(["FIRST", "LAST"])
    with library_client() as client:
        provider = app.embedding_client
        app.embedding_client = None
        job = upload(client, pdf)
        state = wait_for(client, job, "awaiting_index")
        assert state["error"] == "embedding_provider_missing"
        assert client.get(status_url(job).replace("/51/", "/52/")).status_code == 404
        pages = client.get(f"{DATA}/images/51/{job['file_id']}").json()["pages"]
        assert "FIGURE" in pages[0]["text"]
        calls = []
        started, release = threading.Event(), threading.Event()
        parse = PDFParser._parse_page

        def gated(page, number, *args):
            calls.append(number)
            if number == 1:
                started.set()
                assert release.wait(15)
            if number == 2 and calls.count(2) == 1:
                raise ValueError("Synthetic page error")
            return parse(page, number, *args)

        monkeypatch.setattr(PDFParser, "_parse_page", gated)
        app.embedding_client = provider
        client.post(status_url(job) + "/retry").raise_for_status()
        assert wait_for(client, job)["attempts"] == 2
        assert not calls

        retry = client.post(f"{DATA}/jobs/51", json={"file_id": job["file_id"]}).json()
        try:
            assert started.wait(10)
            assert client.post(status_url(retry) + "/cancel").json()["status"] == "cancelled"
        finally:
            release.set()
        client.post(status_url(retry) + "/retry").raise_for_status()
        assert wait_for(client, retry, "failed")["error"] == "processing_failed"
        assert search(client, "LAST")["page_number"] == 2
        client.post(status_url(retry) + "/retry").raise_for_status()
        assert wait_for(client, retry)["attempts"] == 3
        assert calls == [1, 2, 2]
        assert library.execute("SELECT count(*) FROM chunks").fetchone()[0] == 2


def test_another_upload_during_ocr(library, monkeypatch):
    pdf = make_pdf(["FIRST"])
    started, release = threading.Event(), threading.Event()

    def slow_ocr(*args):
        started.set()
        assert release.wait(15)
        return [OCRBlock("FIGURE", [[2, 5], [62, 5], [62, 30], [2, 30]], 0.35, "line")]

    monkeypatch.setattr(TesseractProvider, "recognize", slow_ocr)
    with library_client() as client:
        first = upload(client, pdf)
        try:
            assert started.wait(10)
            second = upload(client, pdf, "queued.pdf")
            assert client.get(status_url(second)).json()["status"] == "queued"
            assert client.post(status_url(second) + "/cancel").json()["status"] == "cancelled"
            manual = client.post(f"{DATA}/process/51", json={"file_id": first["file_id"]})
            assert manual.status_code == 409
        finally:
            release.set()
        assert wait_for(client, first, "review_needed")["result"]["review_pages"] == 1
        assert wait_for(client, second, "cancelled")["attempts"] == 0
        assert search(client, "FIRST")["file_id"] == first["file_id"]


def test_reconcile_uncommitted_and_legacy_points(library, monkeypatch):
    with library_client() as client:
        job = upload(client, make_pdf(["FIRST", "LAST"]))
        wait_for(client, job)
        original = {str(UUID(str(row[0]))) for row in library.execute("SELECT chunk_uuid FROM chunks")}

        async def fail_commit(*args, **kwargs):
            raise RuntimeError("Simulated interruption between Qdrant and SQL")

        monkeypatch.setattr(ChunkModel, "insert_many_chunks", fail_commit)
        replacement = client.post(f"{DATA}/jobs/51", json={
            "file_id": job["file_id"], "chunk_size": 8, "overlap_size": 0,
        }).json()
        wait_for(client, replacement, "failed")
        assert search(client, "LAST")["page_number"] == 2
        store = app.vectordb_client
        points, _ = store.client.scroll("collection_51", with_vectors=True)
        assert {str(point.id) for point in points} == original

        # Simulate a collection written before UUID point IDs were introduced.
        first = next(point for point in points if "FIRST" in point.payload["text"])
        store.delete_points("collection_51", [first.id])
        assert store.insert_one("collection_51", first.payload["text"], first.vector,
                                {"source": "files/51/" + job["file_id"], "page": 0}, 1)

    with library_client() as client:
        assert search(client, "FIRST")["title"] == "notes.pdf"
        points, _ = app.vectordb_client.client.scroll("collection_51")
        assert {str(point.id) for point in points} == original

@pytest.mark.parametrize("library", ["desktop"], indirect=True)
def test_rebuild_offline_then_delete_one_indexed_asset(library):
    with library_client() as client:
        provider = app.embedding_client
        app.embedding_client = None
        first = upload(client, make_pdf(["FIRST", "LAST"]))
        wait_for(client, first, "awaiting_index")
        second = upload(client, make_pdf(["SECOND"]), "other.pdf")
        wait_for(client, second, "awaiting_index")
        app.embedding_client = provider
        client.post(f"{INDEX}/push/51", json={}).raise_for_status()
        assert wait_for(client, first)["embedded_chunks"] == 2
        assert search(client, "FIRST")["title"] == "notes.pdf"
        result = client.delete(f"/api/v1/projects/51/documents/{first['asset_id']}")
        assert result.status_code == 204
        assert search(client, "SECOND")["title"] == "other.pdf"
        points, _ = app.vectordb_client.client.scroll("collection_51")
        assert len(points) == 1 and points[0].payload["metadata"]["asset_id"] == second["asset_id"]


@pytest.mark.parametrize("library", ["postgres"], indirect=True)
@requires_postgres
def test_migrate_postgres_with_images_and_vectors(library, tmp_path, monkeypatch):
    from migrate_library import migrate

    with library_client() as client:
        job = upload(client, make_pdf(["FIRST", "LAST"]))
        wait_for(client, job)
        client.patch("/api/v1/projects/51", json={"name": "Science"}).raise_for_status()
    old = get_settings()
    root = tmp_path / "new library"
    with pytest.raises(FileNotFoundError):
        migrate(old, tmp_path / "missing", root)
    assert not root.exists()
    counts = migrate(old, old.documents, root, rebuild=True)
    assert counts == {"projects": 1, "assets": 1, "pages": 2, "chunks": 2}
    with pytest.raises(ValueError):
        migrate(old, old.documents, root)
    assert library.execute("SELECT count(*) FROM chunks").fetchone()[0] == 2
    assert (old.documents / "51" / job["file_id"]).is_file()

    monkeypatch.setenv("AISTUDY_PROFILE", "desktop")
    monkeypatch.setenv("AISTUDY_DATA_DIR", str(root))
    with library_client() as client:
        assert client.get("/api/v1/projects").json()["projects"][0]["name"] == "Science"
        hit = search(client, "LAST")
        assert hit["file_id"] == job["file_id"] and hit["page_number"] == 2
        results = client.post("/api/v1/projects/51/search", json={"text": "FIGURE"}).json()["results"]
        assert len(results) == 2 and results[0]["asset_id"] == job["asset_id"]
        image = client.get(f"{DATA}/images/51/{job['file_id']}/{hit['image_ids'][0]}")
        assert image.content.startswith(b"\x89PNG")


def test_embedding_model_change_requires_rebuild(library, monkeypatch):
    with library_client() as client:
        job = upload(client, make_pdf(["FIRST"]))
        wait_for(client, job)
        assert search(client, "FIRST")["title"] == "notes.pdf"
    monkeypatch.setenv("EMBEDDING_BACKEND", "OPENROUTER")
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "openai/text-embedding-3-small")
    with library_client() as client:
        path = "/api/v1/projects/51/documents"
        assert client.get(path).json()["requires_rebuild"]
        assert client.post(f"{INDEX}/search/51", json={"text": "FIRST"}).status_code == 409
        assert client.post(f"{INDEX}/push/51", json={}).status_code == 409
        other = upload(client, make_pdf(["SECOND"]), "other.pdf")
        wait_for(client, other, "awaiting_index")
        client.post(f"{INDEX}/push/51", json={"do_reset": 1}).raise_for_status()
        assert not client.get(path).json()["requires_rebuild"]
        assert search(client, "SECOND")["title"] == "other.pdf"
    with library_client() as client:
        assert search(client, "FIRST")["title"] == "notes.pdf"
        monkeypatch.setattr(app.settings, "EMBEDDING_MODEL_ID", "other/model")
        assert client.post(f"{INDEX}/answer/51", json={"text": "FIRST"}).status_code == 409


def test_openrouter_requires_explicit_rebuild_for_legacy_index(library, monkeypatch):
    with library_client() as client:
        store = app.vectordb_client
        store.create_collection("collection_51", app.embedding_client.embedding_size)
        assert not app.index.requires_rebuild(51)
        monkeypatch.setattr(app.settings, "EMBEDDING_BACKEND", "OPENROUTER")
        assert app.index.requires_rebuild(51)
        assert client.post(f"{INDEX}/search/51", json={"text": "FIRST"}).status_code == 409
