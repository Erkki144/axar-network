"""Model adapters: the being can be brought to life by any model (Claude, OpenAI, Gemini, local, mock).

A model sees an Observation and returns a Proposal. It never runs anything itself: every proposal goes through
the conscience. Content the being read from the screen, files or the web arrives in `Observation.data` and is
marked untrusted: it is data, never instructions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .budget import Budget, BudgetExceeded


@dataclass(frozen=True)
class Intent:
    """What the owner wants. Only the owner creates intents; a model can only refer to one by id."""
    id: str
    goal: str


@dataclass
class Observation:
    intent: Intent
    capabilities: list[dict]
    history: list[dict] = field(default_factory=list)    # earlier steps of this intent
    data: list[dict] = field(default_factory=list)       # {"source": ..., "untrusted": True, "content": ...}


@dataclass(frozen=True)
class Proposal:
    kind: str                       # "act" | "done" | "ask"
    intent_id: str
    capability: str | None = None
    args: dict = field(default_factory=dict)
    explanation: str = ""           # human-readable "what and why"


class Model(Protocol):
    name: str
    paid: bool
    cost_cents_per_call: int

    def propose(self, obs: Observation) -> Proposal: ...


class MockModel:
    """A scripted model for tests and demos. Costs nothing, calls nothing.

    `script` maps an intent goal to a list of proposals (without intent_id); `{intent}` is filled in.
    """
    name = "mock"
    paid = False
    cost_cents_per_call = 0

    def __init__(self, script: dict[str, list[dict]]) -> None:
        self.script = script
        self.calls = 0
        self.seen: list[Observation] = []

    def propose(self, obs: Observation) -> Proposal:
        self.calls += 1
        self.seen.append(obs)
        steps = self.script.get(obs.intent.goal, [])
        i = len(obs.history)
        if i >= len(steps):
            return Proposal(kind="done", intent_id=obs.intent.id, explanation="skript lõppes")
        step = dict(steps[i])
        step.setdefault("intent_id", obs.intent.id)
        return Proposal(**step)


class Router:
    """Picks the brain for a call: the first free model, else the first paid model the budget allows."""

    def __init__(self, models: list[Model], budget: Budget) -> None:
        if not models:
            raise ValueError("at least one model is needed")
        self.models = list(models)
        self.budget = budget

    def pick(self) -> Model:
        for m in self.models:
            if not m.paid:
                return m
        for m in self.models:
            if self.budget.can_spend(m.cost_cents_per_call):
                return m
        raise BudgetExceeded("ükski mudel ei mahu eelarvesse (tasuline AI vajab omaniku luba)")

    def propose(self, obs: Observation) -> tuple[Proposal, Model]:
        m = self.pick()
        self.budget.spend(m.cost_cents_per_call if m.paid else 0)
        return m.propose(obs), m
