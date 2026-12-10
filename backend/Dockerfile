FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MAATITRACE_MIGRATIONS_DIR=/app/migrations

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gdal-bin libgdal-dev libproj-dev libgeos-dev libnetcdf-dev libhdf5-dev libhdf4-alt-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY app ./app
COPY services ./services
COPY shared ./shared
COPY config ./config
COPY migrations ./migrations
COPY docs ./docs
COPY run.py .

# Runtime data, boundaries, manifests, and credentials are supplied by the
# deployment environment. Do not bake local .env files or raw archives into it.
EXPOSE 8017

CMD ["python", "run.py"]
