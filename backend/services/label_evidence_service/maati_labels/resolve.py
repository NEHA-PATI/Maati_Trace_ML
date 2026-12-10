"""Conservative labels: unobserved is not absent, disagreement is not majority-voted away."""
from datetime import timedelta
from .contracts import utc


def covered(intervals,start,end):
    intervals=sorted((a,b) for a,b in intervals if b>a)
    if start==end:return any(a<=start<b for a,b in intervals)
    cursor=start
    for a,b in intervals:
        if b<=cursor:continue
        if a>cursor:return False
        cursor=max(cursor,b)
        if cursor>=end:return True
    return False


def resolve(target,anchor,cell,evidence,cutoff):
    lower=anchor+timedelta(hours=target.horizon_start_hours)
    upper=anchor+timedelta(hours=target.horizon_end_hours)
    result={'value':None,'status':'unknown','window_start':lower,'window_end':upper,'evidence':[],'support_ids':[],
            'independent_sources':0,'review_score_min':None,'coverage_fraction_min':None}
    if cutoff<upper+timedelta(hours=target.reporting_delay_hours):result['status']='right_censored';return result
    eligible=[];spatial_rejections=0
    for record in evidence:
        data=record['data']
        if data['measurement_key']!=target.measurement_key or data['kind'] not in target.evidence_kinds:continue
        if record['review_score']<target.min_review_score:continue
        if data['units']!=target.units:raise ValueError('TARGET_EVIDENCE_UNITS_MISMATCH')
        support=next((s for s in record['support'] if s['h3_index']==cell),None)
        if support is None:continue
        a,b=utc(data['observed_start']),utc(data['observed_end'])
        if (b<=lower if a<b else b<lower) or a>=upper:continue
        if target.spatial_scope=='cell' and (support['support_kind']=='point' or support['coverage_fraction']+1e-9<target.min_spatial_fraction):spatial_rejections+=1;continue
        if target.kind=='numeric_latest' and data['assertion']!='numeric_measurement':continue
        if target.kind=='binary_any' and data['assertion']=='numeric_measurement':continue
        eligible.append(dict(record,start=a,end=b,cell_support=support))
    if not eligible:
        result['status']='insufficient_spatial_support' if spatial_rejections else 'unknown';return result
    result.update(evidence=eligible,support_ids=sorted({e['data']['support_id'] for e in eligible}),
                  review_score_min=min(e['review_score'] for e in eligible),coverage_fraction_min=min(e['cell_support']['coverage_fraction'] for e in eligible))
    if target.spatial_scope=='observed_support' and len(result['support_ids'])!=1:
        result['status']='mixed_spatial_support';return result
    def contained(e):return e['start']>=lower and (e['end']<=upper if e['start']<e['end'] else e['end']<upper)
    if target.kind=='numeric_latest':
        eligible=[e for e in eligible if contained(e)]
        if not eligible:result['status']='ambiguous_time';return result
        latest=max(e['end'] for e in eligible);chosen=[e for e in eligible if e['end']==latest]
        values=[e['data']['value'] for e in chosen]
        groups={e['data']['source_group'] for e in chosen};result['independent_sources']=len(groups)
        if any((target.numeric_min is not None and v<target.numeric_min) or (target.numeric_max is not None and v>target.numeric_max) for v in values):result['status']='out_of_range';return result
        if max(values)-min(values)>target.agreement_tolerance:result['status']='conflict';return result
        if len(groups)<target.min_independent_sources:result['status']='insufficient_independent_sources';return result
        per_group=[[e['data']['value'] for e in chosen if e['data']['source_group']==g] for g in sorted(groups)]
        result['value']=sum(sum(v)/len(v) for v in per_group)/len(per_group);result['status']='valid';return result
    positive=[e for e in eligible if e['data']['assertion']=='event_present' and contained(e)]
    ambiguous=[e for e in eligible if e['data']['assertion']=='event_present' and e not in positive]
    negative=[e for e in eligible if e['data']['assertion']=='absence_interval']
    negatives=[(e['start'],e['end']) for e in negative]
    if any(covered(negatives,e['start'],e['end']) for e in positive):result['status']='conflict';return result
    if positive:
        groups={e['data']['source_group'] for e in positive};result['independent_sources']=len(groups)
        if len(groups)<target.min_independent_sources:result['status']='insufficient_independent_sources';return result
        result['value']=1.;result['status']='valid';return result
    if ambiguous:result['status']='ambiguous_time';return result
    # Every independent negative source must cover the entire outcome interval.
    groups={e['data']['source_group'] for e in negative}
    full={g for g in groups if covered([(e['start'],e['end']) for e in negative if e['data']['source_group']==g],lower,upper)}
    result['independent_sources']=len(full)
    if len(full)>=target.min_independent_sources:result['value']=0.;result['status']='valid'
    else:result['status']='incomplete_negative_coverage' if negative else 'unknown'
    return result


