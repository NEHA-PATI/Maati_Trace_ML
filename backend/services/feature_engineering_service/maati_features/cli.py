import argparse
import json
from pathlib import Path
import yaml
from .contracts import Build,Spec
from .catalog import Catalog
from .runtime import settings,submit,worker,retire
from .planner import plan,impact
from .outputs import query,wide,audit
from .storage import sha256


def read(path):return yaml.safe_load(Path(path).read_text(encoding='utf-8'))


def main():
    p=argparse.ArgumentParser(description='MaatiTrace original Phase 4: reproducible time-correct features')
    s=p.add_subparsers(dest='command',required=True)
    for name in ('migrate','worker','worker-once'):s.add_parser(name)
    q=s.add_parser('validate');q.add_argument('--build',required=True)
    q=s.add_parser('schema');q.add_argument('--output',required=True)
    q=s.add_parser('plan')
    for k in ('template','cells','start','end','output'):q.add_argument('--'+k,required=True)
    for name in ('submit','submit-plan'):
        q=s.add_parser(name);q.add_argument('--file',required=True);q.add_argument('--actor',required=True);q.add_argument('--allow-test',action='store_true')
    q=s.add_parser('list');q.add_argument('--limit',type=int,default=50);q.add_argument('--after')
    for name in ('status','audit','cancel','retry','retire'):
        q=s.add_parser(name);q.add_argument('--id',required=True)
        if name in ('cancel','retry','retire'):q.add_argument('--actor',required=True)
        if name=='retire':q.add_argument('--apply',action='store_true')
    q=s.add_parser('query');q.add_argument('--id',required=True);q.add_argument('--cell');q.add_argument('--feature');q.add_argument('--limit',type=int,default=10000);q.add_argument('--wide',action='store_true');q.add_argument('--output',required=True)
    q=s.add_parser('impact');q.add_argument('--spec',required=True);q.add_argument('--event-start',required=True);q.add_argument('--event-end',required=True)
    args=p.parse_args();cmd=args.command
    if cmd=='validate':
        b=Build.model_validate(read(args.build));result={'valid':True,'build_id':b.identity,'anchor_count':len(b.calendar.anchors())}
    elif cmd=='schema':Path(args.output).write_text(json.dumps(Build.model_json_schema(),indent=2));result={'output':args.output}
    elif cmd=='plan':result=plan(read(args.template),read(args.cells),args.start,args.end,args.output)
    elif cmd=='impact':result=impact(read(args.spec),args.event_start,args.event_end)
    elif cmd in ('worker','worker-once'):result={'claimed':worker(once=cmd=='worker-once')}
    else:
        catalog,store,roots,release=settings()
        if cmd=='migrate':catalog.migrate();result={'migration':'complete'}
        elif cmd in ('submit','submit-plan'):
            path=Path(args.file)
            if cmd=='submit-plan':
                receipt=json.loads(path.with_suffix(path.suffix+'.receipt.json').read_text())
                if not receipt['complete'] or receipt['sha256']!=sha256(path):raise ValueError('INCOMPLETE_OR_CHANGED_PLAN')
                stream=path.open();values=(json.loads(line) for line in stream if line.strip())
            else:stream=None;values=[read(path)]
            ids=[]
            try:
                for value in values:
                    build=Build.model_validate(value)
                    if build.release!=release:raise ValueError('RELEASE_MISMATCH')
                    ids.append(submit(catalog,build,args.actor,args.allow_test))
            finally:
                if stream:stream.close()
            result={'build_ids':ids}
        elif cmd=='list':result=catalog.list(args.limit,args.after)
        elif cmd=='status':result={'run':catalog.get(args.id),'events':catalog.history(args.id)}
        elif cmd in ('cancel','retry'):result={'changed':getattr(catalog,cmd)(args.id,args.actor)}
        elif cmd=='retire':
            if args.apply:retire(catalog,args.id,args.actor);result={'retired':args.id}
            else:result={'dry_run':True,'id':args.id,'warning':'Apply retires this build and releases Phase 3 pins. Review all consumers first.'}
        elif cmd=='audit':result=audit(catalog,store,args.id)
        elif cmd=='query':
            import pyarrow.parquet as pq
            path=Path(args.output)
            if path.exists():raise ValueError('QUERY_OUTPUT_EXISTS')
            table=query(catalog,store,args.id,args.cell,args.feature,args.limit)
            if args.wide:table=wide(table)
            pq.write_table(table,path,compression='zstd');result={'rows':table.num_rows,'output':str(path)}
    print(json.dumps(result,default=str,indent=2))


if __name__=='__main__':main()


