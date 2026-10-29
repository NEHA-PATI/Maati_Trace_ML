from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def _s3_location(directory: str | Path):
    parsed = urlparse(str(directory))
    if parsed.scheme != "s3":
        return None
    from .storage import s3_client
    return s3_client(), parsed.netloc, parsed.path.strip("/")


def _safe_district(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    if not normalized:
        raise ValueError("district must contain letters or numbers")
    return normalized


def _coordinates(value: Any):
    if isinstance(value, (list, tuple)):
        if len(value) >= 2 and all(isinstance(v, (int, float)) for v in value[:2]):
            yield float(value[0]), float(value[1])
        else:
            for child in value:
                yield from _coordinates(child)


def _geometry_bbox(geometry: dict[str, Any]) -> list[float]:
    if not isinstance(geometry, dict) or geometry.get("type") == "GeometryCollection":
        if geometry and geometry.get("geometries"):
            points = [point for child in geometry["geometries"] for point in _coordinates(child.get("coordinates", []))]
        else:
            points = []
    else:
        points = list(_coordinates(geometry.get("coordinates", [])))
    if not points:
        raise ValueError("boundary geometry has no coordinates")
    west, east = min(p[0] for p in points), max(p[0] for p in points)
    south, north = min(p[1] for p in points), max(p[1] for p in points)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("boundary coordinates must be EPSG:4326 longitude/latitude")
    return [west, south, east, north]


def _geojson_bbox(document: dict[str, Any]) -> list[float]:
    kind = document.get("type")
    if kind == "FeatureCollection":
        features = document.get("features") or []
        if not features:
            raise ValueError("boundary FeatureCollection is empty")
        boxes = [_geojson_bbox(feature) for feature in features]
        return [min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)]
    if kind == "Feature":
        return _geometry_bbox(document.get("geometry") or {})
    return _geometry_bbox(document)


def list_boundaries(directory: str | Path) -> list[str]:
    location = _s3_location(directory)
    if location:
        client, bucket, prefix = location
        response = client.list_objects_v2(Bucket=bucket, Prefix=prefix + ("/" if prefix else ""))
        return sorted(Path(obj["Key"]).name.removesuffix("_boundary.geojson")
                      for obj in response.get("Contents", [])
                      if Path(obj["Key"]).name.endswith("_boundary.geojson"))
    root = Path(directory)
    return sorted(path.stem.removesuffix("_boundary") for path in root.glob("*_boundary.geojson"))


def resolve_boundary(district: str, directory: str | Path) -> dict[str, Any]:
    key = _safe_district(district)
    location = _s3_location(directory)
    if location:
        client, bucket, prefix = location
        object_key = "/".join(filter(None, [prefix, f"{key}_boundary.geojson"]))
        try:
            raw = client.get_object(Bucket=bucket, Key=object_key)["Body"].read()
        except Exception as exc:
            raise ValueError(f"No boundary file found for district '{district}'") from exc
        display_path = f"s3://{bucket}/{object_key}"
    else:
        file_path = Path(directory) / f"{key}_boundary.geojson"
        if not file_path.is_file():
            raise ValueError(f"No boundary file found for district '{district}'")
        raw = file_path.read_bytes()
        display_path = str(file_path)
    try:
        document = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid GeoJSON boundary: {key}_boundary.geojson") from exc
    bbox = _geojson_bbox(document)
    digest = hashlib.sha256(raw).hexdigest()
    return {"district": key, "path": display_path, "bbox": bbox,
            "boundary_version": f"sha256:{digest}", "geometry_type": document.get("type")}


def normalize_request(data: dict[str, Any], directory: str | Path) -> dict[str, Any]:
    request = dict(data)
    district = request.get("district")
    if district:
        boundary = resolve_boundary(str(district), directory)
        if "bbox" in request and [float(v) for v in request["bbox"]] != boundary["bbox"]:
            raise ValueError("supplied bbox does not match the selected district boundary")
        request["area_id"] = boundary["district"]
        request["bbox"] = boundary["bbox"]
        request["boundary_version"] = boundary["boundary_version"]
    if not request.get("area_id") or not request.get("bbox") or not request.get("boundary_version"):
        raise ValueError("provide district or area_id, bbox, and boundary_version")
    if not request.get("storage_uri"):
        from shared.config.settings import settings
        request["storage_uri"] = settings.acquisition_storage_uri
    return request
