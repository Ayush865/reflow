from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every value can be set as REFLOW_<NAME>. Defaults match docker-compose.yml."""

    model_config = SettingsConfigDict(env_prefix="REFLOW_", extra="ignore")

    database_url: str = "postgresql+psycopg://reflow:reflow-local-only@postgres:5432/reflow"
    nessie_url: str = "http://nessie:19120"
    production_branch: str = "main"
    s3_endpoint: str = "http://minio:9000"
    s3_access_key: str = "reflowdev"
    s3_secret_key: str = "reflowdev-local-only"
    s3_region: str = "us-east-1"
    s3_bucket: str = "lakehouse"

    models_dir: Path = Path("/app/config/models")
    resource_profile: Path = Path("/app/config/resource-profiles/laptop.yaml")
    entrypoint_prefixes: tuple[str, ...] = ("reflow_demo.transforms.",)

    max_partitions_per_model: int = 3660
    warnings_block_publish: bool = False
    """When false, warnings must be acknowledged. When true, any failed WARNING blocks."""

    lease_seconds: float = 30
    heartbeat_seconds: float = 5
    poll_seconds: float = 1
    max_job_attempts: int = 3
    spark_master: str = "local[4]"
    spark_driver_memory: str = "2g"
    candidate_retention_days: int = 7

    demo_mode: bool = True
    """Enables seeding, simulated corrections and fault injection."""
    log_level: str = "INFO"
    cors_origins: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    """Host names the API answers to. There is no login, so this keeps other websites out."""


@lru_cache
def get_settings() -> Settings:
    return Settings()
