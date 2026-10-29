"""ML backend settings using the same PostgreSQL variable names as Backend 1."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8017
    app_workers: int = 1
    log_level: str = "INFO"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "maati_ml"
    postgres_user: str = "postgres"
    postgres_password: str = ""
    ml_service_key: str = ""
    ml_service_key_current: str = ""
    ml_service_key_previous: str = ""
    maati_acq_registry: str = "./services/acquisition/config/sources.yaml"
    maati_acq_manifest: str = ""
    maati_acq_boundaries: str = "./data/boundaries"
    maati_acq_storage_mode: str = "local"
    maati_acq_local_root: str = "./data/raw"
    maati_acq_s3_bucket: str = ""
    maati_acq_s3_prefix: str = "maatitrace"
    maati_acq_s3_region: str = "ap-south-1"
    maati_acq_s3_endpoint_url: str = ""
    maati_acq_s3_force_path_style: bool = False
    inventory_postgres_db: str = "maatitrace_ml"
    inventory_storage_uri_value: str = Field(default="", validation_alias="INVENTORY_STORAGE_URI")
    inventory_policy_version: str = "phase2a-v1"
    science_manifest_directory: str = "./data/processed/manifests"
    science_output_directory: str = "./data/processed/scientific"
    science_cache_directory: str = "./data/processed/cache"
    science_input_roots_json: str = "[]"
    science_build_id: str = "development"
    science_output_s3_uri: str = ""

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def acquisition_database_url(self) -> str:
        """Return the psycopg-compatible PostgreSQL URL for the ML database."""
        if not self.postgres_password:
            raise RuntimeError("POSTGRES_PASSWORD is required for database operations")
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def acquisition_storage_uri(self) -> str:
        """Default archive URI selected by deployment configuration."""
        mode = self.maati_acq_storage_mode.strip().lower()
        if mode == "local":
            return Path(self.maati_acq_local_root).resolve().as_uri()
        if mode == "s3":
            if not self.maati_acq_s3_bucket.strip():
                raise RuntimeError("MAATI_ACQ_S3_BUCKET is required when storage mode is s3")
            prefix = self.maati_acq_s3_prefix.strip("/")
            return f"s3://{self.maati_acq_s3_bucket}/{prefix}" if prefix else f"s3://{self.maati_acq_s3_bucket}"
        raise RuntimeError("MAATI_ACQ_STORAGE_MODE must be local or s3")

    @property
    def inventory_database_url(self) -> str:
        if not self.postgres_password:
            raise RuntimeError("POSTGRES_PASSWORD is required for inventory operations")
        return (f"postgresql://{self.postgres_user}:{self.postgres_password}"
                f"@{self.postgres_host}:{self.postgres_port}/{self.inventory_postgres_db}")

    @property
    def inventory_storage_uri(self) -> str:
        return self.inventory_storage_uri_value or self.acquisition_storage_uri


settings = Settings()
