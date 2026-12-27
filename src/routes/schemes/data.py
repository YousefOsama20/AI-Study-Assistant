from pydantic import BaseModel, Field, model_validator


class ProcessRequest(BaseModel):
    file_id: str | None = None
    chunk_size: int = Field(default=100, gt=0)
    overlap_size: int = Field(default=20, ge=0)
    do_reset: bool = False

    @model_validator(mode="after")
    def validate_overlap(self):
        if self.overlap_size >= self.chunk_size:
            raise ValueError("overlap_size must be smaller than chunk_size")
        return self
