import os
from pathlib import Path
from typing import Literal

from pydantic import Field, PositiveInt, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

from models.enums.OCRProviderEnum import OCRProviderEnum

SRC_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=SRC_ROOT / ".env", extra="ignore")

    APP_NAME: str = "Miftah"
    APP_VERSION: str = "0.1"
    AISTUDY_PROFILE: Literal["postgres", "desktop"] = "postgres"
    AISTUDY_DATA_DIR: str | None = None
    FILE_UPLOAD_TYPES: list[str] = ["text/plain", "application/pdf"]
    FILE_MAX_SIZE: PositiveInt = 10
    FILE_DEFAULT_CHUNK_SIZE: PositiveInt = 512000

    POSTGRES_USERNAME: str = "postgres"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_HOST: str = "127.0.0.1"
    POSTGRES_PORT: PositiveInt = 5400
    POSTGRES_MAIN_DATABASE: str = "ai_study_assistant"

    GENERATION_BACKEND: str = "OPENAI"
    EMBEDDING_BACKEND: str = "COHERE"
    OPENROUTER_API_KEY: str | None = None
    OPENAI_API_KEY: str | None = None
    OPENAI_API_URL: str | None = None
    COHERE_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None
    GENERATION_MODEL_ID: str | None = "gpt-4o-mini"
    EMBEDDING_MODEL_ID: str | None = "embed-multilingual-light-v3.0"
    EMBEDDING_MODEL_SIZE: int | None = 384
    INPUT_DAFAULT_MAX_CHARACTERS: int = 1024
    GENERATION_DAFAULT_MAX_TOKENS: int = 200
    GENERATION_DAFAULT_TEMPERATURE: float = 0.1

    VECTOR_DB_BACKEND: str = "QDRANT"
    VECTOR_DB_PATH: str = "qdrant_db"
    VECTOR_DB_DISTANCE_METHOD: str = "cosine"
    PRIMARY_LANG: str = "en"
    DEFAULT_LANG: str = "en"

    OCR_ENABLED: bool = True
    OCR_PROVIDER: OCRProviderEnum = OCRProviderEnum.TESSERACT
    OCR_FALLBACK_PROVIDER: OCRProviderEnum | None = None
    OCR_DEFAULT_LANGUAGE: str = "en+ar"
    OCR_SUPPORTED_LANGUAGES: list[Literal["en", "ar"]] = ["en", "ar"]
    OCR_TIMEOUT_SECONDS: PositiveInt = 60
    OCR_MIN_CONFIDENCE: float = Field(default=0.70, ge=0, le=1)
    OCR_DEVICE: str = "cpu"
    TESSERACT_CMD: str | None = None
    TESSERACT_LANGUAGES: str | None = None
    TESSERACT_PSM: int = Field(default=3, ge=1, le=13)
    TESSERACT_OEM: int = Field(default=1, ge=0, le=3)
    PADDLE_OCR_VERSION: str = "PP-OCRv5"
    PADDLE_USE_TEXTLINE_ORIENTATION: bool = True
    PADDLE_USE_DOC_ORIENTATION: bool = False
    PADDLE_USE_DOC_UNWARPING: bool = False
    PDF_RENDER_DPI: PositiveInt = 300
    PDF_MAX_OCR_PAGES: PositiveInt = 50
    IMAGE_MAX_PIXELS: PositiveInt = 16_000_000
    IMAGE_BLUR_THRESHOLD: float = Field(default=100, ge=0)
    IMAGE_CONTRAST_THRESHOLD: float = Field(default=40, ge=0)
    IMAGE_PREPROCESSING_ENABLED: bool = True
    IMAGE_ORIENTATION_DETECTION_ENABLED: bool = True
    IMAGE_PERSPECTIVE_CORRECTION_ENABLED: bool = True
    IMAGE_DESKEW_ENABLED: bool = True

    @model_validator(mode="after")
    def validate_languages(self):
        codes = self.OCR_DEFAULT_LANGUAGE.split("+")
        if any(code not in self.OCR_SUPPORTED_LANGUAGES for code in codes):
            raise ValueError("OCR_DEFAULT_LANGUAGE must use supported language codes")
        if self.OCR_PROVIDER == OCRProviderEnum.PADDLEOCR and len(codes) > 1:
            raise ValueError("Select a single language for PaddleOCR")
        return self

    @property
    def desktop(self):
        return self.AISTUDY_PROFILE == "desktop"

    @property
    def data_root(self) -> Path:
        if self.AISTUDY_DATA_DIR:
            return Path(self.AISTUDY_DATA_DIR).expanduser().resolve()
        if self.desktop:
            local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            return local.resolve() / "AIStudyAssistant"
        return SRC_ROOT / "assets"

    @property
    def documents(self) -> Path:
        return self.data_root / ("documents" if self.desktop else "files")

    def library_url(self, *, asynchronous=False) -> URL:
        if self.desktop:
            name = "sqlite+aiosqlite" if asynchronous else "sqlite"
            return URL.create(name, database=str(self.data_root / "library.sqlite3"))
        return self.database_url("postgresql+asyncpg" if asynchronous else "postgresql+psycopg")

    def database_url(self, driver: str) -> URL:
        return URL.create(
            driver, username=self.POSTGRES_USERNAME, password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST, port=self.POSTGRES_PORT, database=self.POSTGRES_MAIN_DATABASE,
        )


def get_settings():
    # A launched desktop process must never read a development checkout's keys.
    if os.getenv("AISTUDY_PROFILE") == "desktop":
        return Settings(_env_file=None)
    return Settings()
