import hashlib

import pytest

from services.lakehouse_inventory_service.contracts import Receipt, sha256_stream


def test_receipt_contract_accepts_phase1_shape():
    payload = {"asset": "red", "raw_key": "raw/sentinel/item/abc.tif", "bytes": 3,
               "sha256": hashlib.sha256(b"abc").hexdigest()}
    receipt = Receipt.from_payload("catalog/receipts/sentinel/item/asset.json", payload)
    assert receipt.source_key == "sentinel"
    assert receipt.asset_identity == "asset"


@pytest.mark.parametrize("payload", [
    {"asset": "x", "raw_key": "raw/x", "bytes": 1, "sha256": "bad"},
    {"asset": "x", "raw_key": "../raw/x", "bytes": 1, "sha256": "0" * 64},
    {"asset": "x", "raw_key": "raw/x", "bytes": 0, "sha256": "0" * 64},
])
def test_receipt_contract_rejects_invalid_values(payload):
    with pytest.raises(ValueError):
        Receipt.from_payload("catalog/receipts/source/item/asset.json", payload)


def test_sha256_stream_reports_size_and_digest():
    size, digest = sha256_stream(__import__("io").BytesIO(b"abc"))
    assert size == 3
    assert digest == hashlib.sha256(b"abc").hexdigest()
