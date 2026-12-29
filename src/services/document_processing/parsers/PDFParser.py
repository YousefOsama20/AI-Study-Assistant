import hashlib
import logging
import unicodedata
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from statistics import mean
from threading import Lock

import pymupdf
from langchain_core.documents import Document

from helpers.config import get_settings
from services.ocr.OCRService import OCRService, reading_rows, reading_text

from ..PDFImages import PDFImageStore, extract_placements, render_region
from ..Tables import pdf_tables

logger = logging.getLogger(__name__)
_pdf_lock = Lock()


def _normalized(text):
    chars = unicodedata.normalize("NFKD", text).casefold()
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in chars if char.isalnum() and char != "ـ"
    )


def _duplicate(block, existing):
    box = pymupdf.Rect(block.bounding_box)
    key = _normalized(block.text)
    if not key or box.is_empty:
        return False
    matches = []
    for text, bounds in existing:
        if not bounds.intersects(box):
            continue
        overlap = (bounds & box).get_area()
        if overlap and overlap >= 0.5 * min(box.get_area(), bounds.get_area()):
            if key == text:
                return True
            matches.append(text)
    return key == "".join(matches)


def _ocr_regions(page, images):
    """Recognize tiled scans in one pass to keep words across seams together."""
    boxes = [pymupdf.Rect(item["bounding_box"]) for item in images]
    coverage = sum(box.get_area() for box in boxes) / page.rect.get_area()
    if not boxes or (0.90 <= coverage <= 1.01 and all(
        (box & other).get_area() < 0.01 * min(box.get_area(), other.get_area())
        for i, box in enumerate(boxes) for other in boxes[:i]
    )):
        yield None, images
    else:
        for box, image in zip(boxes, images):
            yield box, [image]


def _recognize(page, images, service, cache):
    """Reuse recognition only for identical visible pixels within this document."""
    rows, results = [], []
    with _pdf_lock:
        regions = list(_ocr_regions(page, images))
    for box, targets in regions:
        with _pdf_lock:
            pixels, map_point = render_region(page, service.settings, box)
        # OCR works on detached pixels. Other uploads can validate their PDF now.
        key = (pixels.shape, hashlib.sha256(pixels).digest())
        if key not in cache:
            result = service.process_image(pixels, detect_perspective=False)
            # Keep only attempt summaries alongside the selected word geometry.
            for attempt in result.attempts:
                attempt.pop("text", None)
                attempt.pop("blocks", None)
            cache[key] = result
        original = cache[key]
        mapped = []
        for block in original.blocks:
            polygon = [map_point(point) for point in block.polygon]
            mapped.append(replace(block, polygon=polygon, layout=dict(block.layout)))
        result = replace(original, blocks=mapped)
        results.append(result)
        for target in targets:
            bounds = pymupdf.Rect(target["bounding_box"])
            selected = []
            for block in mapped:
                if box is not None or bounds.intersects(pymupdf.Rect(block.bounding_box)):
                    selected.append(block)
                    block.layout.setdefault("placement_ids", []).append(target["placement_id"])
            target.update(
                ocr_status=result.status if selected else "empty",
                ocr_provider=result.provider or service.settings.OCR_PROVIDER,
                language=service.settings.OCR_DEFAULT_LANGUAGE,
                ocr_confidence=mean(b.confidence for b in selected) if selected else 0.0,
                raw_text=reading_text(selected),
                needs_ocr_review=bool(selected) and result.needs_review,
            )
        rows.extend(reading_rows(mapped))
    return rows, results


def _merge(page, native_text, rows):
    """Insert unique OCR lines in display order. Keep all raw evidence separately."""
    # Index words by vertical band so long scans avoid all-pairs comparisons.
    band_height = max(1.0, page.cropbox.height / 64)
    existing = {}

    def bands(box):
        top = max(0, int(box.y0 / band_height))
        bottom = min(64, int(box.y1 / band_height))
        return range(top, bottom + 1)

    def remember(text, box):
        word = (_normalized(text), box)
        for band in bands(box):
            existing.setdefault(band, []).append(word)

    for word in page.get_text("words"):
        remember(word[4], pymupdf.Rect(word[:4]))
    lines = []
    for row in rows:
        accepted = []
        for block in row:
            box = pymupdf.Rect(block.bounding_box)
            nearby = {id(word): word for band in bands(box) for word in existing.get(band, [])}
            if not _duplicate(block, nearby.values()):
                accepted.append(block)
                remember(block.text, box)
        if accepted:
            bounds = pymupdf.Rect(accepted[0].bounding_box)
            for block in accepted[1:]:
                bounds |= pymupdf.Rect(block.bounding_box)
            ids = sorted({pid for block in accepted for pid in block.layout.get("placement_ids", [])})
            lines.append((bounds, " ".join(block.text for block in accepted), ids))
    if not lines:
        return native_text, []

    if native_text.strip():
        for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_BLOCKS)["blocks"]:
            for line in block.get("lines", []):
                content = "".join(span["text"] for span in line["spans"])
                if content.strip():
                    lines.append((pymupdf.Rect(line["bbox"]), content, []))

    def position(line):
        rect = line[0] * page.rotation_matrix
        return rect.y0, rect.x0

    parts, spans = [], []
    start = 0
    for _, text, ids in sorted(lines, key=position):
        parts.append(text)
        if ids:
            spans.append({"start": start, "end": start + len(text), "placement_ids": ids})
        start += len(text) + 1
    return "\n".join(parts), spans


def _apply_ocr(page, native, metadata, service, cache):
    rows, results = _recognize(page, metadata["images"], service, cache)
    with _pdf_lock:
        text, spans = _merge(page, native, rows)
    evidence = [result.metadata() for result in results]
    words = [block for result in evidence for block in result["ocr_blocks"]]
    for block in words:
        block["placement_ids"] = block["layout"].pop("placement_ids", [])
    review = any(result.blocks and result.needs_review for result in results)
    metadata.update(
        ocr_status="review" if review else ("ok" if words else "empty"),
        ocr_provider=results[0].provider or service.settings.OCR_PROVIDER,
        ocr_language=service.settings.OCR_DEFAULT_LANGUAGE,
        ocr_blocks=words,
        ocr_confidence=mean(word["confidence"] for word in words) if words else 0.0,
        ocr_attempts=[a for item in evidence for a in item["ocr_attempts"]],
        image_quality=evidence[0]["image_quality"],
        image_operations=evidence[0]["image_operations"],
        needs_ocr_review=review,
        ocr_spans=spans,
    )
    return text


def _native_blocks(page):
    """Retain native block text and summarize its most prominent typeface.

    Args:
        page: Open PyMuPDF page.

    Returns:
        Text blocks in parser order, with the largest nonblank span's style
        when available. Both views share one text page without image bytes.
    """
    text_page = page.get_textpage(flags=pymupdf.TEXTFLAGS_BLOCKS)
    styles = {}
    for block in text_page.extractDICT()["blocks"]:
        spans = (
            span for line in block.get("lines", []) for span in line["spans"]
            if span["text"].strip()
        )
        largest = max(spans, key=lambda span: span["size"], default=None)
        if largest:
            styles[block["number"]] = {
                "font": largest["font"],
                "font_size": largest["size"],
                "bold": bool(largest["flags"] & pymupdf.TEXT_FONT_BOLD),
                "italic": bool(largest["flags"] & pymupdf.TEXT_FONT_ITALIC),
            }
    return [
        {"text": block[4], "bounding_box": list(block[:4]), **styles.get(block[5], {})}
        for block in text_page.extractBLOCKS()
        if block[6] == 0
    ]


def _read_page(page, page_number, store, settings):
    pdf = page.parent
    text = page.get_text("text", sort=True)
    blocks = _native_blocks(page)
    images = extract_placements(page, store, settings)
    source_rect = page.rect * page.derotation_matrix
    needs_ocr = not text.strip() or bool(images)
    metadata = {
        "source": pdf.name,
        "format": "pdf",
        "page": page_number - 1,
        "page_number": page_number,
        "page_count": len(pdf),
        "width": page.rect.width,
        "height": page.rect.height,
        "source_width": source_rect.width,
        "source_height": source_rect.height,
        "rotation": page.rotation,
        "coordinate_space": "unrotated_pdf_points",
        "images": images,
        "image_boxes": [image["bounding_box"] for image in images],
        "text_blocks": blocks,
        "extracted_tables": pdf_tables(page) if text.strip() else [],
        "table_coordinate_space": "unrotated_pdf_points",
        "document_metadata": pdf.metadata,
        "needs_ocr_review": needs_ocr,
        "ocr_status": "disabled" if needs_ocr else "not_required",
    }
    return text, metadata


def _parse_page(pdf, page_number, store, service, cache):
    with _pdf_lock:
        page = pdf[page_number - 1]
        text, metadata = _read_page(page, page_number, store, service.settings)
    if service.settings.OCR_ENABLED and metadata["needs_ocr_review"]:
        text = _apply_ocr(page, text, metadata, service, cache)
    else:
        for image in metadata["images"]:
            image.update(ocr_status="disabled", raw_text="", needs_ocr_review=True)
    return Document(page_content=text, metadata=metadata)


@contextmanager
def _open_pdf(file_path):
    with _pdf_lock:
        pdf = pymupdf.open(file_path)
    try:
        with _pdf_lock:
            if pdf.needs_pass:
                raise ValueError("Password protected PDF")
            total = len(pdf)
        yield pdf, total
    finally:
        with _pdf_lock:
            pdf.close()


def load_pdf(file_path: str, checkpoints=None) -> list[Document]:
    """Resume OCR from committed pages, then publish a complete immutable manifest."""
    service = OCRService(get_settings())
    documents, pages, cache = [], [], {}
    saved_images = set()
    with _open_pdf(file_path) as (pdf, total):
        store = PDFImageStore(Path(file_path))
        with store.staging:
            for page_number in range(1, total + 1):
                document = checkpoints.restore(page_number, store.directory) if checkpoints else None
                fresh = document is None
                if fresh:
                    if checkpoints:
                        checkpoints.progress(page_number - 1, total, len(saved_images))
                    document = _parse_page(pdf, page_number, store, service, cache)
                    if checkpoints:
                        store.flush()
                        checkpoints.save(page_number, document)
                metadata = document.metadata
                if checkpoints:
                    saved_images.update(image["image_id"] for image in metadata["images"])
                    if fresh or page_number == total:
                        checkpoints.progress(page_number, total, len(saved_images))
                page_data = {key: value for key, value in metadata.items()
                             if key not in {"source", "document_metadata", "image_manifest"}}
                pages.append({**page_data, "text": document.page_content})
                documents.append(document)
            manifest = store.publish(pages)
    for document in documents:
        document.metadata["image_manifest"] = manifest
    return documents
