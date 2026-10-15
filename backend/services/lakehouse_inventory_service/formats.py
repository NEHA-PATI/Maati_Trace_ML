from __future__ import annotations

import csv
import gzip
import json
import zipfile
from pathlib import Path
from typing import Any


class FormatInspectionError(Exception):
    pass


def inspect_path(path: Path, media_type: str | None = None) -> tuple[str, dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix in {".json", ".geojson"} or media_type == "application/json":
        value = json.loads(path.read_text(encoding="utf-8"))
        return "json", {"top_level": type(value).__name__}
    if suffix == ".csv" or media_type == "text/csv":
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            header = next(reader, [])
        return "csv", {"columns": header[:100]}
    if suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if any(member.file_size > 2 * 1024 * 1024 * 1024 for member in members):
                raise FormatInspectionError("ZIP member exceeds bounded inspection limit")
            return "zip", {"members": [member.filename for member in members[:500]], "member_count": len(members)}
    if suffix == ".gz":
        with gzip.open(path, "rb") as handle:
            sample = handle.read(4096)
        return "gzip", {"decompressed_sample_bytes": len(sample)}
    if suffix in {".tif", ".tiff", ".nc", ".h5", ".hdf", ".hdf5"}:
        try:
            from osgeo import gdal
        except ImportError:
            return suffix.removeprefix("."), {"inspection": "driver_unavailable", "size_bytes": path.stat().st_size}
        dataset = gdal.Open(str(path), gdal.GA_ReadOnly)
        if dataset is None:
            raise FormatInspectionError("GDAL could not open the file")
        transform = dataset.GetGeoTransform(can_return_null=True)
        projection = dataset.GetProjectionRef() or None
        return suffix.removeprefix("."), {
            "width": dataset.RasterXSize,
            "height": dataset.RasterYSize,
            "bands": dataset.RasterCount,
            "crs": projection,
            "transform": list(transform) if transform else None,
        }
    return suffix.removeprefix(".") or "binary", {"inspection": "extension_only", "size_bytes": path.stat().st_size}
