"""Conscience: what the being may do. Fail-closed.

Owner rules can make the being stricter or freer, but never freer than the hard floor: payments, sending to
others, permanent deletion and paid AI always need the owner's confirmation (root AGENTS.md). The stop switch
beats everything.
"""
from __future__ import annotations

import enum
import fnmatch
from dataclasses import dataclass
from pathlib import Path

from .capabilities import HARD_RISKS, Capability, Risk


class Verdict(enum.Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"   # needs the owner's yes before it runs
    DENY = "deny"


_ORDER = {Verdict.ALLOW: 0, Verdict.CONFIRM: 1, Verdict.DENY: 2}


@dataclass(frozen=True)
class Rule:
    """`pattern` matches capability names (fnmatch, e.g. "fs.*"). Last matching rule wins."""
    pattern: str
    verdict: Verdict
    note: str = ""


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str           # Estonian, for the owner's log


class Conscience:
    def __init__(self, rules: list[Rule] | None = None, stop_file: Path | None = None) -> None:
        self.rules = list(rules or [])
        self.stop_file = stop_file
        self._stopped = False

    # --- stop switch -------------------------------------------------------------------------------------
    def stop(self) -> None:
        self._stopped = True
        if self.stop_file is not None:
            self.stop_file.parent.mkdir(parents=True, exist_ok=True)
            self.stop_file.write_text("stop\n", encoding="utf-8")

    def resume(self) -> None:
        self._stopped = False
        if self.stop_file is not None and self.stop_file.exists():
            self.stop_file.unlink()

    @property
    def stopped(self) -> bool:
        return self._stopped or (self.stop_file is not None and self.stop_file.exists())

    # --- judgement ---------------------------------------------------------------------------------------
    def judge(self, cap: Capability | None) -> Decision:
        if self.stopped:
            return Decision(Verdict.DENY, "peatamislüliti on sees")
        if cap is None:
            return Decision(Verdict.DENY, "tundmatu võimekus")
        if cap.internal:
            return Decision(Verdict.DENY, "sisemist võimekust ei saa mudel kutsuda")

        default = Verdict.ALLOW if cap.risk in (Risk.SAFE, Risk.CAREFUL) else Verdict.CONFIRM
        verdict, reason = default, f"vaikimisi ({cap.risk.value})"
        for rule in self.rules:
            if fnmatch.fnmatchcase(cap.name, rule.pattern):
                verdict, reason = rule.verdict, f"omaniku reegel {rule.pattern!r}" + (f": {rule.note}" if rule.note else "")

        if cap.risk in HARD_RISKS and _ORDER[verdict] < _ORDER[Verdict.CONFIRM]:
            return Decision(Verdict.CONFIRM, f"kõva piir ({cap.risk.value}): vajab alati omaniku kinnitust")
        return Decision(verdict, reason)
