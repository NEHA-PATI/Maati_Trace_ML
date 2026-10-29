import argparse
import json
import os
from pathlib import Path
import yaml
import rasterio
from .contracts import Job
from .pipeline import execute
from .features import build_table
from .spatial import cover
from .storage import publish_s3


def main():
    p=argparse.ArgumentParser(description="MaatiTrace Phase 3 processing")
    sub=p.add_subparsers(dest="command",required=True)
    run=sub.add_parser("process")
    run.add_argument("--job",required=True);run.add_argument("--manifest",required=True)
    run.add_argument("--output",required=True);run.add_argument("--cache",required=True)
    run.add_argument("--allowed-root",action="append",required=True)
    run.add_argument("--allow-test",action="store_true");run.add_argument("--publish-s3")
    check=sub.add_parser("check-job");check.add_argument("job")
    cells=sub.add_parser("cover");cells.add_argument("geojson");cells.add_argument("--output",required=True)
    features=sub.add_parser("features")
    features.add_argument("--observations",nargs="+",required=True)
    features.add_argument("--definitions",required=True);features.add_argument("--anchors",required=True)
    features.add_argument("--output",required=True);features.add_argument("--allow-test",action="store_true")
    sub.add_parser("migrate");sub.add_parser("worker")
    sub.add_parser("doctor", help="check drivers and registry coverage")
    args=p.parse_args()
    if args.command=="process":
        job=Job.model_validate(yaml.safe_load(Path(args.job).read_text()))
        result=execute(job,args.manifest,args.output,args.cache,args.allowed_root,args.allow_test)
        uri=publish_s3(result,args.publish_s3,result.name) if args.publish_s3 else str(result/"commit.json")
        print(json.dumps({"event":"committed","run_id":result.name,"commit":uri}))
    elif args.command=="check-job":
        job=Job.model_validate(yaml.safe_load(Path(args.job).read_text()))
        print(json.dumps({"valid":True,"source":job.source_key,"cells":len(job.cells)}))
    elif args.command=="cover":
        geo=json.loads(Path(args.geojson).read_text());geo=geo.get("geometry",geo)
        with Path(args.output).open("x") as stream:json.dump(cover(geo),stream)
    elif args.command=="features":
        result=build_table(args.observations,yaml.safe_load(Path(args.definitions).read_text()),
            json.loads(Path(args.anchors).read_text()),args.output,args.allow_test)
        print(json.dumps({"feature_file":str(result)}))
    elif args.command=="migrate":
        from .control import migrate
        migrate()
    elif args.command=="doctor":
        register = Path(os.environ.get("MAATI_CERTIFICATION_REGISTER", "./config/product_certification_register.json"))
        sources = Path(os.environ.get("MAATI_SOURCE_REGISTRY", "./services/acquisition/config/sources.yaml"))
        certification = json.loads(register.read_text(encoding="utf-8"))
        source_config = yaml.safe_load(sources.read_text(encoding="utf-8"))
        with rasterio.Env() as env:
            available_drivers = env.drivers()
        drivers = {name: name in available_drivers for name in
                   ("GTiff", "COG", "netCDF", "HDF5", "HDF4", "GRIB")}
        print(json.dumps({"gdal_version": rasterio.__gdal_version__,
                          "drivers": drivers,
                          "registry_count": len(source_config["sources"]),
                          "certification_count": len(certification),
                          "uncertified": sorted(k for k, v in certification.items()
                                                if v.get("certification_status") != "approved")}, indent=2))
    else:
        from .control import worker
        worker()


if __name__=="__main__":main()
