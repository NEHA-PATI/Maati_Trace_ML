import calendar
import json
from datetime import date,datetime,timedelta
from pathlib import Path
import h3
from .contracts import Build,Spec,utc
from .storage import sha256


def plan(template,cells,start,end,output):
    start,end=date.fromisoformat(start),date.fromisoformat(end)
    if end<start:raise ValueError('INVALID_DATE_RANGE')
    if not cells or len(cells)>2000000:raise ValueError('CELL_PLAN_BUDGET_1_TO_2000000')
    if len(cells)!=len(set(cells)):raise ValueError('DUPLICATE_TARGET_CELLS')
    owners={}
    for c in cells:
        if not h3.is_valid_cell(c) or h3.get_resolution(c)!=12:raise ValueError('RES12_CELLS_REQUIRED')
        owners.setdefault(h3.cell_to_parent(c,8),[]).append(c)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists():raise ValueError('PLAN_OUTPUT_EXISTS')
    n=0
    with output.open('x') as stream:
        d=start
        while d<=end:
            last=min(end,date(d.year,d.month,calendar.monthrange(d.year,d.month)[1]))
            for owner,group in sorted(owners.items()):
                budget=template.get('max_output_rows',2000000)
                days=max(1,min(31,budget//(len(group)*len(template['spec']['features']))))
                part=d
                while part<=last:
                    part_end=min(last,part+timedelta(days=days-1))
                    value=json.loads(json.dumps(template));value['cells']=sorted(group)
                    value.setdefault('calendar',{}).update(start=part.isoformat(),end=part_end.isoformat())
                    build=Build.model_validate(value)
                    n+=1
                    if n>10000:raise ValueError('PLAN_JOB_BUDGET_10000')
                    stream.write(build.model_dump_json()+'\n')
                    part=part_end+timedelta(days=1)
            d=last+timedelta(days=1)
    receipt={'complete':True,'builds':n,'owners':len(owners),'sha256':sha256(output)}
    output.with_suffix(output.suffix+'.receipt.json').write_text(json.dumps(receipt,indent=2))
    return receipt


def impact(spec,event_start,event_end):
    spec=Spec.model_validate(spec);start,end=utc(event_start),utc(event_end)
    if end<start:raise ValueError('INVALID_EVENT_INTERVAL')
    if any(s.time_kind=='static' for s in spec.sources):
        return {'all_requested_anchors':True,'reason':'Static corrections may affect every anchor; narrow to the changed alias before planning.'}
    before=max((f.horizon_end_hours for f in spec.features if f.op.startswith('forecast_')),default=0)
    after=max([s.max_age_hours for s in spec.sources]+[f.window_hours for f in spec.features])
    return {'candidate_anchor_start':(start-timedelta(hours=before)).isoformat(),'candidate_anchor_end':(end+timedelta(hours=after)).isoformat(),
        'policy':'Conservative superset. Freeze corrected snapshot IDs and regenerate bounded builds; never overwrite old builds.'}


