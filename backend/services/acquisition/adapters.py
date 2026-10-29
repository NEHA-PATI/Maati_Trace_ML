from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urljoin, urlencode
from urllib.request import Request, urlopen

from .contracts import fingerprint
from .http import get_json


def _iso_window(shard: dict) -> str:
    stop = date.fromisoformat(shard["end"]) + timedelta(days=1)
    return f'{shard["start"]}T00:00:00Z/{stop.isoformat()}T00:00:00Z'


def stac_items(shard: dict, source: dict):
    endpoint = source["endpoint"].rstrip("/")
    url, method = endpoint + "/search", "POST"
    body = {"collections": [source["collection"]], "bbox": shard["bbox"],
            "limit": 100}
    if not source.get("static"):
        body["datetime"] = _iso_window(shard)
    seen: set[str] = set()
    while True:
        page = fingerprint([url, method, body])
        if page in seen:
            raise RuntimeError("STAC pagination loop")
        seen.add(page)
        result, _ = get_json(url, method=method, body=body if method == "POST" else None)
        for item in result.get("features", []):
            yield item
        next_links = [link for link in result.get("links", []) if link.get("rel") == "next"]
        if not next_links:
            return
        link = next_links[0]
        url = urljoin(url, link["href"])
        method = link.get("method", "GET").upper()
        if method == "POST":
            body = {**body, **link.get("body", {})} if link.get("merge") else link.get("body")
            if not body:
                raise RuntimeError("POST next link without body")
        else:
            body = None


def _cmr_data_links(entry: dict) -> dict:
    assets = {}
    for link in entry.get("links") or []:
        href = link.get("href", "")
        if not href or link.get("inherited") or "browse" in href.lower():
            continue
        if "data#" not in link.get("rel", "") and "enclosure" not in link.get("rel", ""):
            continue
        if "opendap" in href.lower() or "metadata.xml" in href.lower():
            continue
        assets[f"data_{len(assets)+1}"] = {"href": href, "type": link.get("type"),
                                           "roles": ["data"], "title": link.get("title")}
    return assets


def cmr_items(shard: dict, source: dict):
    bbox = ",".join(map(str, shard["bbox"]))
    params = {"short_name": source["short_name"], "version": source["version"],
              "bounding_box": bbox, "temporal": f'{shard["start"]}T00:00:00Z,{shard["end"]}T23:59:59Z',
              "page_size": 2000, "sort_key[]": "start_date"}
    token = os.getenv("EARTHDATA_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    page = 1
    while True:
        result, _ = get_json(source["endpoint"], {**params, "page_num": page}, headers=headers)
        entries = result.get("feed", {}).get("entry", [])
        for raw in entries:
            if raw.get("version_id") and raw["version_id"].lstrip("0") != source["version"].lstrip("0"):
                raise RuntimeError("CMR returned an unexpected product version")
            yield {"type": "Feature", "id": raw.get("id") or raw.get("producer_granule_id"),
                   "collection": source["short_name"],
                   "properties": {"datetime": raw.get("time_start"), "start_datetime": raw.get("time_start"),
                                  "end_datetime": raw.get("time_end"), "version": raw.get("version_id")},
                   "geometry": None,
                   "assets": _cmr_data_links(raw), "native_record": raw}
        if len(entries) < params["page_size"]:
            break
        page += 1


def cds_items(shard: dict, source: dict):
    day = date.fromisoformat(shard["start"])
    selection = {"variable": shard["selection"], "year": [str(day.year)],
                 "month": [f"{day.month:02d}"], "day": [f"{day.day:02d}"],
                 "time": [f"{hour:02d}:00" for hour in range(24)],
                 "area": [shard["bbox"][3], shard["bbox"][0], shard["bbox"][1], shard["bbox"][2]],
                 "data_format": "grib", "download_format": "unarchived"}
    id_ = fingerprint([source["dataset"], selection])
    yield {"id": id_, "collection": source["dataset"],
           "properties": {"datetime": day.isoformat() + "T00:00:00Z", "period_end": shard["end"]},
           "bbox": shard["bbox"], "assets": {"grib": {"roles": ["data"], "type": "application/x-grib",
                        "retrieve": {"adapter": "cds", "dataset": source["dataset"], "request": selection}}}}


def wcs_items(shard: dict, source: dict):
    selection = shard["selection"]
    prop, depth, stat = selection["property"], selection["depth"], selection["statistic"]
    layer = f"{prop}_{depth}_{stat}"
    endpoint = source["endpoint_template"].format(property=prop)
    if layer not in _wcs_coverages(endpoint, source["wcs_version"]):
        raise RuntimeError(f"SoilGrids advertised no coverage {layer}")
    request = {"SERVICE": "WCS", "VERSION": source["wcs_version"], "REQUEST": "GetCoverage",
               "COVERAGEID": layer, "FORMAT": "GEOTIFF_INT16", "SUBSET": [
                   f"Long({shard['bbox'][0]},{shard['bbox'][2]})",
                   f"Lat({shard['bbox'][1]},{shard['bbox'][3]})"],
               "SUBSETTINGCRS": "http://www.opengis.net/def/crs/EPSG/0/4326",
               "OUTPUTCRS": "http://www.opengis.net/def/crs/EPSG/0/4326"}
    yield {"id": fingerprint([endpoint, request]), "collection": "soilgrids-v2",
           "properties": {"layer": layer, "statistic": stat, "depth": depth, "property": prop},
           "bbox": shard["bbox"], "assets": {layer: {"roles": ["data"], "type": "image/tiff",
               "retrieve": {"adapter": "wcs", "endpoint": endpoint, "params": request}}}}


@lru_cache(maxsize=64)
def _wcs_coverages(endpoint: str, version: str) -> set[str]:
    params = urlencode({"SERVICE": "WCS", "VERSION": version, "REQUEST": "GetCapabilities"})
    with urlopen(Request(endpoint + "&" + params,
                         headers={"User-Agent": "MaatiTrace-Acquisition/0.1"}), timeout=90) as response:
        root = ET.fromstring(response.read())
    if root.tag.lower().endswith("exceptionreport"):
        raise RuntimeError("WCS capabilities returned an exception")
    return {element.text.strip() for element in root.iter()
            if element.tag.rsplit("}", 1)[-1] in {"CoverageId", "Identifier"} and element.text}


def archive_items(shard: dict, source: dict, manifests: dict):
    entries = manifests.get(shard["source"])
    if not entries:
        raise ValueError(f"No signed-off source manifest for {shard['source']}; acquisition blocked")
    for record in entries:
        if not all(field in record for field in ("id", "version", "assets")) or not record["assets"]:
            raise ValueError(f"Invalid manifest record in {shard['source']}")
        for asset in record["assets"].values():
            if not asset.get("href", "").startswith("https://"):
                raise ValueError(f"Manifest {shard['source']} requires HTTPS asset URLs")
        # A source manifest maps native product files and AOI intersecting tiles; it is not a URL guess.
        if not source.get("static") and record.get("start") and record["start"] > shard["end"]:
            continue
        if not source.get("static") and record.get("end") and record["end"] < shard["start"]:
            continue
        if record.get("bbox"):
            w,s,e,n = record["bbox"]
            a,b,c,d = shard["bbox"]
            if e < a or c < w or n < b or d < s:
                continue
        item = {"id": record["id"], "collection": shard["source"],
                "properties": {"datetime": record.get("start"), "end_datetime": record.get("end"),
                               "version": record["version"]}, "bbox": record.get("bbox", shard["bbox"]),
                "assets": {name: {**asset, "_manifest": {
                    "size_bytes": record.get("size_bytes"),
                    "sha256": record.get("sha256"),
                    "mime_type": record.get("mime_type"),
                }} for name, asset in record["assets"].items()},
                "native_record": record}
        yield item


def forecast_items(shard: dict, source: dict):
    if source.get("mode") != "live_only":
        raise ValueError("Forecast source requires a verified run archive")
    north, west, south, east = shard["bbox"][3], shard["bbox"][0], shard["bbox"][1], shard["bbox"][2]
    coords = {"latitude": (north + south) / 2, "longitude": (west + east) / 2}
    params = {**coords, "timezone": "UTC", "hourly": ",".join(source["variables"]), "forecast_days": 7}
    response, headers = get_json(source["endpoint"], params=params)
    obtained = datetime.now(timezone.utc).isoformat()
    item_id = fingerprint([shard["source"], obtained, response])
    yield {"id": item_id, "collection": shard["source"],
           "properties": {"datetime": obtained, "retrieved_at": obtained,
                          "provider_date_header": headers.get("Date"),
                          "model_issue_at": None, "is_issued_run_archive": False},
           "bbox": shard["bbox"], "assets": {"response": {"roles": ["data"],
               "type": "application/json", "inline": response}}}


def discover(shard: dict, registry: dict, manifests: dict | None = None):
    source = registry["sources"][shard["source"]]
    adapter = source["adapter"]
    funcs = {"stac": stac_items, "cmr": cmr_items, "cds": cds_items,
             "wcs": wcs_items, "forecast": forecast_items}
    if adapter == "https_archive":
        return archive_items(shard, source, manifests or {})
    return funcs[adapter](shard, source)
