"""The single FastAPI composition point for the ML backend."""

import logging
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from services.acquisition.api import router as acquisition_router
from services.lakehouse_inventory_service.api import router as inventory_router
from services.scientific_standardization_service.router import router as scientific_router
from services.h3_observation_lakehouse_service.maati_h3.api import app as h3_app
from services.feature_engineering_service.maati_features.api import admin_router as feature_admin_router
from services.label_evidence_service.maati_labels.api import admin_router as label_admin_router
from shared.config.settings import settings
from shared.observability.logging import configure_logging

configure_logging()
LOG = logging.getLogger(__name__)

app = FastAPI(title="Maati Trace ML API", version="0.1.0")
app.include_router(acquisition_router)
app.include_router(inventory_router)
app.include_router(scientific_router)
app.include_router(h3_app.router)
app.include_router(feature_admin_router)
app.include_router(label_admin_router)


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    """Return liveness without requiring the database or external providers."""
    LOG.debug("health_check status=ok")
    return {"status": "ok"}


@app.get("/ready", tags=["health"])
def ready() -> dict[str, str]:
    """Readiness probe: the API is ready only when its control database is reachable."""
    try:
        import psycopg
        with psycopg.connect(settings.acquisition_database_url, connect_timeout=3) as db:
            with db.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
    except Exception as exc:
        LOG.warning("readiness_check_failed error=%s", exc)
        raise HTTPException(status_code=503, detail="control database is unavailable") from exc
    return {"status": "ready"}
