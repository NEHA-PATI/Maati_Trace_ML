import argparse,json
from datetime import datetime,timezone
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--fixture',required=True);p.add_argument('--target-id',required=True);p.add_argument('--output',required=True);a=p.parse_args()
f=json.loads((Path(a.fixture)/'fixture.json').read_text())
Path(a.output).write_text(json.dumps({'release':f['release'],'target_id':a.target_id,'fixture_anchors':f['anchor_asset'],'knowledge_cutoff':datetime.now(timezone.utc).isoformat(),'test_only':True},indent=2))
print(a.output)



