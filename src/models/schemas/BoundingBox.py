from collections.abc import Sequence

from pydantic import FiniteFloat, RootModel, model_validator

Point = tuple[FiniteFloat, FiniteFloat]


class BoundingBox(RootModel[tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]]):
    """An axis-aligned rectangle in the source page's coordinate system."""

    @model_validator(mode="after")
    def ordered_corners(self):
        left, top, right, bottom = self.root
        if left > right or top > bottom:
            raise ValueError("Reversed bounding box coordinates")
        return self

    @classmethod
    def from_polygon(cls, polygon: Sequence[Sequence[float]]):
        if len(polygon) < 3:
            raise ValueError("A polygon requires at least three vertices")
        xs, ys = zip(*polygon, strict=True)
        return cls((min(xs), min(ys), max(xs), max(ys)))
