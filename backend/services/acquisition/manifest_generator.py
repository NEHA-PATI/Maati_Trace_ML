"""Generate and verify the seven HTTPS archive manifests.

This module deliberately contains only provider filename rules that have been
approved in the source documentation. It never discovers or guesses an
alternative archive path. ESA records must be supplied from an official portal
export because its release-specific download URLs are not stable filename
templates.
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml

LOG = logging.getLogger(__name__)
WORLD_BBOX = [-180.0, -60.0, 180.0, 60.0]
ASIA_BBOX = [25.0, -10.0, 180.0, 60.0]


def _days(start: date, end: date):
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def _asset(href: str, mime_type: str, record: dict) -> dict:
    value = {"href": href, "type": mime_type, "roles": ["data"]}
    if record.get("size_bytes") is not None:
        value["size_bytes"] = record["size_bytes"]
    if record.get("sha256"):
        value["sha256"] = record["sha256"]
    return value


def chirps_records(source: str, start: date, end: date) -> list[dict]:
    if source not in {"chirps_v3_prelim", "chirps_v3_final_rnl", "chirps_v3_final_sat"}:
        raise ValueError(f"Unsupported CHIRPS source: {source}")
    if source == "chirps_v3_prelim" and start < date.today() - timedelta(days=180):
        raise ValueError("chirps_v3_prelim is for recent operational data; use a final CHIRPS stream for historical backfills")
    stream = {
        "chirps_v3_prelim": ("prelim/sat", "prelim", "CHIRPS v3 preliminary daily satellite rainfall"),
        "chirps_v3_final_rnl": ("final/rnl", "rnl", "CHIRPS v3 final daily reanalysis rainfall"),
        "chirps_v3_final_sat": ("final/sat", "sat", "CHIRPS v3 final daily satellite rainfall"),
    }[source]
    records = []
    for current in _days(start, end):
        stamp = current.isoformat()
        filename = f"chirps-v3.0.{stream[1] if stream[1] != 'prelim' else 'prelim'}.{current:%Y.%m.%d}.tif"
        href = f"https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily/{stream[0]}/{current:%Y}/{filename}"
        record = {
            "provider": "Climate Hazards Center, UC Santa Barbara",
            "product": stream[2],
            "release": "v3.0",
            "id": filename,
            "version": "v3.0",
            "href": href,
            "bbox": WORLD_BBOX,
            "start": stamp,
            "end": stamp,
            "format": "GeoTIFF",
            "mime_type": "image/tiff",
            "size_bytes": None,
            "sha256": None,
            "license": "CHIRPS v3 provider licence; approval required",
            "redistribution": "pending_provider_terms_review",
            "verified_at": None,
            "approval_status": "pending",
        }
        record["assets"] = {"science": _asset(href, "image/tiff", record)}
        records.append(record)
    return records


def static_records() -> dict[str, list[dict]]:
    values = [
        ("hydrosheds_core", "HydroSHEDS", "HydroSHEDS v1.1 Asia void-filled DEM", "v1.1",
         "hyd_as_dem_15s.zip", "https://data.hydrosheds.org/file/hydrosheds-v1-dem/hyd_as_dem_15s.zip", "GeoTIFF ZIP"),
        ("hydrobasins", "HydroSHEDS", "HydroBASINS standard Asia levels 1-12", "v1c",
         "hybas_as_lev01-12_v1c.zip", "https://data.hydrosheds.org/file/hydrobasins/standard/hybas_as_lev01-12_v1c.zip", "Shapefile ZIP"),
        ("hydrorivers", "HydroSHEDS", "HydroRIVERS Asia", "v1.0",
         "HydroRIVERS_v10_as_shp.zip", "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_as_shp.zip", "Shapefile ZIP"),
    ]
    result = {}
    for key, provider, product, release, identifier, href, fmt in values:
        mime_type = "application/zip"
        record = {
            "provider": provider, "product": product, "release": release, "id": identifier,
            "version": release, "href": href, "bbox": ASIA_BBOX, "start": None, "end": None,
            "format": fmt, "mime_type": mime_type, "size_bytes": None, "sha256": None,
            "license": "HydroSHEDS license agreement; approval required",
            "redistribution": "pending_provider_terms_review", "verified_at": None,
            "approval_status": "pending", "assets": {"science": _asset(href, mime_type, {})},
        }
        result[key] = [record]
    return result


def load_esa_records(path: str | Path) -> list[dict]:
    document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    records = document.get("esa_cci_landcover", document) if isinstance(document, dict) else document
    if not isinstance(records, list) or not records:
        raise ValueError("ESA input must be a non-empty list or an esa_cci_landcover mapping")
    return records


def _headers(url: str) -> dict:
    last_error = None
    for attempt in range(1, 4):
        request = Request(url, headers={"User-Agent": "MaatiTrace-Acquisition-Manifest/1.0"}, method="HEAD")
        try:
            with urlopen(request, timeout=90) as response:
                return {"status": response.status, **{key.lower(): value for key, value in response.headers.items()}}
        except HTTPError as exc:
            # Some scientific repositories reject HEAD. A one-byte ranged GET
            # still proves that the exact object exists without downloading it.
            if exc.code not in {400, 403, 405, 501}:
                raise
            request = Request(url, headers={"Range": "bytes=0-0", "User-Agent": "MaatiTrace-Acquisition-Manifest/1.0"})
            with urlopen(request, timeout=90) as response:
                return {"status": response.status, **{key.lower(): value for key, value in response.headers.items()}}
        except (URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(2 ** (attempt - 1))
    raise RuntimeError(f"verification network failure after 3 attempts: {last_error}")


def verify_record(record: dict, hash_files: bool = False) -> dict:
    href = record.get("href")
    if not isinstance(href, str) or not href.startswith("https://"):
        raise ValueError(f"Manifest record has no HTTPS href: {record.get('id')}")
    headers = _headers(href)
    if int(headers.get("status", 0)) not in {200, 206}:
        raise RuntimeError(f"Unexpected HTTP status {headers.get('status')} for {href}")
    content_type = headers.get("content-type", "").split(";", 1)[0].lower()
    expected_type = str(record.get("mime_type", "application/octet-stream")).lower()
    if content_type and expected_type not in content_type and content_type not in {"application/octet-stream", "binary/octet-stream"}:
        raise RuntimeError(f"Content-Type mismatch for {href}: expected {expected_type}, got {content_type}")
    length = headers.get("content-length")
    if length and headers.get("content-range"):
        # Range responses report the selected byte count, not the full object.
        content_range = headers["content-range"].rsplit("/", 1)[-1]
        if content_range.isdigit():
            length = content_range
    if length and length.isdigit():
        record["size_bytes"] = int(length)
    if hash_files:
        digest = hashlib.sha256()
        with tempfile.NamedTemporaryFile(prefix="maati-manifest-", delete=True) as temporary:
            request = Request(href, headers={"User-Agent": "MaatiTrace-Acquisition-Manifest/1.0"})
            with urlopen(request, timeout=300) as response:
                while chunk := response.read(8 * 1024 * 1024):
                    digest.update(chunk)
                    temporary.write(chunk)
        record["sha256"] = digest.hexdigest()
    from datetime import datetime, timezone
    record["verified_at"] = datetime.now(timezone.utc).date().isoformat()
    for asset in record.get("assets", {}).values():
        asset["href"] = record["href"]
        asset["type"] = record["mime_type"]
    return record


def validate_candidate(record: dict):
    required = {"provider", "product", "release", "id", "version", "href", "bbox",
                "format", "mime_type", "license", "redistribution", "assets"}
    missing = sorted(field for field in required if not record.get(field))
    if missing:
        raise ValueError(f"Manifest record {record.get('id', '<unknown>')} missing: {', '.join(missing)}")
    if not isinstance(record["bbox"], list) or len(record["bbox"]) != 4:
        raise ValueError(f"Manifest record {record['id']} has invalid bbox")
    if not str(record["href"]).startswith("https://"):
        raise ValueError(f"Manifest record {record['id']} requires an HTTPS href")
    if not isinstance(record["assets"], dict) or not record["assets"]:
        raise ValueError(f"Manifest record {record['id']} requires assets")


def build_manifest(sources: list[str], start: date | None, end: date | None, esa_path: str | None,
                   verify: bool, hash_files: bool, approve: bool) -> dict:
    result: dict[str, list[dict]] = {}
    static = static_records()
    for source in sources:
        if source.startswith("chirps_"):
            if not start or not end:
                raise ValueError("--start and --end are required for CHIRPS generation")
            records = chirps_records(source, start, end)
        elif source in static:
            records = static[source]
        elif source == "esa_cci_landcover":
            if not esa_path:
                raise ValueError("ESA requires --esa-records exported from the official ESA portal")
            records = load_esa_records(esa_path)
        else:
            raise ValueError(f"Unsupported manifest source: {source}")
        for record in records:
            validate_candidate(record)
            record["approval_status"] = "pending"
            if verify:
                try:
                    verify_record(record, hash_files)
                except Exception as exc:
                    record["verification_error"] = str(exc)
                    LOG.warning("manifest_record_verification_failed id=%s error=%s", record["id"], exc)
            if approve:
                if not verify:
                    raise ValueError("--approve requires --verify")
                if record.get("verification_error"):
                    raise ValueError(f"Cannot approve unverified record {record['id']}: {record['verification_error']}")
                record["approval_status"] = "approved"
        result[source] = records
    return result


def write_manifest(path: str | Path, manifest: dict, force: bool = False):
    destination = Path(path)
    if destination.exists() and not force:
        raise FileExistsError(f"Refusing to overwrite existing manifest: {destination}; use --force")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")

