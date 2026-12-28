"""Store image bytes once per uploaded PDF and record every visible placement."""

import hashlib
import json
import logging
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pymupdf

logger = logging.getLogger(__name__)


def image_directory(pdf_path: Path) -> Path:
    key = hashlib.sha256(pdf_path.name.encode()).hexdigest()[:24]
    return pdf_path.parent / "images" / key


def clean_staging(files_dir):
    """Run once after taking ownership of the local library, before accepting requests."""
    root = Path(files_dir).resolve()
    for directory in root.glob("*/images/*/.staging-*"):
        if not re.fullmatch(r"[a-f0-9]{24}", directory.parent.name):
            continue
        try:
            if directory.resolve() != directory or not directory.is_dir():
                continue
            for path in directory.iterdir():
                if re.fullmatch(r"[a-f0-9]{64}\.[a-z0-9]+", path.name) and path.is_file():
                    path.unlink()
            directory.rmdir()
        except OSError:
            logger.warning("Could not remove an abandoned image staging directory")


class PDFImageStore:
    """Stage a document's files until every page has parsed successfully."""

    def __init__(self, pdf_path: Path):
        self.directory = image_directory(pdf_path)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.staging = TemporaryDirectory(dir=self.directory, prefix=".staging-")
        self.files = {}
        self.by_xref = {}

    def save(self, data, extension):
        digest = hashlib.sha256(data).hexdigest()
        name = f"{digest}.{extension}"
        if name not in self.files:
            path = Path(self.staging.name) / name
            if not (self.directory / name).is_file():
                path.write_bytes(data)
            self.files[name] = path
        return name

    def publish(self, pages):
        # The database publishes the manifest reference together with the chunks.
        payload = json.dumps({"pages": pages}, ensure_ascii=False, allow_nan=False).encode()
        manifest = self.save(payload, "json")
        self.flush()
        return manifest

    def flush(self):
        for name, path in self.files.items():
            if path.exists():
                path.replace(self.directory / name)
        self.files.clear()

    def extract(self, page, info, inline, settings):
        pdf = page.parent
        xref = info["xref"]
        if xref and xref in self.by_xref:
            return self.by_xref[xref]
        original = pdf.extract_image(xref) if xref else inline
        if not original or not original.get("image"):
            raise ValueError("No image stream")
        data = original["image"]
        extension = original["ext"].lower()
        if not extension.isalnum():
            raise ValueError("Invalid image extension")
        filename = self.save(data, extension)
        preview = filename
        if original.get("mask") or original.get("smask") or extension not in {"png", "jpeg", "jpg"}:
            try:
                preview = self._preview(pdf, original, settings.IMAGE_MAX_PIXELS)
            except (ValueError, RuntimeError, KeyError, TypeError):
                preview = self.crop(page, settings, info["bbox"])
        result = {
            "image_id": Path(preview).stem,
            "file": filename,
            "preview": preview,
            "source": "embedded" if xref else "inline",
        }
        if xref:
            self.by_xref[xref] = result
        return result

    def _preview(self, pdf, original, pixel_limit):
        if original["width"] * original["height"] > pixel_limit:
            raise ValueError("Large image requires a bounded preview")
        mask = original.get("mask")
        if original.get("smask"):
            mask = pdf.extract_image(original["smask"])["image"]
        pixmap = pymupdf.Pixmap(original["image"])
        if pixmap.colorspace and pixmap.colorspace.n > 3:
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
        if mask:
            if pixmap.alpha:
                pixmap = pymupdf.Pixmap(pixmap, 0)
            pixmap = pymupdf.Pixmap(pixmap, pymupdf.Pixmap(mask))
        return self.save(pixmap.tobytes("png"), "png")

    def crop(self, page, settings, box):
        pixmap, _ = _render_pixmap(page, settings, box)
        return self.save(pixmap.tobytes("png"), "png")


def _render_pixmap(page, settings, box):
    clip = page.rect if box is None else (pymupdf.Rect(box) * page.rotation_matrix) & page.rect
    if clip.is_empty:
        raise ValueError("Empty image region")
    scale = min(settings.PDF_RENDER_DPI / 72, math.sqrt(settings.IMAGE_MAX_PIXELS / clip.get_area()))
    while True:
        matrix = pymupdf.Matrix(scale, scale)
        bounds = (clip * matrix).irect
        if bounds.width * bounds.height <= settings.IMAGE_MAX_PIXELS:
            break
        scale *= 0.95
    pixmap = page.get_pixmap(matrix=matrix, clip=clip, colorspace=pymupdf.csRGB, alpha=False)
    return pixmap, matrix


def render_region(page, settings, box=None):
    """Render a visible clip and map its pixels back to unrotated PDF points."""
    pixmap, matrix = _render_pixmap(page, settings, box)
    inverse = ~matrix * page.derotation_matrix
    offset = pymupdf.Point(pixmap.x, pixmap.y)

    def to_pdf_point(point):
        return list((pymupdf.Point(point) + offset) * inverse)

    pixels = np.frombuffer(pixmap.samples_mv, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)
    return np.ascontiguousarray(pixels[:, :, ::-1]), to_pdf_point


def extract_placements(page, store, settings):
    infos = page.get_image_info(xrefs=True)
    visible = page.rect * page.derotation_matrix
    inline = {}
    if any(not item["xref"] for item in infos):
        inline = {block["number"]: block for block in page.get_text("dict")["blocks"] if block["type"] == 1}
    placements = []
    for index, info in enumerate(infos, start=1):
        box = pymupdf.Rect(info["bbox"]) & visible
        if box.is_empty:
            continue
        try:
            image = store.extract(page, info, inline.get(info["number"]), settings)
        except (ValueError, RuntimeError, KeyError, TypeError):
            logger.warning("Saving rendered crop for page %d image %d", page.number + 1, index)
            filename = store.crop(page, settings, box)
            image = {"image_id": Path(filename).stem, "file": filename, "preview": filename, "source": "crop"}

        placements.append({
            **image,
            "placement_id": f"p{page.number + 1}-i{index}",
            "page_number": page.number + 1,
            "order": index,
            "xref": info["xref"],
            "bounding_box": list(box),
            "transform": list(info["transform"]),
            "width": info["width"],
            "height": info["height"],
        })
    return placements
