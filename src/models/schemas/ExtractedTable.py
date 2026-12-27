from typing import Any

from pydantic import BaseModel, NonNegativeInt, PositiveInt

from .BoundingBox import BoundingBox


class TableCell(BaseModel):
    row: NonNegativeInt
    column: NonNegativeInt
    value: Any = None
    row_span: PositiveInt = 1
    column_span: PositiveInt = 1
    coordinate: str | None = None
    formula: str | None = None
    bounding_box: BoundingBox | None = None


class ExtractedTable(BaseModel):
    table_index: NonNegativeInt
    row_count: NonNegativeInt
    column_count: NonNegativeInt
    cells: list[TableCell]
    bounding_box: BoundingBox | None = None
