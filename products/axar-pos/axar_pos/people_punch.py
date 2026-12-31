"""Raw authenticated attendance event reducer (PEOPLE I10).

Persistence, device/session authentication, staff locking and server timestamps
belong to the next adapter. This pure reducer never posts approved attendance,
chooses a wage, classifies a break as paid/unpaid, or repairs source timestamps.
Process events in durable append order, not reordered by device time. Invalid
new events must be kept in the future adapter's review queue, not fabricated as
approved work; exact duplicate delivery has no effect.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Iterable, Literal


class PunchConflict(ValueError):
    """The observation cannot become a normal shift without explicit review."""


@dataclass(frozen=True)
class PunchEvent:
    event_id: str
    tenant_id: str
    staff_id: str
    location_id: int
    device_id: str
    occurred_at: datetime
    kind: Literal['start','break_start','break_end','end']
    position_id: str | None = None
    plan_revision_id: str | None = None


@dataclass(frozen=True)
class ObservedBreak:
    start_at: datetime
    start_event_id: str
    end_at: datetime | None = None
    end_event_id: str | None = None
    # A clock observation does not establish a paid/unpaid break rule.
    classification: None = None


@dataclass(frozen=True)
class ObservedShift:
    location_id: int
    position_id: str | None
    plan_revision_id: str | None
    start_at: datetime
    source_event_ids: tuple[str, ...]
    breaks: tuple[ObservedBreak, ...] = ()
    end_at: datetime | None = None

    @property
    def elapsed_seconds(self) -> int | None:
        return None if self.end_at is None else int((self.end_at-self.start_at).total_seconds())

    @property
    def break_seconds(self) -> int | None:
        if any(b.end_at is None for b in self.breaks):
            return None
        return sum(int((b.end_at-b.start_at).total_seconds()) for b in self.breaks if b.end_at is not None)

    @property
    def payable_seconds(self) -> None:
        return None

    @property
    def requires_review(self) -> bool:
        return True


@dataclass(frozen=True)
class PunchProjection:
    shifts: tuple[ObservedShift, ...]
    open_shift: ObservedShift | None


def _time(at: datetime) -> datetime:
    if not isinstance(at,datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise PunchConflict('an explicit timezone is required')
    return at.astimezone(timezone.utc)


def replay(events: Iterable[PunchEvent], *, tenant_id: str, staff_id: str) -> PunchProjection:
    """Rebuild an employee's observations; duplicate event IDs are exact only.

    Global staff scope prevents overlapping across outlets. Same-site punches
    from distinct authorised devices are possible; the adapter proves that
    authorisation. Only start may select a job/published plan snapshot; subsequent
    actions never silently amend that context. End while paused closes that raw
    pause at the explicitly observed end time but does not assign pay treatment.
    """
    seen: dict[str, PunchEvent] = {}
    done: list[ObservedShift] = []
    active: ObservedShift | None = None
    last: datetime | None = None
    for event in events:
        if event.tenant_id != tenant_id or event.staff_id != staff_id:
            raise PunchConflict('event is outside employee scope')
        if not event.event_id or not event.device_id or type(event.location_id) is not int or event.location_id<=0:
            raise PunchConflict('missing authoritative event identity')
        at = _time(event.occurred_at)
        # Compare absolute instants: same-zone datetime equality ignores fold
        # during the repeated autumn hour. Equivalent UTC/offset retries are
        # the same observation, but an hour-apart reuse of an ID is a conflict.
        event = replace(event, occurred_at=at)
        prior = seen.get(event.event_id)
        if prior is not None:
            if prior != event:
                raise PunchConflict('event identity reused with different observation')
            continue
        if last is not None and at<=last:
            raise PunchConflict('clock order is not strictly increasing')
        if event.kind=='start':
            if active is not None:
                raise PunchConflict('another shift is already open for this employee')
            active=ObservedShift(event.location_id,event.position_id,event.plan_revision_id,at,(event.event_id,))
        else:
            if active is None:
                raise PunchConflict('no open shift')
            if event.location_id!=active.location_id:
                raise PunchConflict('end or pause must refer to the open shift location')
            if event.position_id is not None or event.plan_revision_id is not None:
                raise PunchConflict('job and plan are frozen at shift start')
            paused=bool(active.breaks and active.breaks[-1].end_at is None)
            ids=active.source_event_ids+(event.event_id,)
            if event.kind=='break_start':
                if paused:
                    raise PunchConflict('break already open')
                active=replace(active,source_event_ids=ids,breaks=active.breaks+(ObservedBreak(at,event.event_id),))
            elif event.kind in ('break_end','end'):
                if event.kind=='break_end' and not paused:
                    raise PunchConflict('no open break')
                breaks=active.breaks
                if paused:
                    breaks=breaks[:-1]+(replace(breaks[-1],end_at=at,end_event_id=event.event_id),)
                active=replace(active,source_event_ids=ids,breaks=breaks)
                if event.kind=='end':
                    done.append(replace(active,end_at=at))
                    active=None
            else:
                raise PunchConflict('unknown punch action')
        seen[event.event_id]=event
        last=at
    return PunchProjection(tuple(done),active)
