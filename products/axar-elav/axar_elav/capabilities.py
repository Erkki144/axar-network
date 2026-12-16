"""Capability map: what the computer can do, spoken in the computer's own language.

A capability is one thing a tool can do ("fs.write", "calendar.create"). Each capability may have several
implementations on different channels; the being always uses the cheapest channel that works, and falls
back down the ladder (API -> CLI -> keys -> structure -> pixels) only when a cheaper one fails.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Callable

# Cheapest first. Pixels are the last resort, not the default.
CHANNELS = ("api", "cli", "keys", "structure", "pixels")


class Risk(enum.Enum):
    """How dangerous a capability is. HARD risks always need the owner's confirmation (see conscience)."""
    SAFE = "safe"              # reading, writing inside the sandbox with undo
    CAREFUL = "careful"        # changes that can be undone but matter
    PAYMENT = "payment"        # money leaves: HARD
    SEND = "send"              # something reaches other people: HARD
    DELETE = "delete"          # permanent deletion: HARD
    PAID_AI = "paid_ai"        # paid model usage: HARD


HARD_RISKS = frozenset({Risk.PAYMENT, Risk.SEND, Risk.DELETE, Risk.PAID_AI})


class CapabilityError(Exception):
    """An implementation could not do its job; the next channel may be tried."""


@dataclass
class Result:
    """What happened. `undo` is an internal capability call that reverses the action, if one exists."""
    ok: bool
    output: Any = None
    undo: dict | None = None   # {"capability": "_name", "args": {...}}
    channel: str = ""


Handler = Callable[[dict], Result]


@dataclass
class Capability:
    name: str
    description: str           # Estonian, shown to the model and in the owner's log
    risk: Risk
    params: dict[str, str] = field(default_factory=dict)   # name -> short description
    implementations: dict[str, Handler] = field(default_factory=dict)  # channel -> handler
    internal: bool = False     # internal capabilities (undo helpers) are never offered to a model

    def spec(self) -> dict:
        """The part a model may see: no handlers, no internals."""
        return {"name": self.name, "description": self.description, "risk": self.risk.value,
                "params": dict(self.params), "channels": [c for c in CHANNELS if c in self.implementations]}


class Registry:
    def __init__(self) -> None:
        self._caps: dict[str, Capability] = {}

    def add(self, cap: Capability) -> Capability:
        if cap.name in self._caps:
            raise ValueError(f"capability already registered: {cap.name}")
        unknown = set(cap.implementations) - set(CHANNELS)
        if unknown:
            raise ValueError(f"unknown channel(s) for {cap.name}: {sorted(unknown)}")
        if not cap.implementations:
            raise ValueError(f"capability {cap.name} has no implementation")
        self._caps[cap.name] = cap
        return cap

    def get(self, name: str) -> Capability | None:
        return self._caps.get(name)

    def public_specs(self) -> list[dict]:
        return [c.spec() for c in self._caps.values() if not c.internal]

    def run(self, name: str, args: dict) -> Result:
        """Run the cheapest channel that works; fall down the ladder on CapabilityError."""
        cap = self._caps.get(name)
        if cap is None:
            raise KeyError(name)
        errors: list[str] = []
        for channel in CHANNELS:
            handler = cap.implementations.get(channel)
            if handler is None:
                continue
            try:
                result = handler(dict(args))
            except CapabilityError as exc:
                errors.append(f"{channel}: {exc}")
                continue
            result.channel = channel
            return result
        return Result(ok=False, output="; ".join(errors) or "no channel worked")
