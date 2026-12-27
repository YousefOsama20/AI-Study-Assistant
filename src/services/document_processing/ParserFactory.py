from importlib import import_module
from pathlib import Path

from .BaseParser import FileParser
from .parsers.PDFParser import load_pdf
from .parsers.TextParser import load_text


_LOADERS = {".pdf": load_pdf, ".txt": load_text, ".md": load_text}
_OPTIONAL = {
    ".csv": ("CSVParser", "load_csv"),
    ".docx": ("WordParser", "load_word"),
    ".eml": ("EmailParser", "load_eml"),
    ".htm": ("HTMLParser", "load_html"),
    ".html": ("HTMLParser", "load_html"),
    ".json": ("JSONParser", "load_json"),
    ".msg": ("EmailParser", "load_msg"),
    ".pptx": ("PowerPointParser", "load_pptx"),
    ".xls": ("ExcelParser", "load_xls"),
    ".xlsx": ("ExcelParser", "load_xlsx"),
    ".xml": ("XMLParser", "load_xml"),
    **{ext: ("ImageParser", "load_image")
       for ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp")},
}


def get_parser(file_path: str) -> FileParser | None:
    """Import optional format dependencies only when that format is selected."""
    extension = Path(file_path).suffix.lower()
    loader = _LOADERS.get(extension)
    if extension in _OPTIONAL:
        module, name = _OPTIONAL[extension]
        loader = getattr(import_module(f".parsers.{module}", __package__), name)
    return FileParser(file_path, loader) if loader else None
