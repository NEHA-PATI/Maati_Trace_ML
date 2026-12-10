import argparse,json
from pathlib import Path
import yaml
from .contracts import Target,Evidence,Review,Build
from .runtime import settings,ingest,submit,worker,test_scope
from .outputs import query,audit


def read(path):return yaml.safe_load(Path(path).read_text(encoding='utf-8'))


def main():
    p=argparse.ArgumentParser(description='MaatiTrace Phase 5 targets, reviewed field evidence and label builds')
    s=p.add_subparsers(dest='command',required=True)
    for name in ('migrate','worker','worker-once'):s.add_parser(name)
    q=s.add_parser('schema');q.add_argument('--directory',required=True)
    q=s.add_parser('validate');q.add_argument('--kind',choices=['target','evidence','build','review'],required=True);q.add_argument('--file',required=True)
    for name in ('target-register','evidence-ingest','evidence-import','build-submit'):
        q=s.add_parser(name);q.add_argument('--file',required=True);q.add_argument('--actor',required=True)
    q=s.add_parser('target-state');q.add_argument('--id',required=True);q.add_argument('--state',choices=['active','disabled'],required=True);q.add_argument('--actor',required=True);q.add_argument('--reason',required=True)
    q=s.add_parser('evidence-review');q.add_argument('--id',required=True);q.add_argument('--file',required=True);q.add_argument('--actor',required=True)
    q=s.add_parser('list');q.add_argument('--kind',choices=['target','evidence','build'],required=True);q.add_argument('--limit',type=int,default=50);q.add_argument('--after')
    q=s.add_parser('show');q.add_argument('--kind',choices=['target','evidence','build'],required=True);q.add_argument('--id',required=True)
    for name in ('cancel','retry'):
        q=s.add_parser(name);q.add_argument('--id',required=True);q.add_argument('--actor',required=True)
    q=s.add_parser('audit');q.add_argument('--id',required=True)
    q=s.add_parser('query');q.add_argument('--id',required=True);q.add_argument('--cell');q.add_argument('--status');q.add_argument('--limit',type=int,default=10000);q.add_argument('--output',required=True)
    a=p.parse_args();cmd=a.command;types={'target':Target,'evidence':Evidence,'review':Review,'build':Build}
    if cmd=='schema':
        root=Path(a.directory);root.mkdir(parents=True,exist_ok=True)
        for k,t in types.items():(root/(k+'.schema.json')).write_text(json.dumps(t.model_json_schema(),indent=2))
        result={'schemas':list(types)}
    elif cmd=='validate':
        obj=types[a.kind].model_validate(read(a.file));result={'valid':True,'kind':a.kind}
        if hasattr(obj,'identity'):result['id']=obj.identity
    elif cmd in ('worker','worker-once'):result={'claimed':worker(cmd=='worker-once')}
    else:
        c,store,roots,release=settings()
        if cmd=='migrate':c.migrate();result={'migration':'complete'}
        elif cmd=='target-register':
            target=Target.model_validate(read(a.file));test_scope(target.test_only);result={'target_id':c.register_target(target,a.actor)}
        elif cmd=='target-state':c.target_state(a.id,a.state,a.actor,a.reason);result={'state':a.state}
        elif cmd=='evidence-ingest':result={'evidence_id':ingest(c,read(a.file),roots,a.actor)}
        elif cmd=='evidence-import':
            ids=[]
            with Path(a.file).open(encoding='utf-8') as stream:
                for n,line in enumerate(stream,1):
                    if n>10000:raise ValueError('IMPORT_LIMIT_10000_SPLIT_FILE')
                    if line.strip():ids.append(ingest(c,json.loads(line),roots,a.actor))
            result={'evidence_ids':ids,'note':'Each record is committed independently; reruns deduplicate identical payloads.'}
        elif cmd=='evidence-review':result={'review_id':c.review(a.id,read(a.file),a.actor)}
        elif cmd=='build-submit':result={'build_id':submit(c,store,read(a.file),roots,a.actor,release)}
        elif cmd=='list':result=c.list(a.kind,a.limit,a.after)
        elif cmd=='show':result={'record':c.get(a.kind,a.id),'events':c.history(a.id)}
        elif cmd in ('cancel','retry'):result={'changed':getattr(c,cmd)(a.id,a.actor)}
        elif cmd=='audit':result=audit(c,store,a.id)
        elif cmd=='query':
            import pyarrow.parquet as pq
            if Path(a.output).exists():raise ValueError('EXPORT_ALREADY_EXISTS')
            table=query(c,store,a.id,a.cell,a.status,a.limit);pq.write_table(table,a.output,compression='zstd');result={'rows':table.num_rows,'output':a.output}
    print(json.dumps(result,default=str,indent=2))


if __name__=='__main__':main()


