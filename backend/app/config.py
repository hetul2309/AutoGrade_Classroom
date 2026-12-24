from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str = "postgresql+asyncpg://grader:grader_password@localhost:5432/notebook_grader"

    # Auth / JWT
    SECRET_KEY: str = "change-this-in-production"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    ALGORITHM: str = "HS256"

    # LLM Settings
    LLM_PROVIDER: str = "gemini"  # "gemini" or "anthropic"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-flash-latest"
    ANTHROPIC_API_KEY: str = ""

    # Google OAuth
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    # Admin & Email / SMTP Settings (Supports both AutoGrade and Lekhak/Nodemailer conventions)
    ADMIN_EMAIL: str = ""
    ADMIN_PASS: str = ""
    ADMIN_PASSWORD: str = ""
    EMAIL_USER: str = ""
    EMAIL_PASS: str = ""
    SMTP_USER: str = ""
    SMTP_PASS: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    MAIL_FROM: str = ""
    FROM_EMAIL: str = ""

    # Cloud HTTP Email APIs (over port 443 HTTPS - bypasses Render SMTP port blocks)
    RESEND_API_KEY: str = ""
    RESEND_FROM: str = ""
    BREVO_API_KEY: str = ""
    BREVO_SENDER_EMAIL: str = ""

    # Cloudinary Storage
    CLOUDINARY_CLOUD_NAME: str = ""
    CLOUDINARY_API_KEY: str = ""
    CLOUDINARY_API_SECRET: str = ""
    CLOUDINARY_URL: str = ""

    # App
    ENVIRONMENT: str = "development"
    UPLOAD_DIR: str = "./uploads"
    MAX_UPLOAD_MB_NOTEBOOK: int = 10  # size limit for .ipynb submissions
    MAX_UPLOAD_MB_SOURCE: int = 1     # size limit for all other submissions
    MAX_SOURCE_CHARS: int = 60000     # source files are cut to this length before grading

    # Copy detection: source files at or above this score are flagged for review
    SIMILARITY_THRESHOLD_SOURCE: float = 0.85

    # Security scan: score at or above this is flagged; longer texts are not scored
    SECURITY_SCAN_THRESHOLD: float = 0.5
    SECURITY_SCAN_MAX_CHARS: int = 400000

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )



@lru_cache
def get_settings() -> Settings:
    return Settings()
