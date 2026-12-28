"""Bounded explicit-state exploration; real reducer vs independent transition table."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import product
from axar_pos.people_punch import PunchEvent, PunchConflict, replay
import pytest

def test_bounded_all_three_location_transitions_and_retries():
    start=datetime(2026,1,1,tzinfo=timezone.utc)
    actions=tuple(product(range(1,4),("start","break_start","break_end","end")))
    frontier=[((), ("idle",None))]
    checked=accepted=rejected=retries=0
    for step in range(1,7):
        following=[]
        for prefix,(state,location) in frontier:
            for loc,kind in actions:
                event=PunchEvent(str(step),"t","s",loc,"d",start+timedelta(seconds=step),kind)
                old=replay(prefix,tenant_id="t",staff_id="s")
                # Independent table: None is a prohibited edge.
                if state=="idle":
                    nxt=("work",loc) if kind=="start" else None
                elif loc!=location:
                    nxt=None
                else:
                    nxt={("work","break_start"):("pause",loc),("work","end"):("idle",None),
                         ("pause","break_end"):("work",loc),("pause","end"):("idle",None)}.get((state,kind))
                checked+=1
                if nxt is None:
                    with pytest.raises(PunchConflict): replay(prefix+(event,),tenant_id="t",staff_id="s")
                    rejected+=1; continue
                newprefix=prefix+(event,)
                p=replay(newprefix,tenant_id="t",staff_id="s")
                actual=("idle",None) if p.open_shift is None else (
                    "pause" if p.open_shift.breaks and p.open_shift.breaks[-1].end_at is None else "work",p.open_shift.location_id)
                assert actual==nxt
                assert len(p.shifts)==len(old.shifts)+(kind=="end")
                assert p.shifts[:len(old.shifts)]==old.shifts
                assert all(x.payable_seconds is None and x.requires_review for x in p.shifts)
                if p.open_shift is not None: assert p.open_shift.payable_seconds is None
                for earlier in newprefix:
                    assert replay(newprefix+(earlier,),tenant_id="t",staff_id="s")==p
                    with pytest.raises(PunchConflict):
                        replay(newprefix+(replace(earlier,device_id="other"),),tenant_id="t",staff_id="s")
                    retries+=2
                accepted+=1
                if step<6: following.append((newprefix,nxt))
        frontier=following
    print(f"bounded model: depth=6 sites=3 edges={checked} allowed={accepted} rejected={rejected} retries={retries}")
    assert checked==accepted+rejected and checked>1000 and retries>1000
