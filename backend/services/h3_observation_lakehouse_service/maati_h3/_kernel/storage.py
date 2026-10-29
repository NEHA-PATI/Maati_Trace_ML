import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, unquote
import boto3


def file_hash(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as stream:
        while data:=stream.read(8*1024**2):
            h.update(data)
    return h.hexdigest()


def load_manifest(path):
    records={}
    with Path(path).open(encoding="utf-8") as stream:
        for number,line in enumerate(stream,1):
            if not line.strip():
                continue
            row=json.loads(line)
            ident=row["id"]
            if ident in records and records[ident] != row:
                raise ValueError(f"Conflicting manifest identity on line {number}")
            result=row.get("result",{})
            if row.get("state",result.get("state")) != "verified":
                raise ValueError(f"Asset {ident} is not Phase 2 verified")
            if result.get("actual_sha256") != row["expected_sha256"]:
                raise ValueError(f"Asset {ident} lacks verified integrity evidence")
            records[ident]=row
    return records


def materialize(row, directory, allowed_roots, max_bytes=20*1024**3):
    root=row["storage_root"].rstrip("/")
    if root not in [x.rstrip("/") for x in allowed_roots]:
        raise ValueError("INPUT_ROOT_NOT_ALLOWLISTED")
    key=row["raw_key"]
    if not key or key.startswith("/") or "\\" in key or any(x in {"", ".", ".."} for x in key.split("/")):
        raise ValueError("INVALID_RAW_KEY")
    if row["expected_bytes"] <= 0 or row["expected_bytes"] > max_bytes:
        raise ValueError("ASSET_SIZE_LIMIT")
    target=Path(directory)/row["expected_sha256"]/(Path(key).name)
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and file_hash(target)==row["expected_sha256"]:
        return target
    uri=urlsplit(root)
    if uri.scheme=="file":
        pathname=unquote(uri.path)
        if os.name=="nt" and pathname.startswith("/") and len(pathname)>2 and pathname[2]==":":
            pathname=pathname[1:]
        base=Path(pathname).resolve()
        source=(base/key).resolve()
        if not source.is_relative_to(base):
            raise ValueError("PATH_ESCAPE")
        stream=source.open("rb")
    elif uri.scheme=="s3":
        client=boto3.client("s3")
        args={"Bucket":uri.netloc,"Key":"/".join(x for x in [uri.path.strip("/"),key] if x)}
        result=row["result"]
        version=result.get("s3_version_id")
        if version and version!="null":
            args["VersionId"]=version
        elif result.get("etag"):
            args["IfMatch"]=result["etag"]
        else:
            raise ValueError("UNPINNED_S3_INPUT")
        stream=client.get_object(**args)["Body"]
    else:
        raise ValueError("UNSUPPORTED_STORAGE")
    length=0
    sha=hashlib.sha256()
    try:
        with target.open("wb") as out:
            while block:=stream.read(8*1024**2):
                length+=len(block)
                if length>row["expected_bytes"]:
                    raise ValueError("INPUT_SIZE_MISMATCH")
                sha.update(block)
                out.write(block)
    finally:
        stream.close()
    if length!=row["expected_bytes"] or sha.hexdigest()!=row["expected_sha256"]:
        target.unlink(missing_ok=True)
        raise ValueError("INPUT_INTEGRITY_MISMATCH")
    return target


def publish_s3(directory, root, run_id):
    """Immutable output namespace; commit.json is always published last."""
    uri=urlsplit(root)
    if uri.scheme!="s3":
        raise ValueError("Output must be an S3 URI")
    client=boto3.client("s3")
    base="/".join(x for x in [uri.path.strip("/"),run_id] if x)
    paths=sorted(p for p in Path(directory).rglob("*") if p.is_file() and p.name!="commit.json")
    paths.append(Path(directory)/"commit.json")
    for path in paths:
        key=base+"/"+path.relative_to(directory).as_posix()
        # Unique run/attempt prefix and conditional creation avoid overwrites.
        try:
            with path.open("rb") as body:
                client.put_object(Bucket=uri.netloc,Key=key,Body=body,IfNoneMatch="*",
                    Metadata={"sha256":file_hash(path)})
        except client.exceptions.ClientError as exc:
            if exc.response["Error"]["Code"] not in {"PreconditionFailed","412"}:
                raise
            old=client.head_object(Bucket=uri.netloc,Key=key)
            if old.get("Metadata",{}).get("sha256")!=file_hash(path):
                raise ValueError("IMMUTABLE_OUTPUT_CONFLICT") from exc
    return f"s3://{uri.netloc}/{base}/commit.json"


