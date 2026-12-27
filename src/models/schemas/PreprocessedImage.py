from dataclasses import dataclass

import numpy as np

from services.image_processing.CoordinateMapper import CoordinateMapper


@dataclass
class PreprocessedImage:
    image: np.ndarray
    mapper: CoordinateMapper
    quality: dict
    operations: list[str]
