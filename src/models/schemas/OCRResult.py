from dataclasses import asdict, dataclass, field
from statistics import mean

from .OCRBlock import OCRBlock


@dataclass
class OCRResult:
    raw_text: str = ""
    blocks: list[OCRBlock] = field(default_factory=list)
    provider: str | None = None
    attempts: list[dict] = field(default_factory=list)
    quality: dict = field(default_factory=dict)
    operations: list[str] = field(default_factory=list)
    needs_review: bool = True

    @property
    def status(self) -> str:
        if not self.attempts:
            return "disabled"
        if all("error" in attempt for attempt in self.attempts):
            return "failed"
        if not self.blocks:
            return "empty"
        return "review" if self.needs_review else "ok"

    def metadata(self) -> dict:
        return {
            "ocr_status": self.status,
            "ocr_provider": self.provider,
            "ocr_confidence": mean(block.confidence for block in self.blocks) if self.blocks else 0.0,
            "ocr_blocks": [dict(asdict(block), bounding_box=block.bounding_box) for block in self.blocks],
            "ocr_attempts": [
                {key: value for key, value in attempt.items() if key not in {"text", "blocks"}}
                for attempt in self.attempts
            ],
            "image_quality": self.quality,
            "image_operations": self.operations,
            "needs_ocr_review": self.needs_review,
        }
