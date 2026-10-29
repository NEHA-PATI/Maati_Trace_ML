"""Causal temporal reductions. Inputs are physical observations, never model labels."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import statistics
from .contracts import utc


@dataclass
class Value:
    value: float | None = None
    status: str = 'missing'
    rows: dict = field(default_factory=dict)
    coverage: float | None = None

    def result(self, number, status='valid'):
        if number is None or not math.isfinite(number):
            return Value(None, 'nonfinite_result', self.rows, self.coverage)
        self.value, self.status = float(number), status
        return self


def normalize(row):
    r = dict(row)
    for k in ('observed_start','observed_end','available_at','issue_time'):
        r[k] = utc(r[k]) if r.get(k) is not None else None
    if r['time_kind']=='static' and r['observed_start'] is None and r['observed_end'] is None:
        pass
    elif not r['observed_start'] or not r['observed_end'] or r['observed_start'] > r['observed_end']:
        raise ValueError('INVALID_OBSERVATION_INTERVAL')
    if r['time_kind'] in ('sum','mean','composite','forecast') and r['observed_start'] == r['observed_end']:
        raise ValueError('EMPTY_OBSERVATION_INTERVAL')
    if r['time_kind']=='forecast' and (r['issue_time'] is None or r['issue_time']>r['observed_start']):
        raise ValueError('INVALID_FORECAST_ISSUE_TIME')
    if r['time_kind']!='forecast' and r['available_at'] is not None and r['observed_end'] is not None and r['available_at']<r['observed_end']:
        raise ValueError('OBSERVATION_AVAILABLE_BEFORE_COMPLETE')
    if not 0 <= float(r['valid_fraction']) <= 1:
        raise ValueError('INVALID_VALID_FRACTION')
    return r


def scalar(row, source):
    if source.class_code is not None:
        import json
        fractions = row.get('class_fractions')
        if fractions is None:return None
        fractions = json.loads(fractions) if isinstance(fractions,str) else fractions
        if not fractions or any(not math.isfinite(float(v)) or not 0<=v<=1 for v in fractions.values()) or not math.isclose(sum(fractions.values()),1,abs_tol=1e-6):
            raise ValueError('INVALID_CLASS_FRACTIONS')
        return float(fractions.get(source.class_code,0.0))
    if row['units'] != source.units:raise ValueError('SOURCE_UNITS_MISMATCH')
    v=row.get('value')
    return float(v) if v is not None and math.isfinite(float(v)) else None


def eligible(rows, source, anchor, cutoff, mode):
    result=[]
    for original in rows:
        if (original['source_key'],original['variable']) != (source.source_key,source.variable):continue
        r=original
        if r['time_kind'] != source.time_kind:raise ValueError('SOURCE_TIME_KIND_MISMATCH')
        if r['quality_status']!='valid' or r['valid_fraction']<source.min_valid_fraction:continue
        if mode=='operational' and (r['available_at'] is None or r['available_at']>cutoff or not r.get('availability_evidence') or r['availability_evidence'].lower() in ('unknown','assumed')):continue
        if source.time_kind=='forecast':
            if r['issue_time'] is None or r['issue_time']>cutoff:continue
        elif r['observed_end'] is not None and r['observed_end']>anchor:continue
        v=scalar(r,source)
        if v is None or (source.value_min is not None and v<source.value_min) or (source.value_max is not None and v>source.value_max):continue
        result.append(dict(r,_value=v))
    return result


def rank(r):
    # Same-time ties favor quality, then stable source identity. No implicit cross-provider blending.
    return (r['valid_fraction'],r['source_item_id'],r['observation_id'])


def unique_intervals(rows):
    selected={}
    for r in rows:
        k=(r['observed_start'],r['observed_end'])
        if k not in selected or rank(r)>rank(selected[k]):selected[k]=r
    return sorted(selected.values(),key=lambda r:(r['observed_end'],r['observed_start'],r['observation_id']))


def value_for(rows, coverage=None, status='missing'):
    return Value(None,status,{r['observation_id']:r for r in rows},coverage)


def temporal(feature, source, all_rows, anchor, cutoff, mode):
    rows=eligible(all_rows,source,anchor,cutoff,mode)
    if not rows:return Value(status='no_eligible_observation')
    if feature.op=='latest':
        r=max(rows,key=lambda x:(x['observed_end'] or x['available_at'] or datetime.min.replace(tzinfo=timezone.utc),*rank(x)))
        if source.time_kind!='static' and (anchor-r['observed_end']).total_seconds()/3600>source.max_age_hours:
            return Value(status='stale')
        return value_for([r],1).result(r['_value'])
    forecast=feature.op.startswith('forecast_')
    if forecast:
        # One issuance only: do not fill gaps with older forecast runs.
        issue=max(r['issue_time'] for r in rows)
        if (anchor-issue).total_seconds()/3600>source.max_age_hours:return Value(status='stale_forecast')
        rows=[r for r in rows if r['issue_time']==issue]
        lower=anchor+timedelta(hours=feature.horizon_start_hours)
        upper=anchor+timedelta(hours=feature.horizon_end_hours)
    else:
        lower=anchor-timedelta(hours=feature.window_hours);upper=anchor
    rows=unique_intervals([r for r in rows if r['observed_end']>lower and r['observed_end']<=upper and (source.time_kind=='instant' or r['observed_start']>=lower)])
    if not rows:return Value(status='empty_window')
    if not forecast and (anchor-max(r['observed_end'] for r in rows)).total_seconds()/3600>source.max_age_hours:return Value(status='stale')
    is_interval=source.time_kind in ('mean','sum','forecast')
    if is_interval:
        ordered=sorted(rows,key=lambda x:x['observed_start'])
        if any(b['observed_start']<a['observed_end'] for a,b in zip(ordered,ordered[1:])):
            return value_for(rows,status='overlapping_intervals')
        duration=sum((r['observed_end']-r['observed_start']).total_seconds() for r in rows)
        coverage=min(1.,duration/(upper-lower).total_seconds())
    else:
        # Coverage counts occupied cadence bins, not raw scene count.
        step=feature.expected_step_hours
        coverage=None if step is None else min(1.,len({int(max(0,(r['observed_end']-lower).total_seconds()-1e-6)//(step*3600)) for r in rows})/math.ceil((upper-lower).total_seconds()/(step*3600)))
    out=value_for(rows,coverage)
    if len(rows)<feature.min_samples:return value_for(rows,coverage,'insufficient_samples')
    if feature.min_coverage and (coverage is None or coverage+1e-12<feature.min_coverage):
        return value_for(rows,coverage,'incomplete_coverage')
    vals=[r['_value'] for r in rows]
    op=feature.op
    if op in ('rolling_sum','forecast_sum'):return out.result(sum(vals))
    if op in ('rolling_mean','forecast_mean'):
        if is_interval:
            weights=[(r['observed_end']-r['observed_start']).total_seconds() for r in rows]
            return out.result(sum(v*w for v,w in zip(vals,weights))/sum(weights))
        return out.result(statistics.mean(vals))
    if op=='rolling_min':return out.result(min(vals))
    if op=='rolling_max':return out.result(max(vals))
    if op=='rolling_std':return out.result(statistics.pstdev(vals))
    if op=='delta':
        if len(vals)<2:return value_for(rows,coverage,'insufficient_samples')
        return out.result(vals[-1]-vals[0])
    if op=='slope':
        x=[(r['observed_end']-rows[0]['observed_end']).total_seconds()/86400 for r in rows]
        mx,my=statistics.mean(x),statistics.mean(vals)
        denominator=sum((a-mx)**2 for a in x)
        if denominator<feature.epsilon:return value_for(rows,coverage,'zero_time_span')
        return out.result(sum((a-mx)*(b-my) for a,b in zip(x,vals))/denominator)
    if op=='anomaly_zscore':
        # Compare current observation to strictly earlier observations, excluding itself.
        current=rows[-1];history=[r['_value'] for r in rows if r['observed_end']<current['observed_end']]
        if len(history)<feature.min_samples:return value_for(rows,coverage,'insufficient_history')
        std=statistics.pstdev(history)
        if std<=feature.epsilon:return value_for(rows,coverage,'zero_baseline_variance')
        return out.result((current['_value']-statistics.mean(history))/std)
    raise ValueError('UNSUPPORTED_OPERATOR')


def derived(feature, values):
    a,b=(values[k] for k in feature.inputs)
    rows={**a.rows,**b.rows};coverage=min(x for x in (a.coverage,b.coverage) if x is not None) if a.coverage is not None or b.coverage is not None else None
    out=Value(rows=rows,coverage=coverage)
    if a.value is None or b.value is None:out.status='missing_dependency';return out
    if feature.alignment=='same_item':
        identity=lambda v:{(r['source_key'],r['source_item_id'],r.get('phase2_processing_id'),r['native_grid_id']) for r in v.rows.values()}
        if identity(a)!=identity(b):out.status='source_alignment_mismatch';return out
    if feature.max_input_skew_hours is not None and rows:
        ends=[r['observed_end'] for r in rows.values() if r['observed_end'] is not None]
        if ends and (max(ends)-min(ends)).total_seconds()/3600>feature.max_input_skew_hours:
            out.status='temporal_alignment_mismatch';return out
    x,y=a.value,b.value
    if feature.op=='difference':return out.result(x-y)
    if feature.op=='multiply':return out.result(x*y)
    denominator=y if feature.op=='ratio' else x+y
    if abs(denominator)<=feature.epsilon:out.status='zero_denominator';return out
    return out.result(x/denominator if feature.op=='ratio' else (x-y)/denominator)


