"""Budget: what thinking costs. The default limit is 0 cents: only free models (local, mock) may think."""
from __future__ import annotations

from dataclasses import dataclass


class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    limit_cents: int = 0
    spent_cents: int = 0

    def can_spend(self, cents: int) -> bool:
        return cents <= 0 or self.spent_cents + cents <= self.limit_cents

    def spend(self, cents: int) -> None:
        if not self.can_spend(cents):
            raise BudgetExceeded(f"eelarve {self.limit_cents} senti, kulutatud {self.spent_cents}, vaja {cents}")
        self.spent_cents += max(cents, 0)
