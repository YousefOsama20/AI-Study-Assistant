from dataclasses import dataclass, field
from typing import Literal

from .BoundingBox import BoundingBox


@dataclass
class OCRBlock:
    text: str
    polygon: list[list[float]]
    confidence: float
    level: Literal["word", "line"]
    layout: dict = field(default_factory=dict)

    @property
    def bounding_box(self) -> list[float]:
        # Coordinates can change after deskew and page rotation are reversed.
        return list(BoundingBox.from_polygon(self.polygon).root)
