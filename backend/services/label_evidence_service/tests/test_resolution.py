from datetime import datetime,timedelta,timezone
import pytest
from maati_labels.contracts import Target
from maati_labels.resolve import resolve,covered

A=datetime(2026,1,1,tzinfo=timezone.utc);CELL='cell'

def target(**kw):
    return Target(name='waterlogging',version='1',description='A reviewed seven-day occurrence outcome.',measurement_key='water',kind=kw.pop('kind','binary_any'),units=kw.pop('units','1'),protocol_reference='reviewed-protocol-v1',**kw)

def ev(value=1,start=2,end=None,group='a',coverage=1,kind='measurement',assertion=None,support='s'):
    a=A+timedelta(days=start);b=A+timedelta(days=start if end is None else end)
    return {'id':f'{group}-{value}-{start}-{end}','review_id':'r','review_score':.95,
        'data':{'measurement_key':'water','kind':kind,'assertion':assertion or ('event_present' if value==1 else 'absence_interval'),'value':value,'units':'1','observed_start':a.isoformat(),'observed_end':b.isoformat(),'source_group':group,'support_id':support},
        'support':[{'h3_index':CELL,'coverage_fraction':coverage,'support_kind':'polygon' if coverage else 'point'}]}

def calc(rows,t=None,cutoff=None):return resolve(t or target(),A,CELL,rows,cutoff or A+timedelta(days=10))


def test_no_report_is_unknown():assert calc([])['status']=='unknown'
def test_confirmed_positive():assert calc([ev()])['value']==1

def test_explicit_full_interval_negative():assert calc([ev(0,0,7)])['value']==0

def test_incomplete_negative_remains_unknown():assert calc([ev(0,0,6)])['status']=='incomplete_negative_coverage'

def test_partial_monitoring_intervals_union():assert calc([ev(0,0,3),ev(0,3,7)])['value']==0

def test_gap_in_monitoring_not_bridged():assert calc([ev(0,0,3),ev(0,4,7)])['value'] is None

def test_independent_negative_sources_must_each_cover_window():
    assert calc([ev(0,0,3,group='a'),ev(0,3,7,group='b')],target(min_independent_sources=2))['value'] is None

def test_positive_negative_disagreement():assert calc([ev(),ev(0,0,7)])['status']=='conflict'

def test_outcome_and_reporting_delay_must_finish():assert calc([ev()],cutoff=A+timedelta(days=7,hours=12))['status']=='right_censored'

def test_uncertain_event_crossing_window_boundary():assert calc([ev(1,-1,1)])['status']=='ambiguous_time'

def test_window_upper_boundary_excluded():assert calc([ev(1,7)])['status']=='unknown'

def test_point_cannot_label_whole_cell():assert calc([ev(coverage=0)])['status']=='insufficient_spatial_support'

def test_low_area_coverage_excluded():assert calc([ev(coverage=.3)])['value'] is None

def test_low_review_score_excluded():
    e=ev();e['review_score']=.3;assert calc([e])['value'] is None

def test_correlated_reports_not_independent():assert calc([ev(),ev(start=3)],target(min_independent_sources=2))['status']=='insufficient_independent_sources'

def test_measured_support_scope_retained():assert calc([ev(coverage=0)],target(spatial_scope='observed_support'))['value']==1

def test_multiple_point_supports_not_merged():assert calc([ev(coverage=0),ev(start=3,coverage=0,support='different')],target(spatial_scope='observed_support'))['status']=='mixed_spatial_support'

def test_proxy_is_not_ground_truth():
    with pytest.raises(ValueError,match='PROXY'):target(evidence_kinds=('proxy',))
    assert calc([ev(kind='proxy')])['value'] is None

def test_numeric_latest_agreement_and_units():
    t=target(kind='numeric_latest',units='1',agreement_tolerance=.1)
    a=ev(.2,start=1,assertion='numeric_measurement');b=ev(.4,start=2,assertion='numeric_measurement')
    assert calc([a,b],t)['value']==.4
    c=ev(.9,start=2,group='b',assertion='numeric_measurement')
    assert calc([a,b,c],t)['status']=='conflict'
    b['data']['units']='wrong'
    with pytest.raises(ValueError,match='UNITS'):calc([b],t)

def test_numeric_out_of_range():
    t=target(kind='numeric_latest',numeric_max=.5)
    assert calc([ev(.9,assertion='numeric_measurement')],t)['status']=='out_of_range'


def test_interval_ending_at_window_start_is_outside():assert calc([ev(1,-2,0)])['status']=='unknown'

def test_interval_ending_at_upper_bound_is_contained():assert calc([ev(1,6,7)])['value']==1


