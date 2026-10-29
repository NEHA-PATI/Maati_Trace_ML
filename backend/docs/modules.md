# Module ownership

| Module | Owner | Entry point | Status |
|---|---|---|---|
| `services/acquisition` | Historical dataset discovery, cataloging, storage, and job control | `services.acquisition.api.router`, `services.acquisition.cli` | Implemented from Phase 1 prototype |
| `shared/observability` | JSON stdout logs shared by API and workers | `configure_logging` | Implemented |
| `app` | One FastAPI composition and health endpoint | `app.main:app` | Implemented |

Feature extraction, prediction models, training, and farm aggregation remain explicitly unimplemented extension points. They are not started as pretend services or loaded by the API.
