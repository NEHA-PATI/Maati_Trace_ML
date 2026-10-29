from __future__ import annotations

import csv
import gzip
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any


class FormatInspectionError(Exception):
    pass


def _xml_metadata(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()
    element_count = sum(1 for _ in root.iter())
    tag = root.tag.rsplit("}", 1)[-1]
    return {"root": tag, "namespace": root.tag.split("}", 1)[0][1:] if root.tag.startswith("{") else None,
            "element_count": element_count}


def _raster_metadata(path: Path, file_format: str) -> tuple[str, dict[str, Any]]:
    try:
        import rasterio
    except ImportError as exc:
        raise FormatInspectionError("Raster inspection driver unavailable") from exc
    try:
        with rasterio.open(path) as dataset:
            return file_format, {
                "width": dataset.width,
                "height": dataset.height,
                "bands": dataset.count,
                "crs": dataset.crs.to_string() if dataset.crs else None,
                "transform": list(dataset.transform.to_gdal()),
                "driver": dataset.driver,
            }
    except Exception as exc:
        raise FormatInspectionError(f"Raster driver could not open the file: {exc}") from exc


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
    if suffix in {".xml", ".safe"} or media_type in {"application/xml", "text/xml"}:
        return "xml" if suffix != ".safe" else "safe", _xml_metadata(path)
    if suffix in {".tif", ".tiff", ".jp2", ".img", ".vrt", ".bil", ".asc"}:
        try:
            from osgeo import gdal
        except ImportError:
            return _raster_metadata(path, suffix.removeprefix("."))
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
    if suffix in {".nc", ".nc4", ".h5", ".hdf", ".hdf4", ".hdf5"}:
        if suffix in {".nc", ".nc4"}:
            try:
                import xarray as xr
                with xr.open_dataset(path, decode_cf=False) as dataset:
                    return "netcdf", {"dimensions": {k: int(v) for k, v in dataset.sizes.items()},
                                       "variables": list(dataset.variables)[:500]}
            except Exception as exc:
                raise FormatInspectionError(f"NetCDF inspection failed: {exc}") from exc
        try:
            import h5py
            with h5py.File(path, "r") as dataset:
                return suffix.removeprefix("."), {"root_members": list(dataset.keys())[:500]}
        except Exception as exc:
            raise FormatInspectionError(f"HDF inspection failed: {exc}") from exc
    return suffix.removeprefix(".") or "binary", {"inspection": "extension_only", "size_bytes": path.stat().st_size}
