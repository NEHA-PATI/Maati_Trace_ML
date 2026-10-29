"""Scientific standardization package.

The Windows PostgreSQL installer may set PROJ_LIB globally to PostGIS's older
database. Rasterio must use the PROJ database shipped with pyproj instead.
"""

import os
from pathlib import Path

try:
    # Rasterio wheels ship a GDAL/PROJ pair. Prefer that matching database on
    # Windows, where PostgreSQL/PostGIS can set a conflicting global PROJ_LIB.
    import rasterio
    _rasterio_data = Path(rasterio.__file__).resolve().parent
    _proj_data = _rasterio_data / "proj_data"
    _gdal_data = _rasterio_data / "gdal_data"
    if (_proj_data / "proj.db").is_file():
        os.environ["PROJ_DATA"] = str(_proj_data)
        os.environ["PROJ_LIB"] = str(_proj_data)
    if _gdal_data.is_dir():
        os.environ["GDAL_DATA"] = str(_gdal_data)
except Exception:
    # A later driver/doctor command reports missing geospatial runtime data.
    pass

__version__ = "2.0.0"
