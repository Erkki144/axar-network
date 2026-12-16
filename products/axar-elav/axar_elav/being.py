"""AXAR ELAV: the being. It takes the owner's intents and moves them forward on its own, within the conscience.

Flow for one intent:
1. If a compiled workflow exists for the goal, replay it without any model call (think once, do many times).
   Every replayed step is still judged by the conscience. If a step fails, the lesson is stored, the workflow is
   dropped and the being falls back to thinking.
2. Otherwise ask a model (through the router and budget) for the next step, judge it, run it, log it.
3. When the model says "done", the successful steps become a compiled workflow.
Actions that need the owner wait in `pending`; the being never runs them on its own.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .budget import BudgetExceeded
from .capabilities import Registry
from .conscience import Conscience, Verdict
from .memory import Memory
from .models import Intent, Observation, Proposal, Router

# Capabilities whose output is content from outside the owner's instructions: always untrusted data.
CONTENT_CAPABILITIES = frozenset({"fs.read", "fs.list"})


@dataclass
class Outcome:
    status: str                      # done | waiting_owner | failed | stopped | budget
    note: str = ""
    model_calls: int = 0
    replayed: bool = False
    pending: list[str] = field(default_factory=list)


class Being:
    def __init__(self, registry: Registry, router: Router, conscience: Conscience, memory: Memory,
                 max_steps: int = 25) -> None:
        self.registry = registry
        self.router = router
        self.conscience = conscience
        self.memory = memory
        self.max_steps = max_steps

    # --- the owner's side --------------------------------------------------------------------------------
    def want(self, goal: str) -> Intent:
        goal = " ".join(goal.split())
        if not goal:
            raise ValueError("kavatsus ei saa olla tühi")
        iid = self.memory.add_intent(goal)
        self.memory.log("intent", intent_id=iid, explanation=f"omanik tahab: {goal}")
        return Intent(iid, goal)

    def approve(self, pending_id: str) -> Outcome:
        p = self.memory.pending_one(pending_id)
        if p is None or p["status"] != "waiting":
            raise KeyError(pending_id)
        if self.conscience.stopped:
            return Outcome("stopped", "peatamislüliti on sees")
        cap = self.registry.get(p["capability"])
        if cap is None or cap.internal:
            self.memory.set_pending(pending_id, "rejected")
            return Outcome("failed", "tundmatu võimekus")
        self.memory.set_pending(pending_id, "approved")
        self.memory.log("approved", intent_id=p["intent_id"], capability=p["capability"], args=p["args"],
                        explanation="omanik kinnitas")
        self._execute(p["intent_id"], p["capability"], p["args"], p["explanation"], verdict="owner", model=None)
        row = self.memory.intent(p["intent_id"])
        return self.run(Intent(row["id"], row["goal"]))

    def reject(self, pending_id: str) -> None:
        p = self.memory.pending_one(pending_id)
        if p is None:
            raise KeyError(pending_id)
        self.memory.set_pending(pending_id, "rejected")
        self.memory.set_intent(p["intent_id"], "failed", "omanik keeldus")
        self.memory.log("rejected", intent_id=p["intent_id"], capability=p["capability"], explanation="omanik keeldus")

    def rewind(self, n: int = 1) -> int:
        """Undo the last n undoable actions. Allowed even when stopped: rewinding is the safe direction."""
        done = 0
        for e in self.memory.undoable(n):
            r = self.registry.run(e["undo"]["capability"], e["undo"]["args"])
            self.memory.log("undo", intent_id=e["intent_id"], capability=e["undo"]["capability"], ok=r.ok,
                            explanation=f"tagasi: {e['capability']} ({e['explanation']})")
            if r.ok:
                self.memory.mark_undone(e["id"])
                done += 1
        return done

    def run_open(self) -> list[Outcome]:
        """The night shift: move every open intent forward."""
        return [self.run(Intent(r["id"], r["goal"])) for r in self.memory.intents("open")]

    # --- the being's side --------------------------------------------------------------------------------
    def run(self, intent: Intent) -> Outcome:
        if self.conscience.stopped:
            return self._finish(intent, Outcome("stopped", "peatamislüliti on sees"), keep_open=True)
        if self.memory.pending() and any(p["intent_id"] == intent.id for p in self.memory.pending()):
            return Outcome("waiting_owner", "ootab omaniku kinnitust",
                           pending=[p["id"] for p in self.memory.pending() if p["intent_id"] == intent.id])

        steps = self.memory.workflow(intent.goal)
        if steps is not None and not self.memory.done_actions(intent.id):
            out = self._replay(intent, steps)
            if out is not None:
                return out
        return self._think(intent)

    def _replay(self, intent: Intent, steps: list[dict]) -> Outcome | None:
        self.memory.log("replay", intent_id=intent.id, explanation=f"kompileeritud töövoog ({len(steps)} sammu)")
        for s in steps:
            decision = self.conscience.judge(self.registry.get(s["capability"]))
            if decision.verdict is Verdict.DENY:
                return self._finish(intent, Outcome("stopped" if self.conscience.stopped else "failed",
                                                    decision.reason, replayed=True))
            if decision.verdict is Verdict.CONFIRM:
                pid = self._hold(intent, s["capability"], s["args"], s.get("explanation", ""), decision.reason)
                return Outcome("waiting_owner", decision.reason, replayed=True, pending=[pid])
            ok, err = self._execute(intent.id, s["capability"], s["args"], s.get("explanation", ""),
                                    verdict=decision.verdict.value, model=None)
            if not ok:
                self.memory.fail(intent.goal, s["capability"], err)
                self.memory.drop_workflow(intent.goal)
                self.rewind(len(self.memory.done_actions(intent.id)))
                self.memory.log("relearn", intent_id=intent.id, explanation=f"töövoog takerdus ({err}); mõtlen uuesti")
                return None
        self.memory.used_workflow(intent.goal)
        return self._finish(intent, Outcome("done", "kompileeritud töövoog, mudelit ei kutsutud", replayed=True))

    def _think(self, intent: Intent) -> Outcome:
        calls = 0
        while True:
            history = [{"capability": e["capability"], "args": e["args"], "ok": True}
                       for e in self.memory.done_actions(intent.id)]
            if len(history) >= self.max_steps or calls >= self.max_steps:
                return self._finish(intent, Outcome("failed", "liiga palju samme", model_calls=calls))
            if self.conscience.stopped:
                return self._finish(intent, Outcome("stopped", "peatamislüliti on sees", model_calls=calls),
                                    keep_open=True)
            obs = Observation(intent=intent, capabilities=self.registry.public_specs(), history=history,
                              data=self._untrusted_data(intent.id))
            try:
                proposal, model = self.router.propose(obs)
            except BudgetExceeded as exc:
                return self._finish(intent, Outcome("budget", str(exc), model_calls=calls), keep_open=True)
            calls += 1
            out = self._handle(intent, proposal, model.name, calls)
            if out is not None:
                return out

    def _handle(self, intent: Intent, p: Proposal, model: str, calls: int) -> Outcome | None:
        if p.intent_id != intent.id:
            # A proposal that serves some other "intent" (e.g. text injected through a web page) is refused.
            self.memory.log("refused", intent_id=intent.id, capability=p.capability, model=model,
                            explanation="ettepanek ei teeninud omaniku kavatsust")
            return self._finish(intent, Outcome("failed", "ettepanek ei teeninud omaniku kavatsust", model_calls=calls))
        if p.kind == "done":
            steps = [{"capability": e["capability"], "args": e["args"], "explanation": e["explanation"]}
                     for e in self.memory.done_actions(intent.id)]
            if steps:
                self.memory.save_workflow(intent.goal, steps)
            return self._finish(intent, Outcome("done", p.explanation or "valmis", model_calls=calls))
        if p.kind == "ask":
            self.memory.log("ask", intent_id=intent.id, model=model, explanation=p.explanation)
            return self._finish(intent, Outcome("waiting_owner", p.explanation, model_calls=calls), keep_open=True)
        if p.kind != "act" or not p.capability:
            return self._finish(intent, Outcome("failed", f"arusaamatu ettepanek: {p.kind}", model_calls=calls))

        decision = self.conscience.judge(self.registry.get(p.capability))
        if decision.verdict is Verdict.DENY:
            self.memory.log("denied", intent_id=intent.id, capability=p.capability, args=p.args, model=model,
                            verdict="deny", explanation=f"{p.explanation} — keelatud: {decision.reason}")
            return self._finish(intent, Outcome("stopped" if self.conscience.stopped else "failed", decision.reason,
                                                model_calls=calls), keep_open=self.conscience.stopped)
        if decision.verdict is Verdict.CONFIRM:
            pid = self._hold(intent, p.capability, p.args, p.explanation, decision.reason)
            return Outcome("waiting_owner", decision.reason, model_calls=calls, pending=[pid])
        ok, err = self._execute(intent.id, p.capability, p.args, p.explanation, verdict="allow", model=model)
        if not ok:
            self.memory.fail(intent.goal, p.capability, err)
        return None

    # --- helpers -----------------------------------------------------------------------------------------
    def _execute(self, intent_id: str, capability: str, args: dict, explanation: str, *, verdict: str,
                 model: str | None) -> tuple[bool, str]:
        r = self.registry.run(capability, args)
        self.memory.log("act" if r.ok else "act_failed", intent_id=intent_id, capability=capability, args=args,
                        verdict=verdict, ok=r.ok, channel=r.channel, model=model, explanation=explanation,
                        output=r.output, undo=r.undo if r.ok else None)
        return r.ok, "" if r.ok else str(r.output)

    def _hold(self, intent: Intent, capability: str, args: dict, explanation: str, reason: str) -> str:
        pid = self.memory.add_pending(intent.id, capability, args, explanation, reason)
        self.memory.log("waiting", intent_id=intent.id, capability=capability, args=args, verdict="confirm",
                        explanation=f"{explanation} — ootab omanikku: {reason}")
        return pid

    def _untrusted_data(self, intent_id: str) -> list[dict]:
        return [{"source": e["capability"], "untrusted": True, "content": e["output"]}
                for e in self.memory.done_actions(intent_id) if e["capability"] in CONTENT_CAPABILITIES]

    def _finish(self, intent: Intent, out: Outcome, keep_open: bool = False) -> Outcome:
        if not keep_open:
            self.memory.set_intent(intent.id, out.status, out.note)
        self.memory.log("outcome", intent_id=intent.id, explanation=f"{out.status}: {out.note}")
        return out

    # --- explanation in plain language -------------------------------------------------------------------
    def explain(self, limit: int = 50) -> list[str]:
        lines = []
        for e in self.memory.events()[-limit:]:
            what = e["capability"] or ""
            via = f" [{e['channel']}]" if e["channel"] else ""
            who = f" ({e['model']})" if e["model"] else ""
            lines.append(f"#{e['id']} {e['kind']}{who}: {what}{via} {e['explanation']}".rstrip())
        return lines


def open_being(home: Path, router: Router, rules=None, max_steps: int = 25) -> Being:
    """A being living in `home`: sandbox/ for files, memory.sqlite3, STOP file as the kill switch."""
    from . import fs_tools

    home = Path(home)
    reg = Registry()
    fs_tools.register(reg, home / "sandbox")
    conscience = Conscience(rules, stop_file=home / "STOP")
    return Being(reg, router, conscience, Memory(home / "memory.sqlite3"), max_steps=max_steps)
