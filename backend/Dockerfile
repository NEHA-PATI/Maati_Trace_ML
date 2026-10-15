FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY app ./app
COPY services ./services
COPY shared ./shared
COPY migrations ./migrations
COPY docs ./docs
COPY run.py .

# Runtime data, boundaries, manifests, and credentials are supplied by the
# deployment environment. Do not bake local .env files or raw archives into it.
EXPOSE 8017

CMD ["python", "run.py"]
