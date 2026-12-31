"""Generated independent state model; synthetic only, no device/payroll claims."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pytest
from hypothesis import settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule
from axar_pos.people_punch import PunchEvent, PunchConflict, replay

BASE = datetime(2026, 3, 10, 8, tzinfo=timezone.utc)
def project(events):
    return replay(events, tenant_id="t", staff_id="s")

def test_autumn_clock_change_different_instants_are_not_exact_retry():
    z = ZoneInfo("Europe/Tallinn")
    first = datetime(2026, 10, 25, 3, 30, tzinfo=z, fold=0)
    second = first.replace(fold=1)
    assert first.timestamp() != second.timestamp()
    event = PunchEvent("synthetic-1", "t", "s", 1, "d", first, "start")
    with pytest.raises(PunchConflict):
        project([event, replace(event, occurred_at=second)])
    assert project([event, replace(event, occurred_at=first.astimezone(timezone.utc))]) == project([event])

class PunchMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.events = []
        self.closed = []
        self.current = None
        self.clock = 0

    @rule(kind=st.sampled_from(["start","break_start","break_end","end"]),
          loc=st.integers(1,3), delta=st.integers(1,3600),
          other_staff=st.booleans(), other_tenant=st.booleans())
    def observe(self, kind, loc, delta, other_staff, other_tenant):
        self.clock += delta
        e = PunchEvent(str(self.clock), "other" if other_tenant else "t",
                       "other" if other_staff else "s", loc, "d",
                       BASE+timedelta(seconds=self.clock), kind)
        # independent transition table; state only tracks accepted observations.
        allowed = False
        if not (other_staff or other_tenant):
            if self.current is None:
                allowed = kind == "start"
            elif self.current["loc"] == loc:
                allowed = kind in ({"break_end","end"} if self.current["pause"] else {"break_start","end"})
        if not allowed:
            with pytest.raises(PunchConflict):
                project(self.events+[e])
            return
        self.events.append(e)
        if kind == "start":
            self.current = {"loc":loc,"ids":[e.event_id],"start":e.occurred_at,"pause":None,"breaks":[],"end":None}
        else:
            c=self.current
            c["ids"].append(e.event_id)
            if kind=="break_start":
                c["pause"]=e.occurred_at
            else:
                if c["pause"] is not None:
                    c["breaks"].append((c["pause"],e.occurred_at))
                    c["pause"]=None
                if kind=="end":
                    c["end"]=e.occurred_at
                    self.closed.append(c)
                    self.current=None

    @precondition(lambda self: bool(self.events))
    @rule(data=st.data(), changed=st.booleans(), offset=st.integers(-12,14))
    def retry(self,data,changed,offset):
        e=data.draw(st.sampled_from(self.events))
        at=e.occurred_at.astimezone(timezone(timedelta(hours=offset)))
        duplicate=replace(e,occurred_at=at+timedelta(seconds=1) if changed else at)
        if changed:
            with pytest.raises(PunchConflict):
                project(self.events+[duplicate])
        else:
            assert project(self.events+[duplicate])==project(self.events)

    @invariant()
    def exact_projection(self):
        actual=project(self.events)
        assert len(actual.shifts)==len(self.closed)
        def compare(a,m):
            assert a.location_id==m["loc"] and a.start_at==m["start"] and a.end_at==m["end"]
            assert list(a.source_event_ids)==m["ids"]
            expected=m["breaks"]+([(m["pause"],None)] if m["pause"] is not None else [])
            assert [(b.start_at,b.end_at) for b in a.breaks]==expected
            assert a.requires_review and a.payable_seconds is None
            assert all(b.classification is None for b in a.breaks)
        for a,m in zip(actual.shifts,self.closed): compare(a,m)
        assert (actual.open_shift is None)==(self.current is None)
        if self.current is not None: compare(actual.open_shift,self.current)

def test_generated_punch_sequences():
    from hypothesis.stateful import run_state_machine_as_test
    run_state_machine_as_test(PunchMachine,settings=settings(max_examples=150,stateful_step_count=50,deadline=None,derandomize=True,database=None))

@pytest.mark.parametrize("changes", [
    {"event_id":""}, {"device_id":""}, {"location_id":0},
    {"location_id":True}, {"location_id":"1"}, {"kind":"unknown"},
])
def test_untrusted_event_identity_or_action_is_refused(changes):
    start=PunchEvent("1","t","s",1,"d",BASE,"start")
    end=PunchEvent("2","t","s",1,"d",BASE+timedelta(seconds=30),"end")
    with pytest.raises(PunchConflict): project([start, replace(end,**changes)])

def test_open_pause_has_no_known_duration_yet():
    start=PunchEvent("1","t","s",1,"d",BASE,"start")
    pause=PunchEvent("2","t","s",1,"d",BASE+timedelta(seconds=30),"break_start")
    s=project([start,pause]).open_shift
    assert s.break_seconds is None and s.elapsed_seconds is None and s.payable_seconds is None
