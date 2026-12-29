"""Private test host with real OCR, an isolated library and deterministic AI responses."""

import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from desktop import launch
from stores.llm.LLMProviderFactory import LLMProviderFactory


class Provider:
    embedding_size = 2
    enums = SimpleNamespace(SYSTEM=SimpleNamespace(value="system"))

    def set_generation_model(self, *args):
        pass

    def set_embedding_model(self, *args):
        pass

    def embed_text(self, text, document_type):
        return [1.0, 0.0] if "482" in text else [0.0, 1.0]

    def process_text(self, text):
        return text

    def construct_prompt(self, prompt, role):
        return {"role": role, "content": prompt}

    def generate_text(self, prompt, chat_history):
        assert "482" in prompt
        return "The lab is in room 482 [1]."


if __name__ == "__main__":
    root = Path(os.environ["AISTUDY_DATA_DIR"])
    assert root.name.startswith("StudyTest-")
    with pymupdf.open() as pdf, pymupdf.open() as art:
        page = pdf.new_page(width=420, height=540)
        page.insert_text((30, 60), "Course introduction", fontsize=22)
        page = pdf.new_page(width=420, height=540)
        page.insert_text((30, 60), "Solar energy", fontsize=24)
        page.insert_text((30, 94), "Location of the research lab", fontsize=14)
        banner = art.new_page(width=360, height=92)
        banner.insert_text((10, 54), "The solar lab is in room 482.", fontsize=21)
        banner.insert_text((10, 81), "2x + 3 = 17", fontsize=20, color=(0.85, 0, 0))
        page.insert_image((30, 120, 390, 212), stream=banner.get_pixmap(matrix=pymupdf.Matrix(3, 3)).tobytes())
        pdf.save(root / "Physics notes.pdf")
    (root / "ملخص.txt").write_text("الموجات والضوء", encoding="utf-8")
    LLMProviderFactory.create = lambda self, provider: Provider()
    launch()
