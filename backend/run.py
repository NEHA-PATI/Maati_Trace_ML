"""Native API launcher with development/production mode switching."""

import uvicorn

from shared.config.settings import settings


def main() -> None:
    development = settings.app_env.lower() == "development"
    if settings.app_env.lower() not in {"development", "production"}:
        raise RuntimeError("APP_ENV must be development or production")

    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=development,
        workers=1 if development else max(1, settings.app_workers),
    )


if __name__ == "__main__":
    main()
