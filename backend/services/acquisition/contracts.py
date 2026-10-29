from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import yaml


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def load_registry(path: str | Path) -> dict[str, Any]:
    content = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if content.get("schema_version") != 1 or not isinstance(content.get("sources"), dict):
        raise ValueError("Unsupported or empty source registry")
    for key, source in content["sources"].items():
        if source.get("adapter") not in {"stac", "cmr", "cds", "wcs", "forecast", "https_archive"}:
            raise ValueError(f"Unsupported adapter for {key}")
        if source.get("adapter") == "https_archive" and source.get("mode") != "manifest_required":
            raise ValueError(f"Archive {key} requires an explicit validated URL manifest")
    return content


@dataclass(frozen=True)
class Job:
    area_id: str
    boundary_version: str
    bbox: tuple[float, float, float, float]
    start: date
    end: date
    sources: tuple[str, ...]
    mode: str = "retrospective"
    storage_uri: str = "file:///tmp/maatitrace-acquisition"
    stage: str = "archive"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Job":
        bbox = tuple(float(v) for v in data["bbox"])
        if len(bbox) != 4 or not (-180 <= bbox[0] < bbox[2] <= 180) or not (-90 <= bbox[1] < bbox[3] <= 90):
            raise ValueError("bbox must be west,south,east,north in EPSG:4326")
        start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
        if start > end or end > datetime.now(timezone.utc).date():
            raise ValueError("Invalid or future date window")
        sources = tuple(data["sources"])
        if not str(data.get("area_id", "")).strip() or not str(data.get("boundary_version", "")).strip():
            raise ValueError("area_id and immutable boundary_version are required")
        if not sources or len(sources) != len(set(sources)):
            raise ValueError("Choose distinct source keys")
        mode = data.get("mode", "retrospective")
        if mode not in {"retrospective", "as_issued"}:
            raise ValueError("mode must be retrospective or as_issued")
        stage = data.get("stage", "archive")
        if stage not in {"catalog_only", "archive"}:
            raise ValueError("stage must be catalog_only or archive")
        uri = data.get("storage_uri", "file:///tmp/maatitrace-acquisition")
        if not uri.startswith(("file://", "s3://")):
            raise ValueError("storage_uri must be file:// or s3://")
        return cls(str(data["area_id"]), str(data["boundary_version"]), bbox, start, end,
                   sources, mode, uri, stage)

    def asdict(self) -> dict[str, Any]:
        return {"area_id": self.area_id, "boundary_version": self.boundary_version,
                "bbox": list(self.bbox), "start": self.start.isoformat(), "end": self.end.isoformat(),
                "sources": list(self.sources), "mode": self.mode, "storage_uri": self.storage_uri,
                "stage": self.stage}


def _windows(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    current = start
    while current <= end:
        stop = min(end, current + timedelta(days=days - 1))
        yield current, stop
        current = stop + timedelta(days=1)


def _tiles(bbox: tuple[float, float, float, float], width: float) -> Iterator[list[float]]:
    """Global-grid-aligned tiles keep overlaps across district jobs stable."""
    w, s, e, n = bbox
    for ix in range(math.floor(w / width), math.ceil(e / width)):
        for iy in range(math.floor(s / width), math.ceil(n / width)):
            tile = [max(w, round(ix * width, 8)), max(s, round(iy * width, 8)),
                    min(e, round((ix + 1) * width, 8)), min(n, round((iy + 1) * width, 8))]
            if tile[0] < tile[2] and tile[1] < tile[3]:
                yield tile


def iter_plan(job: Job, registry: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for key in job.sources:
        if key not in registry["sources"]:
            raise ValueError(f"Unknown source: {key}")
        src = registry["sources"][key]
        if job.mode == "as_issued" and not src.get("verified_original_issue_time"):
            raise ValueError(f"{key} cannot assert as-issued history without verified publication timestamps")
        if src.get("adapter") == "forecast" and (job.start != datetime.now(timezone.utc).date() or job.end != datetime.now(timezone.utc).date()):
            raise ValueError("Archived forecast runs require a separately verified issued-run provider")
        first = max(job.start, date.fromisoformat(src.get("earliest", "1900-01-01")))
        last = min(job.end, date.fromisoformat(src.get("latest", "9999-12-31")))
        if src.get("static"):
            windows = [(first, first)] if first <= last else []
        elif src.get("cadence") == "annual" and first <= last:
            windows = [(date(year, 1, 1), date(year, 12, 31)) for year in range(first.year, last.year + 1)]
        elif first <= last:
            days = 1 if src["adapter"] == "cds" else int(registry["defaults"]["time_chunk_days"])
            windows = list(_windows(first, last, days))
        else:
            windows = []
        for tile in _tiles(job.bbox, float(registry["defaults"]["spatial_bbox_degrees"])):
          for a, b in windows:
            base = {"source": key, "adapter": src["adapter"], "bbox": tile,
                    "area_id": job.area_id, "boundary_version": job.boundary_version,
                    "start": a.isoformat(), "end": b.isoformat(), "mode": job.mode,
                    "registry_hash": fingerprint(src), "source_config": src}
            chunks = [None]
            if src["adapter"] == "cds":
                n = src.get("cds_variable_chunk", 8)
                chunks = [src["variables"][i:i+n] for i in range(0, len(src["variables"]), n)]
            elif src["adapter"] == "wcs":
                chunks = [dict(property=p, depth=d, statistic=s)
                          for p in src["properties"] for d in src.get("special_depths", {}).get(p, src["depths"])
                          for s in src["statistics"]]
            for chunk in chunks:
                item = {**base, "selection": chunk}
                item["shard_id"] = fingerprint(item)[:32]
                yield item


def plan(job: Job, registry: dict[str, Any]) -> list[dict[str, Any]]:
    """Materialize small previews/tests; production submission streams iter_plan."""
    return list(iter_plan(job, registry))
