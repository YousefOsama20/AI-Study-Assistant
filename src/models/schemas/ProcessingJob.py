from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class ProcessingResult(BaseModel):
    processed_files: int = 1
    inserted_chunks: int = 0
    image_count: int = 0
    unique_images: int = 0
    ocr_pages: int = 0
    review_pages: int = 0


class ProcessingJob(BaseModel):
    job_id: UUID = Field(default_factory=uuid4)
    status: Literal["queued", "processing", "indexing", "indexed", "review_needed",
                    "completed", "awaiting_index", "failed", "cancelled"] = "queued"
    attempts: int = 0
    completed_pages: int = 0
    saved_images: int = 0
    total_pages: int = 0
    embedded_chunks: int = 0
    chunk_size: int = Field(default=100, gt=0)
    overlap_size: int = Field(default=20, ge=0)
    error: str | None = None
    result: ProcessingResult | None = None

    @property
    def active(self):
        return self.status in {"queued", "processing", "indexing"}
