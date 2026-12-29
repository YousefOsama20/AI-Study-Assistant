"""Exercise extracted Windows release files, with no developer runtime on PATH."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import urllib.request
from uuid import uuid4

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "desktop/tests/bin/Release/AIStudyAssistant.Tests.exe"


def isolated_env(library):
    allowed = {"WINDIR", "SYSTEMROOT", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
               "APPDATA", "PROGRAMDATA", "COMSPEC", "PROCESSOR_ARCHITECTURE",
               "NUMBER_OF_PROCESSORS", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES",
               "PROGRAMFILES(X86)", "USERNAME", "USERDOMAIN", "ALLUSERSPROFILE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    windows = os.environ["WINDIR"]
    env.update(PATH=windows + r"\System32;" + windows, AISTUDY_DATA_DIR=str(library),
               NO_PROXY="127.0.0.1,localhost", POSTGRES_HOST="invalid.invalid")
    return env


def fixture(directory, pages=2):
    directory.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as pdf, pymupdf.open() as art:
        pdf.new_page(width=420, height=540).insert_text((30, 60), "Course introduction")
        for i in range(1, pages):
            page = pdf.new_page(width=420, height=540)
            page.insert_text((30, 60), "Solar energy", fontsize=24)
            banner = art.new_page(width=360, height=92)
            banner.insert_text((10, 54), "The solar lab is in room " + str(481 + i) + ".", fontsize=21)
            if pages == 2:
                banner.insert_text((10, 81), "2x + 3 = 17", fontsize=20, color=(0.85, 0, 0))
            png = banner.get_pixmap(matrix=pymupdf.Matrix(3, 3)).tobytes("png")
            page.insert_image((30, 120, 390, 212), stream=png)
        content = pdf.tobytes(deflate=True)
    (directory / "Physics notes.pdf").write_bytes(content)
    (directory / "ملخص.txt").write_text("الموجات والضوء", encoding="utf-8")
    return content


class LocalProvider(BaseHTTPRequestHandler):
    """Use the actual OpenAI HTTP adapter and packaged templates with synthetic responses."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/embeddings":
            pair = [1.0, 0.0] if "482" in str(data["input"]) else [0.0, 1.0]
            result = {"object": "list", "data": [{"object": "embedding", "index": 0, "embedding": pair}]}
        elif self.path == "/v1/chat/completions" and "The solar lab is in room 482" in str(data["messages"]):
            result = {"object": "chat.completion", "model": "local", "created": 0, "id": "smoke",
                      "choices": [{"index": 0, "finish_reason": "stop", "message": {
                          "role": "assistant", "content": "The solar lab is in room 482 [1]."}}]}
        else:
            self.send_error(400)
            return
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def check_window(app, temp):
    examples = temp / "fixtures"
    fixture(examples)
    # Run the STA test beside the distributed WPF assembly. Never include
    # the test host or its fixtures in the shipped ZIP or installer.
    runner = app / TEST.name
    if runner.exists():
        raise RuntimeError("Unexpected test executable in package")
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = isolated_env(temp / "test-library")
        env.update(OPENAI_API_URL=f"http://127.0.0.1:{server.server_port}/v1",
                   EMBEDDING_BACKEND="OPENAI", EMBEDDING_MODEL_ID="local", EMBEDDING_MODEL_SIZE="2")
        shutil.copyfile(TEST, runner)
        try:
            subprocess.run([runner, "--package", examples], env=env, cwd=app, check=True, timeout=300)
        finally:
            server.shutdown()
            runner.unlink(missing_ok=True)


@contextmanager
def backend(app, library):
    exe = app / "backend/AIStudyBackend.exe"
    process = subprocess.Popen([exe], cwd=app, env=isolated_env(library), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        line = queue.Queue()
        threading.Thread(target=lambda: line.put(process.stdout.readline()), daemon=True).start()
        data = line.get(timeout=100)
        if not data:
            log = library / "logs/backend.log"
            raise RuntimeError(log.read_text(encoding="utf-8")[-2000:] if log.is_file() else "No handshake")
        session = json.loads(data)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def api(path, payload=None, content_type="application/json"):
            body = json.dumps(payload).encode() if isinstance(payload, dict) else payload
            url = "http://127.0.0.1:%d/api/v1/" % session["port"] + path
            req = urllib.request.Request(url, data=body, headers={
                "Authorization": "Bearer " + session["token"], "Content-Type": content_type})
            with opener.open(req, timeout=30) as response:
                return json.load(response)

        ready = api("ready")
        if (not ready["ocr"] or not {"eng", "ara", "osd"}.issubset(ready["ocr_languages"])
                or ready["embeddings"] or ready["generation"] or not ready["keyword_search"]):
            raise RuntimeError(f"Invalid offline configuration: {ready}")
        yield api
    finally:
        process.stdin.close()
        try:
            code = process.wait(timeout=80)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        if code:
            raise RuntimeError(f"Backend stopped with exit code {code}")


def check_install(setup, temp):
    target = temp / "تثبيت locally"
    library = temp / "مكتبة الطالب"
    app = target / "app"
    env = isolated_env(library)
    # NSIS /D= must be last, unquoted, and absolute even when it contains spaces.
    command = '"' + str(setup) + '" /S /D=' + str(target)
    previous = os.environ.get("MIFTAH_UPGRADE_FIXTURE")
    if previous:
        legacy = Path(previous).resolve(strict=True)
        subprocess.run(f'"{legacy}" /S /D={target}', env=env, check=True, timeout=300)
        assert (app / "AIStudyAssistant.exe").is_file()
        with backend(app, library) as api:
            api("projects", {"name": "Legacy course"})
        (library / "settings/ocr-language.txt").write_text("ar", encoding="utf-8")
    subprocess.run(command, env=env, check=True, timeout=300)
    if previous:
        with backend(app, library) as api:
            assert api("projects")["projects"][0]["name"] == "Legacy course"
            assert (library / "settings/ocr-language.txt").read_text() == "ar"
        assert not (app / "AIStudyAssistant.exe").exists()
        print("Legacy installer upgrade and existing library passed.", flush=True)
    if not (app / "Miftah.exe").is_file():
        raise RuntimeError("Missing WPF application")
    pdf = fixture(temp / "long", 8)
    with backend(app, library) as api:
        boundary = uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="study.pdf"\r\n'
                'Content-Type: application/pdf\r\n\r\n').encode() + pdf + f"\r\n--{boundary}--\r\n".encode()
        job = api("data/upload/12?auto_process=true", body, "multipart/form-data; boundary=" + boundary)
        route = "data/jobs/12/" + job["job_id"]
        for _ in range(500):
            state = api(route)
            if 2 <= state["completed_pages"] < 8:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Import never reached a mid-OCR checkpoint")
    print("Restarting installer during a checkpointed import", flush=True)
    subprocess.run(command, env=env, check=True, timeout=300)
    with backend(app, library) as api:
        for _ in range(1200):
            state = api(route)
            if state["status"] not in {"processing", "queued", "indexing"}:
                break
            time.sleep(0.1)
        if state["status"] != "awaiting_index" or state["completed_pages"] != 8 or state["attempts"] < 2:
            raise RuntimeError(f"Failed recovery: {state}")
        for word, page in (("introduction", 1), ("482", 2), ("488", 8)):
            results = api("projects/12/search", {"text": word})["results"]
            if not results or results[0]["page_number"] != page:
                raise RuntimeError(f"Offline search failed for page {page}")
    # _?= asks NSIS to wait for uninstall completion rather than relaunching a copy.
    subprocess.run(f'"{target / "Uninstall.exe"}" /S _?={target}', env=env, check=True, timeout=100)
    if (app / "Miftah.exe").exists() or not (library / "library.sqlite3").exists():
        raise RuntimeError("Uninstall did not preserve the separate library")
    print("Per-user install, offline OCR, upgrade, restart, search and uninstall passed.", flush=True)
