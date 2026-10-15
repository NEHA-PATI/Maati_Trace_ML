import hashlib

from services.lakehouse_inventory_service.worker import validate_claim


class FakeStore:
    def __init__(self, payload: bytes):
        self.payload = payload

    def materialize(self, key, destination):
        destination.write_bytes(self.payload)


def claim_for(payload: bytes, expected: bytes | None = None):
    expected = payload if expected is None else expected
    return {
        "raw_key": "raw/source/item/asset.json",
        "expected_bytes": len(expected),
        "expected_sha256": hashlib.sha256(expected).hexdigest(),
        "media_type": "application/json",
    }


def test_valid_asset_is_verified():
    payload = b'{"id":"item"}'
    result = validate_claim(claim_for(payload), FakeStore(payload))
    assert result["result"] == "verified"
    assert result["format"] == "json"


def test_changed_asset_is_quarantined():
    expected = b'{"id":"item"}'
    result = validate_claim(claim_for(expected), FakeStore(b'{"id":"changed"}'))
    assert result["result"] == "quarantined"
    assert result["permanent"] is True
