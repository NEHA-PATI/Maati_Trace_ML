from datetime import datetime,timedelta,timezone
import math
import pytest
from maati_features.contracts import Source,Feature,Calendar,Spec,Build
from maati_features.temporal import normalize,temporal,derived,Value

T=datetime(2026,1,10,tzinfo=timezone.utc)

def row(value=1,days=1,available=None,kind='instant',start=None,issue=None,ident=None,**kw):
    end=T-timedelta(days=days)
    return normalize(dict(observation_id=ident or f'o{days}',source_key='source',source_item_id=f'scene{days}',variable='v',units='u',
        value=value,class_fractions=None,valid_fraction=1,quality_status='valid',native_grid_id='g',phase2_processing_id='p',
        observed_start=start or end,observed_end=end,available_at=available or end+timedelta(hours=1),
        issue_time=issue,time_kind=kind,availability_evidence='provider timestamp',**kw))

def source(**kw):return Source(alias='v',source_key='source',variable='v',units='u',time_kind=kw.pop('time_kind','instant'),max_age_hours=kw.pop('max_age_hours',240),**kw)
def feat(op='latest',**kw):return Feature(name='f',op=op,inputs=('v',),units='u',description='test',**kw)
def calc(rows,f=None,s=None,mode='operational'):return temporal(f or feat(),s or source(),rows,T,T,mode)


def test_late_release_not_known():
    assert calc([row(1,days=2),row(9,days=1,available=T+timedelta(hours=1))]).value==1

def test_unknown_availability_excluded_but_retrospective_allowed():
    r=row();r['available_at']=None
    assert calc([r]).value is None
    assert calc([r],mode='retrospective').value==1

def test_future_observation_never_historical_feature():
    assert calc([row(9,days=-1)],mode='retrospective').value is None

def test_staleness_and_quality():
    assert calc([row(days=11)]).status=='stale'
    r=row();r['valid_fraction']=.1
    assert calc([r]).value is None

def test_rolling_deduplicates_same_time():
    a=row(1);b=row(2,ident='other');b['valid_fraction']=.9
    assert calc([a,b,row(3,days=2)],feat('rolling_mean')).value==2

def test_irregular_slope_per_day():
    f=feat('slope',min_samples=2)
    assert calc([row(2,days=3),row(6,days=1)],f).value==2

def test_anomaly_excludes_current():
    f=feat('anomaly_zscore',min_samples=3)
    v=calc([row(1,days=4),row(2,days=3),row(3,days=2),row(4,days=1)],f)
    assert v.value==pytest.approx(2/math.sqrt(2/3))

def test_zero_variance_not_infinity():
    assert calc([row(1,days=x) for x in range(1,5)],feat('anomaly_zscore',min_samples=3)).status=='zero_baseline_variance'

def test_intervals_total_coverage_and_overlap():
    s=source(time_kind='sum');f=feat('rolling_sum',window_hours=48,min_coverage=1)
    a=row(5,days=0,kind='sum',start=T-timedelta(days=1),available=T)
    b=row(4,days=1,kind='sum',start=T-timedelta(days=2),available=T)
    assert calc([a,b],f,s).value==9
    assert calc([a],f,s).status=='incomplete_coverage'
    b['observed_end']=T-timedelta(hours=12)
    assert calc([a,b],f,s).status=='overlapping_intervals'

def test_partial_interval_not_prorated():
    r=row(100,days=0,kind='sum',start=T-timedelta(days=8),available=T)
    assert calc([r],feat('rolling_sum',window_hours=168),source(time_kind='sum')).value is None

def test_interval_mean_duration_weighted():
    a=row(2,days=0,kind='mean',start=T-timedelta(hours=12),available=T)
    b=row(8,days=.5,kind='mean',start=T-timedelta(days=2),available=T)
    assert calc([a,b],feat('rolling_mean',window_hours=48),source(time_kind='mean')).value==6.5

def test_forecast_uses_one_known_issue():
    old=T-timedelta(hours=12);new=T-timedelta(hours=1)
    a=row(2,days=-1,kind='forecast',start=T,issue=old,available=old)
    b=row(9,days=-2,kind='forecast',start=T+timedelta(days=1),issue=new,available=new)
    f=feat('forecast_mean',horizon_end_hours=48,min_coverage=1)
    s=source(time_kind='forecast',forecast_value_kind='mean')
    assert calc([a,b],f,s).status=='incomplete_coverage'
    b['available_at']=T+timedelta(hours=1)
    f=feat('forecast_mean',horizon_end_hours=24,min_coverage=1)
    assert calc([a,b],f,s).value==2

def test_derived_alignment_and_division():
    a,b=row(2),row(1,days=2)
    values={'a':Value(2,'valid',{'a':a}),'b':Value(1,'valid',{'b':b})}
    f=Feature(name='ratio',op='normalized_difference',inputs=('a','b'),units='1',description='test')
    assert derived(f,values).status=='source_alignment_mismatch'
    f=f.model_copy(update={'alignment':'allow_mixed'})
    assert derived(f,values).value==pytest.approx(1/3)
    values['b'].value=-2
    assert derived(f,values).status=='zero_denominator'

def test_calendar_india_and_dst_rejection():
    c=Calendar(start='2026-01-01',end='2026-01-01')
    assert c.anchors()[0][0].hour==0 and c.anchors()[0][0].minute==30
    with pytest.raises(ValueError,match='AMBIGUOUS'):
        Calendar(start='2026-11-01',end='2026-11-01',timezone='America/New_York',hour=1,minute=30)

def test_sum_requires_true_totals():
    with pytest.raises(ValueError,match='SUM_REQUIRES'):
        Spec(name='test',version='1',sources=(source(),),features=(feat('rolling_sum'),))

def test_forward_reference_and_unit_mismatch():
    with pytest.raises(ValueError,match='EARLIER'):
        Spec(name='test',version='1',sources=(source(),),features=(Feature(name='a',op='ratio',inputs=('x','y'),units='1',description='test'),))
    with pytest.raises(ValueError,match='UNITS_MISMATCH'):
        Spec(name='test',version='1',sources=(source(),),features=(feat().model_copy(update={'units':'wrong'}),))

def test_naive_timestamp_rejected():
    with pytest.raises(ValueError,match='TIMEZONE'):
        normalize({'observed_start':datetime(2026,1,1),'observed_end':T,'available_at':None,'issue_time':None})


def test_static_map_without_fake_acquisition_date():
    r=row();r.update(time_kind='static',observed_start=None,observed_end=None,available_at=T-timedelta(days=365))
    r=normalize(r)
    assert calc([r],s=source(time_kind='static')).value==1
    r['available_at']=None
    assert calc([r],s=source(time_kind='static')).value is None


def test_class_fractions_do_not_average_class_codes():
    r=row();r['units']='class';r['class_fractions']='{"10":0.7,"20":0.3}';r['value']=None
    s=Source(alias='v',source_key='source',variable='v',units='1',time_kind='instant',class_code='10')
    assert calc([r],s=s).value==.7


