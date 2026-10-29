from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import threading
from collections import Counter
from datetime import date
from pathlib import Path

from shared.config.settings import settings

from .boundaries import list_boundaries, normalize_request, resolve_boundary
from .contracts import Job, iter_plan, load_registry
from .storage import Store
from .worker import execute_shard
from .manifest_generator import build_manifest, write_manifest

def _registry_path() -> Path:
    return Path(settings.maati_acq_registry or Path(__file__).resolve().parent / "config/sources.yaml")


def _manifest():
    path = settings.maati_acq_manifest
    if not path:
        return {}
    import yaml
    if str(path).startswith("s3://"):
        from urllib.parse import urlparse
        parsed = urlparse(str(path))
        from .storage import s3_client
        payload = s3_client().get_object(
            Bucket=parsed.netloc, Key=parsed.path.strip("/")
        )["Body"].read()
        return yaml.safe_load(payload) or {}
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def _boundary_path() -> Path:
    return settings.maati_acq_boundaries or str(Path(__file__).resolve().parents[2] / "data/boundaries")


def _job_from_file(path: str | Path) -> Job:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Job.from_dict(normalize_request(data, _boundary_path()))


def validate_manifests(job: Job, registry: dict):
    supplied = _manifest()
    missing = [key for key in job.sources if registry["sources"][key]["adapter"] == "https_archive"
               and not supplied.get(key)]
    if missing:
        raise ValueError(f"Signed-off manifest is required for: {', '.join(missing)}")
    required = {"provider", "product", "release", "id", "version", "href", "bbox",
                "format", "mime_type", "license", "redistribution", "verified_at", "assets"}
    for key in job.sources:
        if registry["sources"][key]["adapter"] != "https_archive":
            continue
        for index, record in enumerate(supplied[key]):
            absent = sorted(field for field in required if not record.get(field))
            if absent:
                raise ValueError(f"Manifest {key}[{index}] missing approved fields: {', '.join(absent)}")
            if not str(record["href"]).startswith("https://"):
                raise ValueError(f"Manifest {key}[{index}] href must use HTTPS")
            if "approval_status" in record and record["approval_status"] != "approved":
                raise ValueError(f"Manifest {key}[{index}] is not approved: {record['approval_status']}")
            if not record.get("assets") or any(not asset.get("href", "").startswith("https://")
                                                for asset in record["assets"].values()):
                raise ValueError(f"Manifest {key}[{index}] contains an invalid asset URL")


def _interactive_job() -> Job:
    registry = load_registry(_registry_path())
    districts = list_boundaries(_boundary_path())
    print("Available districts:")
    print(", ".join(districts))
    district = input("District: ").strip()
    boundary = resolve_boundary(district, _boundary_path())
    print(f"Boundary: {boundary['path']}")
    print(f"BBox: {boundary['bbox']}")
    print(f"Boundary version: {boundary['boundary_version']}")
    start = input("Start date (YYYY-MM-DD): ").strip()
    end = input("End date (YYYY-MM-DD): ").strip()
    keys = list(registry["sources"])
    print("Sources:")
    for index, key in enumerate(keys, 1):
        source = registry["sources"][key]
        print(f"{index:2}. {key} [{source['adapter']}]" + (" [manifest]" if source.get("mode") == "manifest_required" else ""))
    selected = input("Source numbers or keys (comma-separated): ").strip()
    try:
        sources = []
        for value in selected.split(","):
            value = value.strip()
            if not value:
                continue
            sources.append(keys[int(value) - 1] if value.isdigit() else value)
        if not sources or any(source not in registry["sources"] for source in sources):
            raise ValueError("unknown source key")
    except (ValueError, IndexError) as exc:
        raise ValueError("invalid source selection") from exc
    stage = input("Stage [catalog_only/archive] (default catalog_only): ").strip() or "catalog_only"
    default_storage = settings.acquisition_storage_uri
    storage = input(f"Storage URI (default {default_storage}): ").strip() or default_storage
    request = {"district": district, "start": start, "end": end, "sources": sources,
               "mode": "retrospective", "stage": stage, "storage_uri": storage}
    job = Job.from_dict(normalize_request(request, _boundary_path()))
    validate_manifests(job, registry)
    return job


def _run_worker(once: bool):
    from .control import claim, finish, heartbeat, persist_final_report
    import time
    registry = load_registry(_registry_path())
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    while True:
        row = claim(worker_id, source_limit=int(registry["defaults"].get("max_concurrent_per_source", 2)))
        if row is None:
            if once:
                return
            time.sleep(5)
            continue
        stop = threading.Event()
        def renew():
            while not stop.wait(60):
                try:
                    heartbeat(row["shard_id"], worker_id)
                except Exception:
                    logging.exception("lease_heartbeat_failed")
                    return
        thread = threading.Thread(target=renew, daemon=True)
        thread.start()
        try:
            result = execute_shard(row["spec"], registry, Store(row["request"]["storage_uri"]),
                                   _manifest(), row["request"]["stage"] == "archive")
            finish(row, worker_id, result=result)
            try:
                persist_final_report(row["job_id"], row["request"]["storage_uri"])
            except Exception:
                logging.exception("final_report_persist_failed job_id=%s", row["job_id"])
            print(json.dumps(result, sort_keys=True))
        except Exception as exc:
            logging.exception("shard_failed shard_id=%s", row["shard_id"])
            finish(row, worker_id, error=exc)
            try:
                persist_final_report(row["job_id"], row["request"]["storage_uri"])
            except Exception:
                logging.exception("final_report_persist_failed job_id=%s", row["job_id"])
        finally:
            stop.set()
            thread.join(timeout=2)
        if once:
            return


def main():
    parser = argparse.ArgumentParser(description="MaatiTrace independent acquisition control plane")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in ("plan", "submit"):
        sub.add_parser(command).add_argument("job_json")
    sub.add_parser("interactive", help="build and submit a job interactively").add_argument(
        "--submit", action="store_true", help="submit after displaying the plan")
    sub.add_parser("worker").add_argument("--once", action="store_true")
    sub.add_parser("status").add_argument("job_id")
    sub.add_parser("report").add_argument("job_id")
    manifest = sub.add_parser("generate-manifest", help="generate and optionally verify archive manifest records")
    manifest.add_argument("--sources", default="chirps_v3_prelim,chirps_v3_final_rnl,chirps_v3_final_sat,hydrosheds_core,hydrobasins,hydrorivers,esa_cci_landcover")
    manifest.add_argument("--start", help="inclusive CHIRPS date, YYYY-MM-DD")
    manifest.add_argument("--end", help="inclusive CHIRPS date, YYYY-MM-DD")
    manifest.add_argument("--esa-records", help="YAML/JSON export of exact ESA portal records")
    manifest.add_argument("--output", default="./services/acquisition/config/manifests.generated.yaml")
    manifest.add_argument("--verify", action="store_true", help="HEAD/range-GET every URL before writing")
    manifest.add_argument("--hash", action="store_true", help="download every file and calculate SHA-256; expensive")
    manifest.add_argument("--approve", action="store_true", help="mark records approved; requires --verify")
    manifest.add_argument("--force", action="store_true", help="overwrite output only when explicitly requested")
    manifest.add_argument("--report", help="write JSON verification report")
    sub.add_parser("registry")
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    registry = load_registry(_registry_path())
    if args.cmd == "registry":
        print(json.dumps({"sources": list(registry["sources"]),
                          "count": len(registry["sources"])}, indent=2))
    elif args.cmd in {"plan", "submit"}:
        job = _job_from_file(args.job_json)
        if args.cmd == "plan":
            counts = Counter(s["source"] for s in iter_plan(job, registry))
            print(json.dumps({"shards": sum(counts.values()), "by_source": dict(counts),
                              "request": job.asdict()}, indent=2))
        else:
            from .control import submit
            validate_manifests(job, registry)
            id_, created, count = submit(job, registry, os.getenv("MAATI_ACQ_ACTOR", "cli"))
            print(json.dumps({"job_id": id_, "created": created, "shards": count}))
    elif args.cmd == "interactive":
        job = _interactive_job()
        preview = {"request": job.asdict(), "shards": sum(1 for _ in iter_plan(job, registry))}
        print(json.dumps(preview, indent=2))
        if args.submit or (input("Submit this job? [y/N]: ").strip().lower() == "y"):
            from .control import submit
            id_, created, count = submit(job, registry, os.getenv("MAATI_ACQ_ACTOR", "cli"))
            print(json.dumps({"job_id": id_, "created": created, "shards": count}))
    elif args.cmd == "worker":
        _run_worker(args.once)
    elif args.cmd == "report":
        from .control import report
        print(json.dumps(report(args.job_id), indent=2))
    elif args.cmd == "generate-manifest":
        if args.hash and not args.verify:
            raise ValueError("--hash requires --verify")
        start = date.fromisoformat(args.start) if args.start else None
        end = date.fromisoformat(args.end) if args.end else None
        if start and end and start > end:
            raise ValueError("--start must not be after --end")
        sources = [value.strip() for value in args.sources.split(",") if value.strip()]
        manifest = build_manifest(sources, start, end, args.esa_records,
                                  verify=args.verify, hash_files=args.hash, approve=args.approve)
        write_manifest(args.output, manifest, force=args.force)
        failures = [{"source": source, "id": record.get("id"), "href": record.get("href"),
                     "error": record.get("verification_error")}
                    for source, records in manifest.items() for record in records
                    if record.get("verification_error")]
        report_path = args.report or (str(args.output) + ".report.json" if args.verify else None)
        if report_path:
            Path(report_path).write_text(json.dumps({"output": str(Path(args.output).resolve()),
                                                     "verified": args.verify, "hashed": args.hash,
                                                     "failures": failures}, indent=2), encoding="utf-8")
        print(json.dumps({"output": str(Path(args.output).resolve()),
                          "sources": {key: len(value) for key, value in manifest.items()},
                          "verified": args.verify, "hashed": args.hash,
                          "approved": args.approve, "verification_failures": len(failures),
                          "report": report_path}, indent=2))
    else:
        from .control import status
        print(json.dumps(status(args.job_id), indent=2))


if __name__ == "__main__":
    main()
