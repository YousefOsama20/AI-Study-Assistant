"""Build the Tauri installer with the same frozen Python and OCR runtime as WPF."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from release import CACHE, ROOT, SOURCE, digest, stage_backend

FRONTEND = ROOT / "frontend"
TAURI = FRONTEND / "src-tauri"


def build(frozen):
    (ROOT / ".build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".build", prefix="tauri-") as work:
        staging = Path(work)
        if frozen is None:
            subprocess.run([sys.executable, "-m", "PyInstaller", "--distpath", staging / "frozen",
                            "--workpath", CACHE, SOURCE / "AIStudyBackend.spec"], cwd=ROOT, check=True)
            frozen = staging / "frozen/AIStudyBackend"
        payload = staging / "resources"
        payload.mkdir()
        stage_backend(frozen, payload)
        notes = payload / "Read me.txt"
        notes.write_text(notes.read_text(encoding="utf-8").replace(
            "Extract the complete portable ZIP into a writable folder. Run Miftah.exe",
            "Run Miftah.exe"
        ).replace(
            "Windows 10 or 11 x64 with .NET Framework 4.8 or later is required.",
            "Windows 10 or 11 x64 with Microsoft Edge WebView2 is required."
        ), encoding="utf-8")
        config = staging / "tauri.json"
        resources = {str(payload / name): name for name in ("backend", "notices", "Read me.txt")}
        config.write_text(json.dumps({"bundle": {"resources": resources}}), encoding="utf-8")
        subprocess.run(["npm.cmd", "run", "tauri", "build", "--", "--config", config],
                       cwd=FRONTEND, check=True)
        output = ROOT / "dist"
        output.mkdir(exist_ok=True)
        installer = next((TAURI / "target/release/bundle/nsis").glob("*.exe"))
        target = output / "Miftah-Tauri-Setup.exe"
        shutil.copy2(installer, target)
        (output / "Miftah-Tauri-SHA256.txt").write_text(
            f"{digest(target)}  {target.name}\n", encoding="ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--frozen", type=Path, help="Reuse a current PyInstaller backend")
    args = parser.parse_args()
    build(args.frozen.resolve(strict=True) if args.frozen else None)
