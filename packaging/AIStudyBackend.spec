# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files, copy_metadata

src = Path(SPECPATH).parent / "src"
migrations = "models/db_schemes/minirag/alembic"
templates = "stores/llm/templates/locales"
datas = []
for directory in (migrations, templates):
    for path in (src / directory).rglob("*.py"):
        datas.append((str(path), path.parent.relative_to(src).as_posix()))
for distribution in ("alembic", "fastapi", "langchain-core", "langchain-text-splitters",
                     "qdrant-client", "cohere", "openai", "google-genai", "uvicorn",
                     "pydantic", "langsmith", "python-multipart", "sqlalchemy"):
    datas += copy_metadata(distribution)

hidden = ["sqlalchemy.dialects.sqlite.aiosqlite", "sqlalchemy.dialects.sqlite.pysqlite",
          "aiosqlite", "uvicorn.logging", "uvicorn.loops.asyncio", "uvicorn.loops.auto",
          "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.http.auto",
          "uvicorn.lifespan.on", "multipart.multipart", "python_multipart.multipart",
          "stores.llm.templates.locales.ar.rag", "stores.llm.templates.locales.en.rag"]
for module in ("cohere", "langchain_core", "qdrant_client.local"):
    hidden += collect_submodules(module, filter=lambda name: ".tests" not in name)
for module in ("langchain_core", "langchain_text_splitters", "qdrant_client", "google.genai"):
    datas += collect_data_files(module)

a = Analysis([str(src / "desktop.py")], pathex=[str(src)], binaries=[], datas=datas,
             hiddenimports=hidden, excludes=[
                 "paddle", "paddlex", "paddleocr", "torch", "tensorflow", "transformers",
                 "langchain_community", "langchain_classic", "langchain", "langgraph",
                 "matplotlib", "pandas", "scipy", "sklearn", "IPython", "jupyter", "notebook",
                 "pytest", "tkinter", "PySide6", "PyQt5", "sphinx", "pypdfium2",
                 "asyncpg", "psycopg", "psycopg2", "watchfiles", "celery", "redis",
                 "pymupdf_layout", "cv2.gapi.wip.draw", "setuptools.tests"
             ], noarchive=False)
# This app uses static images, never video. The optional FFmpeg plugins may
# come from other OpenCV distributions in a shared Conda environment.
a.binaries = [entry for entry in a.binaries if "opencv_videoio_ffmpeg" not in entry[0].lower()]
pyz = PYZ(a.pure)
# The parent redirects stdin/stdout for lifecycle and readiness. A windowed
# bootloader removes these streams, so the C# host hides the console instead.
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="AIStudyBackend",
          console=True, upx=False, strip=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="AIStudyBackend")
