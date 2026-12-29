"""Stage a private Windows evaluation build. Only publish locally after smoke tests."""

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata as metadata
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from smoke import check_install, check_window

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".build/tools"
SOURCE = ROOT / "packaging"
APP = ROOT / "desktop/App/bin/Release/Miftah.exe"
CACHE = ROOT / ".build/pack-cache"
ZIP = "Miftah-Portable.zip"
SETUP = "Miftah-Setup.exe"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def runtime(destination=None):
    root = ROOT / "src/runtime/tesseract"
    entries = (SOURCE / "tesseract.sha256").read_text(encoding="ascii").splitlines()
    for row in entries:
        expected, name = row.split("  ", 1)
        file = root / name
        if not file.resolve().is_relative_to(root) or not file.is_file() or digest(file) != expected:
            raise ValueError("Missing or changed x64 Tesseract runtime file: " + name)
        if destination:
            target = destination / "runtime/tesseract" / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(file, target)
    subprocess.run([root / "tesseract.exe", "--list-langs", "--tessdata-dir", "tessdata"],
                   cwd=root, check=True, timeout=30)


def notices(payload):
    folder = payload / "notices"
    folder.mkdir()
    shutil.copyfile(ROOT / "LICENSE", folder / "Project-LICENSE.txt")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE_PYTHON.txt", folder / "Python-LICENSE.txt")
    shutil.copyfile(TOOLS / "nsis-3.11/COPYING", folder / "NSIS-COPYING.txt")
    for name in ("AGPL-3.0.txt", "Tesseract-LICENSE.txt", "tesseract.sha256"):
        shutil.copyfile(SOURCE / name, folder / name)
    shutil.copyfile(SOURCE / "Release-notes.txt", payload / "Read me.txt")

    # Map the actual frozen modules back to the installed distributions.
    # The TOC format is from the pinned PyInstaller version.
    toc = ast.literal_eval((CACHE / "AIStudyBackend/Analysis-00.toc").read_text(encoding="utf-8"))
    paths = {Path(path) for i in (13, 14, 15, 18) for _, path, _ in toc[i]}
    components = [f"Python {sys.version.split()[0]}", "Tesseract OCR 5.5.5", "NSIS 3.11"]
    for dist in metadata.distributions():
        files = dist.files or []
        if not any(Path(dist.locate_file(file)) in paths for file in files):
            continue
        name = dist.metadata["Name"]
        license_id = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        if len(license_id) > 120 or "\n" in license_id:
            license_id = ""
        components.append(f"{name} {dist.version} {license_id}".strip())
        for file in files:
            if not re.match(r"^(licen[cs]e|copying|notice)([._-].*)?$", file.name, re.I):
                continue
            source = Path(dist.locate_file(file))
            if not source.is_file() or not source.resolve().is_relative_to(Path(sys.prefix).resolve()):
                continue
            target = folder / name / file.name
            target.parent.mkdir(exist_ok=True, parents=True)
            if target.exists():
                target = target.with_name(digest(source)[:10] + "-" + file.name)
            shutil.copyfile(source, target)
    (folder / "components.txt").write_text("\n".join(sorted(components, key=str.lower)) + "\n", encoding="utf-8")


def stage_backend(frozen, payload):
    backend = payload / "backend"
    shutil.copytree(frozen, backend)
    # A direct invocation of the Conda interpreter may lack Library/bin on PATH.
    conda_bin = Path(sys.prefix) / "Library/bin"
    if conda_bin.is_dir():
        for name in ("ffi-8.dll", "libbz2.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll"):
            target = backend / "_internal" / name
            if not target.exists():
                shutil.copyfile(conda_bin / name, target)
    runtime(backend)
    notices(payload)
    required = ["AIStudyBackend.exe", "_internal/python310.dll", "_internal/sqlite3.dll",
                "_internal/models/db_schemes/minirag/alembic/env.py",
                "_internal/stores/llm/templates/locales/en/rag.py",
                "_internal/stores/llm/templates/locales/ar/rag.py"]
    for name in required:
        if not (backend / name).is_file():
            raise ValueError("Missing payload file " + name)

def stage(frozen, payload):
    payload.mkdir()
    shutil.copyfile(APP, payload / APP.name)
    stage_backend(frozen, payload)
    files = []
    for file in sorted(payload.rglob("*")):
        if file.is_symlink():
            raise ValueError("Link in release payload")
        if not file.is_file():
            continue
        rel = file.relative_to(payload)
        forbidden = {".env", "assets", "logs", "documents", "indexes", "settings", "__pycache__",
                     ".git", ".vscode", "direct_url.json", "desktoptests.cs", "fixturehost.py"}
        if (forbidden.intersection(p.lower() for p in rel.parts) or file.name.lower().startswith(".env")
                or file.suffix.lower() in {".pdf", ".db", ".sqlite3", ".sqlite", ".log", ".key", ".dpapi",
                                            ".pyc", ".pfx", ".pdb"}):
            raise ValueError("Unexpected private or development file: " + str(rel))
        files.append(rel)
    return files


def portable(payload, files, archive):
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as package:
        for file in files:
            package.write(payload / file, file.as_posix())


def installer(payload, files, setup):
    # Delete only explicitly shipped files, then attempt to remove empty folders.
    # Unknown files and the separate user's library must survive uninstallation.
    cleanup = setup.parent / "cleanup.nsh"
    directories = {parent for file in files for parent in file.parents}
    lines = ["!macro CleanPayload Directory"]
    for path in files:
        lines.append('  Delete "${Directory}\\' + str(path).replace("$", "$$") + '"')
    for path in sorted(directories, key=lambda p: (-len(p.parts), str(p))):
        suffix = "\\" + str(path).replace("$", "$$") if path.parts else ""
        lines.append('  RMDir "${Directory}' + suffix + '"')
    lines.append("!macroend")
    cleanup.write_text("\n".join(lines), encoding="utf-8-sig")
    subprocess.run([TOOLS / "nsis-3.11/makensis.exe", "/V2", "/INPUTCHARSET", "UTF8",
                    "/DPAYLOAD=" + str(payload), "/DOUTPUT=" + str(setup), "/DCLEANUP=" + str(cleanup),
                    SOURCE / "installer.nsi"], check=True)


def release(frozen, temp):
    payload = temp / "payload"
    print("Staging WPF, backend, OCR and dependency notices", flush=True)
    files = stage(frozen, payload)
    portable_zip = temp / ZIP
    setup = temp / SETUP
    print(f"Packaging {len(files)} files", flush=True)
    with ThreadPoolExecutor(max_workers=2) as threads:
        build_setup = threads.submit(installer, payload, files, setup)
        portable(payload, files, portable_zip)
        build_setup.result()

    print("Verifying the ZIP and running Windows integration tests", flush=True)
    extracted = temp / "Portable نسخة"
    with zipfile.ZipFile(portable_zip) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Bad ZIP checksum")
        archive.extractall(extracted)
    check_window(extracted, temp)
    check_install(setup, temp)
    summary = temp / "SHA256SUMS.txt"
    summary.write_text("".join(f"{digest(path)}  {path.name}\n" for path in (portable_zip, setup)), encoding="ascii")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    for path in (portable_zip, setup, summary):
        path.replace(dist / path.name)
    print(f"Validated build saved to {dist}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-runtime", action="store_true")
    parser.add_argument("--frozen", type=Path, help="Reuse an existing staged PyInstaller folder")
    args = parser.parse_args()
    if args.verify_runtime:
        runtime()
    else:
        with tempfile.TemporaryDirectory(prefix="release-", dir=ROOT / ".build") as work:
            temp = Path(work)
            if args.frozen:
                backend = args.frozen.resolve(strict=True)
            else:
                subprocess.run([sys.executable, "-m", "PyInstaller", "--distpath", temp / "frozen",
                                "--workpath", CACHE, SOURCE / "AIStudyBackend.spec"], cwd=ROOT, check=True)
                backend = temp / "frozen/AIStudyBackend"
            release(backend, temp)
