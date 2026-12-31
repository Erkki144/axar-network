"""Independent raw punch state acceptance, synthetic; no pay inference."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
import random
import pytest
from axar_pos.people_punch import PunchEvent, PunchConflict, replay

BASE=datetime(2026,3,10,8,tzinfo=timezone.utc)

def e(n,kind,loc=1,job=None,plan=None,staff='worker-a',tenant='t-a',device='till-a'):
    return PunchEvent(event_id=f'event-{n}',tenant_id=tenant,staff_id=staff,location_id=loc,device_id=device,
                      occurred_at=BASE+timedelta(minutes=n),kind=kind,position_id=job,plan_revision_id=plan)


def test_exact_replay_and_original_breaks_are_not_payroll():
    start=e(0,'start',job='job-a',plan='plan-rev1')
    br=e(30,'break_start'); resume=e(45,'break_end',device='till-b'); end=e(120,'end')
    result=replay([start,br,resume,end,start,br,end],tenant_id='t-a',staff_id='worker-a')
    assert result.open_shift is None and len(result.shifts)==1
    shift=result.shifts[0]
    assert (shift.position_id,shift.plan_revision_id,shift.location_id)==('job-a','plan-rev1',1)
    assert shift.source_event_ids==('event-0','event-30','event-45','event-120')
    assert shift.elapsed_seconds==7200 and shift.break_seconds==900
    assert shift.breaks[0].classification is None and shift.payable_seconds is None
    assert shift.requires_review
    assert replay([start,br,resume,end],tenant_id='t-a',staff_id='worker-a')==result


@pytest.mark.parametrize('bad',[e(10,'start'),e(10,'end',loc=2),e(10,'break_end'),e(10,'end',staff='worker-b'),e(10,'end',tenant='t-b'),e(10,'end',job='changed'),e(-1,'end'),replace(e(10,'end'),event_id='event-0')])
def test_invalid_or_conflicting_events_never_guess_a_shift(bad):
    with pytest.raises(PunchConflict):
        replay([e(0,'start'),bad],tenant_id='t-a',staff_id='worker-a')


def test_open_break_closes_at_explicit_shift_end_and_needs_review():
    p=replay([e(0,'start'),e(30,'break_start'),e(60,'end')],tenant_id='t-a',staff_id='worker-a')
    s=p.shifts[0]
    assert s.position_id is None and s.plan_revision_id is None
    assert s.breaks[0].end_at==s.end_at and s.breaks[0].classification is None
    assert s.break_seconds==1800 and s.payable_seconds is None and s.requires_review


def test_missing_or_duplicate_transition_and_reverse_clock_are_refused():
    for events in ([e(1,'end')],[e(0,'start'),e(1,'break_start'),e(2,'break_start')],
                   [e(0,'start'),e(1,'end'),e(1,'start')],
                   [replace(e(0,'start'),occurred_at=BASE.replace(tzinfo=None))]):
        with pytest.raises(PunchConflict):replay(events,tenant_id='t-a',staff_id='worker-a')


def test_many_valid_workdays_and_duplicate_delivery_never_overlap_or_infer_pay():
    rng=random.Random(27)
    for _ in range(250):
        n=0; events=[]; expected=[]
        for loc in (1,2,1):
            dur=rng.randint(30,180); pause=rng.randint(1,dur-2); length=rng.randint(1,dur-pause-1)
            events += [e(n,'start',loc),e(n+pause,'break_start',loc),e(n+pause+length,'break_end',loc),e(n+dur,'end',loc)]
            expected.append((loc,dur*60,length*60)); n+=dur+rng.randint(1,10)
        deliveries=events+events[::-1]
        got=replay(deliveries,tenant_id='t-a',staff_id='worker-a')
        assert [(s.location_id,s.elapsed_seconds,s.break_seconds) for s in got.shifts]==expected
        assert all(s.payable_seconds is None and s.requires_review for s in got.shifts)
        assert all(a.end_at < b.start_at for a,b in zip(got.shifts,got.shifts[1:]))
