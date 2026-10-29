import argparse
import json
import os
from pathlib import Path
from .contracts import Job
from .catalog import Catalog
from .store import Store,sha256
from .planner import plan
from .worker import worker,settings
from .query import query,audit,compact


def main():
    p=argparse.ArgumentParser(description='Original Phase 3: H3 observations, immutable snapshots and quality control')
    s=p.add_subparsers(dest='command',required=True)
    s.add_parser('migrate');s.add_parser('worker');s.add_parser('worker-once');s.add_parser('coverage')
    q=s.add_parser('plan')
    for name in ('commit-uri','aoi','variable','output','area-id','boundary-version'):q.add_argument('--'+name,required=True)
    q.add_argument('--allow-root',action='append',required=True);q.add_argument('--time-kind');q.add_argument('--allow-test',action='store_true')
    q.add_argument('--min-valid-fraction',type=float,default=.6);q.add_argument('--replaces-processing-id')
    q=s.add_parser('submit-plan');q.add_argument('--plan',required=True);q.add_argument('--actor',required=True);q.add_argument('--allow-test',action='store_true')
    q=s.add_parser('checkpoint');q.add_argument('--dataset',required=True)
    q=s.add_parser('head');q.add_argument('--dataset',required=True)
    q=s.add_parser('query');q.add_argument('--snapshot',required=True);q.add_argument('--h3',action='append');q.add_argument('--owner',action='append');q.add_argument('--limit',type=int,default=100000);q.add_argument('--output',required=True)
    q=s.add_parser('audit');q.add_argument('--snapshot',required=True)
    q=s.add_parser('compact');q.add_argument('--dataset',required=True);q.add_argument('--max-files',type=int,default=16)
    for name in ('pin','unpin'):
        q=s.add_parser(name);q.add_argument('--snapshot',required=True);q.add_argument('--consumer',required=True)
    q=s.add_parser('expire');q.add_argument('--snapshot',required=True);q.add_argument('--apply',action='store_true')
    q=s.add_parser('gc');q.add_argument('--apply',action='store_true');q.add_argument('--min-age-hours',type=int,default=48)
    q=s.add_parser('schema');q.add_argument('--output',required=True)
    a=vars(p.parse_args());cmd=a.pop('command')
    if cmd=='plan':
        a['aoi']=json.loads(Path(a['aoi']).read_text());a['roots']=a.pop('allow_root');result=plan(**a)
    elif cmd=='schema':Path(a['output']).write_text(json.dumps(Job.model_json_schema(),indent=2));result={'schema':a['output']}
    elif cmd in ('worker','worker-once'):result={'claimed':worker(once=cmd=='worker-once')}
    else:
        catalog=Catalog(os.environ['H3_DATABASE_URL'])
        if cmd=='migrate':catalog.migrate();result={'migration':'complete'}
        elif cmd=='submit-plan':
            file=Path(a['plan']);receipt=json.loads(file.with_suffix(file.suffix+'.receipt.json').read_text())
            if not receipt['complete'] or receipt['plan_sha256']!=sha256(file):raise ValueError('INCOMPLETE_OR_CHANGED_PLAN')
            n=0
            with file.open() as stream:
                for line in stream:
                    if line.strip():
                        ident=catalog.submit(Job.model_validate_json(line),os.environ['MAATI_BUILD_ID'],a['actor'],a['allow_test'])
                        print(json.dumps({'run_id':ident}),flush=True);n+=1
            result={'submitted':n}
        elif cmd=='checkpoint':result={'snapshot':catalog.checkpoint(a['dataset'])}
        elif cmd=='head':result={'snapshot':catalog.head(a['dataset'])}
        elif cmd=='coverage':result=catalog.coverage()
        elif cmd in ('pin','unpin'):
            getattr(catalog,cmd)(a['snapshot'],a['consumer']);result={'operation':cmd,'snapshot':a['snapshot']}
        elif cmd=='expire':
            if not a['apply']:result={'dry_run':True,'requested_snapshot':a['snapshot'],'note':'Head and pin checks execute when --apply is used'}
            else:catalog.expire(a['snapshot']);result={'expired':a['snapshot']}
        else:
            store=Store(os.environ['H3_STORE_URI'])
            if cmd=='query':
                table=query(catalog,store,a['snapshot'],a['h3'],a['owner'],a['limit'])
                import pyarrow.parquet as pq
                if Path(a['output']).exists():raise ValueError('QUERY_OUTPUT_EXISTS')
                pq.write_table(table,a['output'],compression='zstd');result={'rows':table.num_rows,'output':a['output']}
            elif cmd=='audit':result=audit(catalog,store,a['snapshot'])
            elif cmd=='compact':result=compact(catalog,store,a['dataset'],a['max_files'])
            elif cmd=='gc':result={'apply':a['apply'],'objects':catalog.garbage(a['min_age_hours']*3600,a['apply'],store)}
    print(json.dumps(result,default=str,indent=2))


if __name__=='__main__':main()


