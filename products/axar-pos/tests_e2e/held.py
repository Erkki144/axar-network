"""Waiting for an answer that a test holds back."""
import time


def has_come(page, held, count=1, seconds=15):
    """A held answer is there only when the server has answered; what the page says ("Laadin…") comes before that."""
    end = time.monotonic() + seconds
    while len(held) < count and time.monotonic() < end:
        page.wait_for_timeout(20)
    assert len(held) == count, f"{len(held)} answers held, {count} expected"
