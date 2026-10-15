import json

from services.lakehouse_inventory_service.formats import inspect_path


def test_json_inspection(tmp_path):
    path = tmp_path / "item.json"
    path.write_text(json.dumps({"id": "one"}), encoding="utf-8")
    assert inspect_path(path)[0] == "json"
