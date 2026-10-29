import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from services.acquisition.adapters import _cmr_data_links, archive_items, stac_items, wcs_items
from services.acquisition.boundaries import normalize_request, resolve_boundary
from services.acquisition.contracts import Job, load_registry, plan
from services.acquisition.storage import Store
from services.acquisition.worker import execute_shard, sanitize


ROOT = Path(__file__).resolve().parents[1]


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.reg = load_registry(ROOT / "config/sources.yaml")

    def job(self, keys, mode="retrospective"):
        return Job.from_dict({"area_id": "pilot", "boundary_version": "boundary-v1",
                              "bbox": [83.8, 21.3, 83.9, 21.4], "start": "2006-01-01",
                              "end": "2006-01-02", "sources": keys, "mode": mode})

    def test_all_product_streams_have_adapters(self):
        self.assertEqual(len(self.reg["sources"]), 25)
        self.assertTrue({"modis_et_forward", "modis_et_gapfilled", "hydrosheds_core"}
                        <= self.reg["sources"].keys())

    def test_district_boundary_resolves_to_immutable_request(self):
        boundaries = ROOT.parents[1] / "data" / "boundaries"
        result = resolve_boundary("Cuttack", boundaries)
        self.assertEqual(result["district"], "cuttack")
        self.assertTrue(result["boundary_version"].startswith("sha256:"))
        request = normalize_request({"district": "Cuttack", "start": "2024-01-01",
                                     "end": "2024-01-01", "sources": ["sentinel_2_l2a"]}, boundaries)
        self.assertEqual(request["area_id"], "cuttack")
        self.assertEqual(request["bbox"], result["bbox"])

    def test_relative_file_uri_stays_under_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("services.acquisition.storage.Path.cwd", return_value=Path(tmp)):
                store = Store("file:///./data/raw")
                self.assertEqual(store.root, (Path(tmp) / "data" / "raw").resolve())

    def test_mission_start_and_retro_leakage(self):
        self.assertEqual(plan(self.job(["sentinel_2_l2a"]), self.reg), [])
        with self.assertRaisesRegex(ValueError, "verified publication timestamps"):
            plan(self.job(["modis_et_gapfilled"], "as_issued"), self.reg)

    def test_source_specific_batch_sizes_and_determinism(self):
        job = self.job(["era5_land", "soilgrids_v2"])
        items = plan(job, self.reg)
        self.assertEqual(len([s for s in items if s["source"] == "era5_land"]), 10)
        self.assertEqual(len([s for s in items if s["source"] == "soilgrids_v2"]), 316)
        self.assertEqual(items, plan(job, self.reg))

    def test_spatial_tiles_are_stable(self):
        job = Job.from_dict({"area_id": "x", "boundary_version": "1",
                             "bbox": [83.75, 21.25, 84.25, 21.75],
                             "start": "2020-01-01", "end": "2020-01-01", "sources": ["cop_dem_glo30"]})
        self.assertEqual(len(plan(job, self.reg)), 4)

    def test_live_forecast_not_backdated(self):
        with self.assertRaisesRegex(ValueError, "Archived forecast runs"):
            plan(self.job(["open_meteo_issued_forecast"]), self.reg)

    def test_catalog_only_does_not_download_and_deduplicates(self):
        job = self.job(["sentinel_2_l2a"])
        # Use a valid-date shard from another dataset, but replace source with S2 for mock discovery.
        shard = plan(self.job(["landsat_c2_l2"]), self.reg)[0]
        shard["source"] = "sentinel_2_l2a"
        scene = {"id": "S2-ITEM", "collection": "sentinel-2-l2a",
                 "properties": {"datetime": "2026-09-01T00:00:00Z"},
                 "assets": {"B04": {"href": "https://example.org/red.tif?sig=secret", "roles": ["data"]}}}
        with tempfile.TemporaryDirectory() as tmp, patch("services.acquisition.worker.discover", return_value=iter([scene, scene])):
            store = Store(Path(tmp).as_uri())
            result = execute_shard(shard, self.reg, store, archive=False)
            self.assertEqual((result["items"], result["new_items"], result["bytes"]), (1, 1, 0))
            files = list(Path(tmp).glob("catalog/items/**/*.json"))
            self.assertEqual(len(files), 1)
            self.assertNotIn("sig=secret", files[0].read_text())

    def test_https_manifest_blocks_missing_sources(self):
        shard = plan(self.job(["hydrosheds_core"]), self.reg)[0]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "manifest"):
                execute_shard(shard, self.reg, Store(Path(tmp).as_uri()))

    def test_archive_receipt_is_idempotent(self):
        shard = plan(self.job(["landsat_c2_l2"]), self.reg)[0]
        item = {"id": "landsat-scene", "collection": "landsat-c2-l2", "properties": {},
                "assets": {"red": {"href": "https://example.org/red.tif?signature=one", "roles": ["data"]}}}
        def materialize(asset, dest, auth):
            dest.write_bytes(b"real-test-asset")
            import hashlib
            return hashlib.sha256(dest.read_bytes()).hexdigest(), dest.stat().st_size
        with tempfile.TemporaryDirectory() as tmp, patch("services.acquisition.worker.discover", side_effect=lambda *a: iter([item])), patch("services.acquisition.worker.materialize_asset", side_effect=materialize) as retrieve:
            store = Store(Path(tmp).as_uri())
            first = execute_shard(shard, self.reg, store)
            item["assets"]["red"]["href"] = "https://example.org/red.tif?signature=two"
            second = execute_shard(shard, self.reg, store)
            self.assertEqual((first["assets"], second["assets"], retrieve.call_count), (1, 0, 1))


class AdapterTests(unittest.TestCase):
    def test_stac_post_pagination(self):
        source = {"endpoint": "https://catalog.example/v1", "collection": "c"}
        shard = {"bbox": [0, 0, 1, 1], "start": "2026-01-01", "end": "2026-01-02"}
        pages = [({"features": [{"id": "a"}], "links": [{"rel": "next", "href": "?page=2", "method": "GET"}]}, {}),
                 ({"features": [{"id": "b"}], "links": []}, {})]
        with patch("services.acquisition.adapters.get_json", side_effect=pages) as fake:
            self.assertEqual([item["id"] for item in stac_items(shard, source)], ["a", "b"])
            self.assertEqual(fake.call_count, 2)

    def test_cmr_excludes_browse_and_opendap(self):
        entry = {"links": [{"href": "https://example/h5", "rel": "http://esipfed.org/ns/fedsearch/1.1/data#"},
                           {"href": "https://example/browse.jpg", "rel": "http://esipfed.org/ns/fedsearch/1.1/data#"}]}
        self.assertEqual(len(_cmr_data_links(entry)), 1)

    def test_wcs_only_offered_layers(self):
        src = {"endpoint_template": "https://example/?map={property}", "wcs_version": "2.0.1"}
        shard = {"bbox": [1, 2, 3, 4], "selection": {"property": "phh2o", "depth": "0-5cm", "statistic": "mean"}}
        with patch("services.acquisition.adapters._wcs_coverages", return_value={"other"}):
            with self.assertRaisesRegex(RuntimeError, "advertised no coverage"):
                list(wcs_items(shard, src))

    def test_static_manifest_ignores_acquisition_date(self):
        shard = {"source": "hydrosheds_core", "start": "2006-01-01", "end": "2006-01-01", "bbox": [0, 0, 1, 1]}
        records = {"hydrosheds_core": [{"id": "tile", "version": "2024", "start": "2024-01-01",
                                         "assets": {"grid": {"href": "https://provider.example/tile.tif"}}}]}
        self.assertEqual(len(list(archive_items(shard, {"static": True}, records))), 1)

    def test_static_stac_omits_datetime(self):
        source = {"endpoint": "https://catalog.example/v1", "collection": "dem", "static": True}
        shard = {"bbox": [0, 0, 1, 1], "start": "2006-01-01", "end": "2006-01-01"}
        with patch("services.acquisition.adapters.get_json", return_value=({"features": [], "links": []}, {})) as fake:
            list(stac_items(shard, source))
            self.assertNotIn("datetime", fake.call_args.kwargs["body"])


if __name__ == "__main__":
    unittest.main()
