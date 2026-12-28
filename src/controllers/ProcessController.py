from .BassController import BassController
from .projectController import projectController
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from services.document_processing.ParserFactory import get_parser
from services.document_processing.parsers.PDFParser import load_pdf
from services.document_processing.PDFImages import PDFImageStore
from models.db_schemes import DataChunk
from models.schemas.ProcessingJob import ProcessingResult
from langchain_text_splitters import RecursiveCharacterTextSplitter

class ProcessController(BassController):

    def __init__(self, project_id: str):
        super().__init__()
        self.project_id = project_id
        self.project_path = projectController().get_project_path(project_id)

    def get_file_loader(self, file_id: str):
        path = Path(self.project_path) / file_id
        if path.name != file_id or not path.is_file():
            return None
        return get_parser(str(path))

    def get_file_content(self, file_id: str, checkpoints=None):

        loader = self.get_file_loader(file_id=file_id)

        if loader:
            if checkpoints and loader.loader is load_pdf:
                return load_pdf(loader.file_path, checkpoints=checkpoints)
            return loader.load()

        return None

    def process_file_content(self, file_content: list, file_id: str,
                            chunk_size: int=100, overlap_size: int=20):

        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=overlap_size,
            length_function=len,
            add_start_index=True,
        )

        chunks = []
        for page in file_content:
            # Full images and word polygons live once in the document manifest.
            metadata = {key: value for key, value in page.metadata.items()
                        if key in {"format", "page", "page_number", "page_count", "ocr_status",
                                   "ocr_confidence", "needs_ocr_review", "image_manifest"}}
            metadata["file_id"] = file_id
            images = {image["placement_id"]: image["image_id"]
                      for image in page.metadata.get("images", [])}
            for chunk in text_splitter.create_documents([page.page_content], metadatas=[metadata]):
                start = chunk.metadata["start_index"]
                end = start + len(chunk.page_content)
                ids = sorted({pid for span in page.metadata.get("ocr_spans", [])
                              if span["start"] < end and span["end"] > start
                              for pid in span["placement_ids"]})
                chunk.metadata["placement_ids"] = ids
                chunk.metadata["image_ids"] = sorted({images[pid] for pid in ids})
                chunks.append(chunk)
        return chunks

    def prepare_asset(self, asset, options, checkpoints=None):
        """Build a new revision off to the side before replacing the current one."""
        documents = self.get_file_content(asset.asset_name, checkpoints)
        if not documents:
            raise ValueError("Document is missing or unsupported")
        manifest = documents[0].metadata.get("image_manifest")
        if not manifest:
            store = PDFImageStore(Path(self.project_path) / asset.asset_name)
            with store.staging:
                manifest = store.publish([
                    {"page_number": i, "text": doc.page_content, "images": []}
                    for i, doc in enumerate(documents, 1)
                ])
            for i, doc in enumerate(documents, 1):
                doc.metadata.update(image_manifest=manifest, page_number=i)
            if checkpoints:
                checkpoints.progress(len(documents), len(documents))

        chunks = self.process_file_content(documents, asset.asset_name, options.chunk_size, options.overlap_size)
        config = asset.asset_config or {}
        title = config.get("original_name") or asset.asset_name
        namespace = asset.asset_uuid or uuid5(NAMESPACE_URL, f"{self.project_id}/{asset.asset_name}")
        records = []
        for order, chunk in enumerate(chunks, 1):
            chunk.metadata.update(asset_id=asset.asset_id, title=title)
            records.append(DataChunk(
                chunk_uuid=uuid5(namespace, f"{manifest}:{order}:{chunk.page_content}"),
                chunk_text=chunk.page_content, chunk_metadata=chunk.metadata, chunk_order=order,
                chunk_project_id=self.project_id, chunk_asset_id=asset.asset_id,
            ))
        images = [image for doc in documents for image in doc.metadata.get("images", [])]
        result = ProcessingResult(
            inserted_chunks=len(records),
            image_count=len(images),
            unique_images=len({image["image_id"] for image in images}),
            ocr_pages=sum(doc.metadata.get("ocr_status") in {"ok", "review", "empty"} for doc in documents),
            review_pages=sum(bool(doc.metadata.get("needs_ocr_review")) for doc in documents),
        )
        return records, manifest, result
