"""Repeatable HTTP acceptance walkthrough. Requires separately running API and test JWKS server."""
import argparse,json,subprocess,sys
from datetime import datetime,timezone
from pathlib import Path
import httpx


def main():
    p=argparse.ArgumentParser();p.add_argument('--fixture',default='work/manual');p.add_argument('--tokens',default='work/local_identity/tokens.json');p.add_argument('--url',default='http://127.0.0.1:8025');p.add_argument('--output',default='work/manual_result.json');a=p.parse_args()
    root=Path(a.fixture);tokens=json.loads(Path(a.tokens).read_text());fixture=json.loads((root/'fixture.json').read_text())
    report={'transport':'real local HTTP with RS256/JWKS','data':'synthetic acceptance fixtures','checks':[]}
    with httpx.Client(base_url=a.url,timeout=60,trust_env=False) as client:
        def call(method,path,body=None,role='writer',expected=200):
            headers={'Authorization':'Bearer '+tokens[role]} if role else {}
            r=client.request(method,path,json=body,headers=headers)
            if r.status_code!=expected:raise AssertionError(f'{method} {path}: expected {expected}, got {r.status_code}: {r.text}')
            report['checks'].append({'method':method,'path':path,'status':r.status_code})
            return r.json()
        call('GET','/healthz',role=None)
        r=client.get('/admin/labels/records/target')
        assert r.status_code in (401,403);report['checks'].append({'case':'unauthenticated_denied','status':r.status_code})
        target=json.loads((root/'target.json').read_text())
        call('POST','/admin/labels/targets',target,role='reader',expected=403)
        tid=call('POST','/admin/labels/targets',target,expected=201)['target_id']
        assert call('POST','/admin/labels/targets',target,expected=201)['target_id']==tid
        change={'state':'active','reason':'Independent review of synthetic target protocol.'}
        call('POST',f'/admin/labels/targets/{tid}/state',change,expected=422)
        call('POST',f'/admin/labels/targets/{tid}/state',change,role='reviewer')
        ids={};review_ids={};approval=json.loads((root/'approve.json').read_text())
        for name in fixture['evidence_files']:
            item=json.loads((root/name).read_text());eid=call('POST','/admin/labels/evidence',item,expected=201)['evidence_id'];ids[name]=eid
            if name=='positive.json':call('POST',f'/admin/labels/evidence/{eid}/reviews',approval,expected=422)
            review_ids[name]=call('POST',f'/admin/labels/evidence/{eid}/reviews',approval,role='reviewer',expected=201)['review_id']
        build={'release':fixture['release'],'target_id':tid,'fixture_anchors':fixture['anchor_asset'],'knowledge_cutoff':datetime.now(timezone.utc).isoformat(),'test_only':True}
        (root/'build.json').write_text(json.dumps(build,indent=2))
        bid=call('POST','/admin/labels/builds',build,expected=202)['build_id']
        assert call('POST','/admin/labels/builds',build,expected=202)['build_id']==bid
        # Uses the same environment/database as the API. Does not bypass evidence review.
        subprocess.run([sys.executable,'-m','maati_labels.cli','worker-once'],check=True)
        values=call('GET',f'/admin/labels/builds/{bid}/values')['rows'];by_cell={r['h3_index']:r for r in values}
        expected={'positive':('valid',1.),'negative':('valid',0.),'unknown':('unknown',None),'right_censored':('right_censored',None),'conflict':('conflict',None),'point_only':('insufficient_spatial_support',None)}
        for case,(status,value) in expected.items():
            actual=by_cell[fixture['cases'][case]];assert (actual['status'],actual['value'])==(status,value),case
        audit=call('GET',f'/admin/labels/builds/{bid}/audit');assert audit['passed']
        withdraw={'decision':'withdrawn','score':0,'reason':'Synthetic withdrawal exercise: evidence no longer permitted.','expected_review_id':review_ids['positive.json']}
        call('POST',f"/admin/labels/evidence/{ids['positive.json']}/reviews",withdraw,role='reviewer',expected=201)
        call('GET',f'/admin/labels/builds/{bid}/values',expected=422)
        report.update(passed=True,target_id=tid,build_id=bid,evidence_ids=ids,expected_cases=expected,rows=len(values),audit_before_withdrawal=audit,old_build_blocked_after_withdrawal=True)
    path=Path(a.output);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(report,indent=2));print(json.dumps({'passed':True,'checks':len(report['checks']),'rows':report['rows'],'report':str(path)},indent=2))

if __name__=='__main__':main()



