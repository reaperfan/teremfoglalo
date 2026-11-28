"""A vezérlő beállításai környezeti változókból (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent


def _optional_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass(frozen=True)
class MaintenanceSettings:
    """Vezérlőbeállítások. Titkot (API-kulcs, token) soha nem naplózunk."""

    render_api_key: str
    render_api_base: str
    owner_id: str
    backend_service_id: str
    backend_url: str
    maintenance_token: str
    source_postgres_id: str
    check_interval_seconds: int
    expiry_threshold_days: int
    planned_maintenance_at: datetime | None
    new_db_plan: str
    new_db_region: str
    new_db_version: str
    new_db_name_prefix: str
    ip_allow_cidr: str
    verify_database_url: str
    data_dir: Path
    http_timeout: float
    max_retries: int
    wait_timeout_seconds: int
    poll_interval_seconds: float

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def state_dir(self) -> Path:
        return self.data_dir / "state"

    @property
    def approval_file(self) -> Path:
        return self.data_dir / "approval.json"


def load_settings() -> MaintenanceSettings:
    """Beállítások beolvasása."""
    data_dir = Path(os.getenv("MAINT_DATA_DIR", str(ROOT / "maintenance_data")))
    return MaintenanceSettings(
        render_api_key=os.getenv("RENDER_API_KEY", ""),
        render_api_base=os.getenv("RENDER_API_BASE", "https://api.render.com/v1"),
        owner_id=os.getenv("RENDER_OWNER_ID", ""),
        backend_service_id=os.getenv("RENDER_BACKEND_SERVICE_ID", ""),
        backend_url=os.getenv("MAINT_BACKEND_URL", os.getenv("BACKEND_URL", "http://127.0.0.1:8000")),
        maintenance_token=os.getenv("MAINTENANCE_TOKEN", ""),
        source_postgres_id=os.getenv("RENDER_POSTGRES_ID", ""),
        check_interval_seconds=int(os.getenv("MAINT_CHECK_INTERVAL_SECONDS", "300")),
        expiry_threshold_days=int(os.getenv("MAINT_EXPIRY_THRESHOLD_DAYS", "5")),
        planned_maintenance_at=_optional_datetime(os.getenv("MAINT_PLANNED_AT")),
        new_db_plan=os.getenv("MAINT_NEW_DB_PLAN", "free"),
        new_db_region=os.getenv("MAINT_NEW_DB_REGION", "frankfurt"),
        new_db_version=os.getenv("MAINT_NEW_DB_VERSION", "16"),
        new_db_name_prefix=os.getenv("MAINT_NEW_DB_PREFIX", "teremfoglalo-db"),
        ip_allow_cidr=os.getenv("MAINT_IP_ALLOW_CIDR", "0.0.0.0/0"),
        verify_database_url=os.getenv(
            "MAINT_VERIFY_DATABASE_URL", f"sqlite:///{(data_dir / 'verify.db').as_posix()}"
        ),
        data_dir=data_dir,
        http_timeout=float(os.getenv("MAINT_HTTP_TIMEOUT", "20")),
        max_retries=int(os.getenv("MAINT_MAX_RETRIES", "4")),
        wait_timeout_seconds=int(os.getenv("MAINT_WAIT_TIMEOUT_SECONDS", "900")),
        poll_interval_seconds=float(os.getenv("MAINT_POLL_INTERVAL_SECONDS", "10")),
    )
