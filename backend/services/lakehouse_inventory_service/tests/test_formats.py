import json

from services.lakehouse_inventory_service.formats import inspect_path


def test_json_inspection(tmp_path):
    path = tmp_path / "item.json"
    path.write_text(json.dumps({"id": "one"}), encoding="utf-8")
    assert inspect_path(path)[0] == "json"


def test_xml_and_safe_inspection(tmp_path):
    xml = "<?xml version=\"1.0\"?><root xmlns=\"urn:test\"><child /></root>"
    xml_path = tmp_path / "metadata.xml"
    safe_path = tmp_path / "manifest.safe"
    xml_path.write_text(xml, encoding="utf-8")
    safe_path.write_text(xml, encoding="utf-8")
    assert inspect_path(xml_path)[1]["root"] == "root"
    assert inspect_path(safe_path)[0] == "safe"


def test_hdf_inspection(tmp_path):
    import h5py

    path = tmp_path / "sample.h5"
    with h5py.File(path, "w") as dataset:
        dataset.create_dataset("temperature", data=[1, 2, 3])
    file_format, metadata = inspect_path(path)
    assert file_format == "h5"
    assert metadata["root_members"] == ["temperature"]
