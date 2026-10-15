from __future__ import annotations

import hashlib
import json
import os
import tempfile
import shutil
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen


def s3_client():
    """Create an AWS or S3-compatible client from the process environment."""
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3",
        region_name=os.getenv("MAATI_ACQ_S3_REGION") or os.getenv("AWS_REGION"),
        endpoint_url=os.getenv("MAATI_ACQ_S3_ENDPOINT_URL") or None,
        config=Config(s3={"addressing_style": "path"})
        if os.getenv("MAATI_ACQ_S3_FORCE_PATH_STYLE", "false").lower() == "true" else None,
    )


def _safe_key(key: str) -> str:
    if key.startswith("/") or ".." in Path(key).parts or not key:
        raise ValueError("Unsafe storage key")
    return key


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class Store:
    def __init__(self, uri: str):
        parsed = urlparse(uri)
        self.scheme = parsed.scheme
        if self.scheme == "file":
            # `file:///C:/...` is an absolute Windows URI. A URI such as
            # `file:///./data/raw` is intentionally treated as relative to
            # the process working directory; otherwise pathlib resolves it to
            # the drive root (for example D:\\data\\raw).
            # ``Path.as_uri()`` percent-encodes spaces and other characters.
            # Decode before converting the Windows URI into a filesystem path;
            # otherwise ``D:\Maati%20Trace%20ML`` becomes a real, unintended
            # directory instead of ``D:\Maati Trace ML``.
            path = unquote(parsed.path)
            if os.name == "nt" and len(path) > 2 and path[0] == "/" and path[2] == ":":
                path = path[1:]
            elif os.name == "nt" and (path.startswith("/./") or path.startswith("/../")):
                path = str(Path.cwd() / path.lstrip("/"))
            self.root = Path(path).resolve()
            self.root.mkdir(parents=True, exist_ok=True)
        elif self.scheme == "s3":
            self.bucket = parsed.netloc
            self.prefix = parsed.path.strip("/")
            self.s3 = s3_client()
        else:
            raise ValueError("Only file:// and s3:// stores are supported")

    def _location(self, key: str):
        key = _safe_key(key)
        if self.scheme == "file":
            return self.root / key
        return "/".join(filter(None, [self.prefix, key]))

    def exists(self, key: str) -> bool:
        location = self._location(key)
        if self.scheme == "file":
            return location.exists()
        from botocore.exceptions import ClientError
        try:
            self.s3.head_object(Bucket=self.bucket, Key=location)
            return True
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return False
            raise

    def read_json(self, key: str) -> dict:
        location = self._location(key)
        if self.scheme == "file":
            return json.loads(location.read_text(encoding="utf-8"))
        return json.loads(self.s3.get_object(Bucket=self.bucket, Key=location)["Body"].read())

    def write_once(self, key: str, path: Path, sha256: str, media_type: str = "application/octet-stream") -> str:
        location = self._location(key)
        if self.scheme == "file":
            location.parent.mkdir(parents=True, exist_ok=True)
            if location.exists():
                if _hash_file(location) != sha256:
                    raise RuntimeError(f"Storage conflict: {key}")
                return location.as_uri()
            # Stage on the same filesystem, then atomically link without overwriting.
            staged = None
            try:
                with tempfile.NamedTemporaryFile(dir=location.parent, delete=False) as output:
                    staged = Path(output.name)
                    with path.open("rb") as input_file:
                        shutil.copyfileobj(input_file, output, 8 * 1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                os.link(staged, location)
            except FileExistsError:
                if _hash_file(location) != sha256:
                    raise RuntimeError(f"Concurrent storage conflict: {key}")
            finally:
                if staged:
                    staged.unlink(missing_ok=True)
            return location.as_uri()
        if self.exists(key):
            meta = self.s3.head_object(Bucket=self.bucket, Key=location).get("Metadata", {})
            if meta.get("sha256") != sha256:
                raise RuntimeError(f"S3 conflict or legacy object missing checksum: {key}")
        else:
            self.s3.upload_file(str(path), self.bucket, location,
                                ExtraArgs={"Metadata": {"sha256": sha256}, "ContentType": media_type,
                                           "ServerSideEncryption": "AES256"})
        return f"s3://{self.bucket}/{location}"

    def put_json_once(self, key: str, value: dict) -> str:
        data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "document.json"
            path.write_bytes(data)
            return self.write_once(key, path, digest, "application/json")


def _download_http(href: str, destination: Path, auth: str | None = None):
    headers = {"User-Agent": "MaatiTrace-Acquisition/0.1"}
    if auth == "earthdata" and os.getenv("EARTHDATA_TOKEN"):
        headers["Authorization"] = f'Bearer {os.environ["EARTHDATA_TOKEN"]}'
    if auth == "planetary_computer" or auth == "planetary_computer_account":
        try:
            import planetary_computer
        except ImportError as exc:
            raise RuntimeError("planetary-computer SDK required for this asset") from exc
        href = planetary_computer.sign(href)
    if not href.startswith("https://"):
        raise ValueError("Asset download requires HTTPS")
    with urlopen(Request(href, headers=headers), timeout=300) as response, destination.open("wb") as file:
        while chunk := response.read(8 * 1024 * 1024):
            file.write(chunk)


def materialize_asset(asset: dict, dest: Path, auth: str | None):
    if "inline" in asset:
        dest.write_text(json.dumps(asset["inline"], sort_keys=True), encoding="utf-8")
    elif "href" in asset:
        _download_http(asset["href"], dest, auth)
    elif asset.get("retrieve", {}).get("adapter") == "cds":
        try:
            import cdsapi
        except ImportError as exc:
            raise RuntimeError("Install acquisition[cds] and accept the CDS dataset licence") from exc
        spec = asset["retrieve"]
        cdsapi.Client().retrieve(spec["dataset"], spec["request"], str(dest))
    elif asset.get("retrieve", {}).get("adapter") == "wcs":
        spec = asset["retrieve"]
        from urllib.parse import urlencode
        href = spec["endpoint"] + "&" + urlencode(spec["params"], doseq=True)
        _download_http(href, dest)
        with dest.open("rb") as file:
            if file.read(5).lower().startswith((b"<?xml", b"<html")):
                raise RuntimeError("WCS returned an exception document instead of a raster")
    else:
        raise ValueError("Asset has no supported retrieval information")
    digest = hashlib.sha256()
    with dest.open("rb") as file:
        while chunk := file.read(8 * 1024 * 1024):
            digest.update(chunk)
    size = dest.stat().st_size
    if not size:
        raise RuntimeError("Empty asset")
    return digest.hexdigest(), size
