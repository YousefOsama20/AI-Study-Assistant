"""Opt-in integration checks against a disposable PostgreSQL DB and local Qdrant."""

import os
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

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
pytestmark = pytest.mark.skipif(os.getenv("RUN_IMPORT_DB_TESTS") != "1",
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


@pytest.fixture
def library(tmp_path, monkeypatch):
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

    with TestClient(app) as client:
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

    with TestClient(app) as client:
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
            ids = {str(row[0]) for row in library.execute("SELECT chunk_uuid FROM chunks")}
            assert len(ids) == 52 + state["result"]["inserted_chunks"]
            assert previous is None or previous == ids
            previous = ids
            points, _ = app.vectordb_client.client.scroll("collection_51", limit=200)
            assert {str(point.id) for point in points} == ids
            assert search(client, "FIRST")["page_number"] == 1
            assert search(client, "SECOND")["title"] == "other.pdf"


def test_offline_cancel_failure_and_retry(library, monkeypatch):
    pdf = make_pdf(["FIRST", "LAST"])
    with TestClient(app) as client:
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
    with TestClient(app) as client:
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
    with TestClient(app) as client:
        job = upload(client, make_pdf(["FIRST", "LAST"]))
        wait_for(client, job)
        original = {str(row[0]) for row in library.execute("SELECT chunk_uuid FROM chunks")}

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

    with TestClient(app) as client:
        assert search(client, "FIRST")["title"] == "notes.pdf"
        points, _ = app.vectordb_client.client.scroll("collection_51")
        assert {str(point.id) for point in points} == original
