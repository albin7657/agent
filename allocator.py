"""Responsibility: pick a table (R4-R6) or find other times (R7). Records why."""
from availability import Availability
from models import Table
from rules import (ALT_WINDOW, LAST_SEATING, MAX_ALTERNATIVES, OPEN, SLOT,
                   hhmm, spare_seats_ok)


def choose_table(avail: Availability, party: int, start: int,
                 relaxed: bool = False) -> tuple[Table | None, list[str]]:
    trace = []
    # R6: look at tables smallest first, then by id, so the first one that passes wins.
    for t in sorted(avail.tables.values(), key=lambda t: (t.seats, t.id)):
        if t.seats < party:
            trace.append(f"R4: {t.id} ({t.seats} seats) too small")
            continue
        free, why = avail.is_free(t.id, start)
        if not free:
            trace.append(f"R4: {t.id} ({t.seats} seats) not free: {why}")
            continue
        ok, why = spare_seats_ok(t.seats, party, relaxed)
        if not ok:
            trace.append(f"{t.id} ({t.seats} seats) skipped, {why}")
            continue
        trace.append(f"R6: {t.id} ({t.seats} seats) chosen, smallest free table that fits ({why})")
        return t, trace
    trace.append(f"R4-R6: no table fits a party of {party} at {hhmm(start)}")
    return None, trace


def find_alternatives(avail: Availability, party: int, start: int,
                      relaxed: bool = False) -> list[int]:
    """R7: nearest start times first; on a tie the earlier time wins."""
    times = [t for t in range(OPEN, LAST_SEATING + 1, SLOT)
             if t != start and abs(t - start) <= ALT_WINDOW]
    times.sort(key=lambda t: (abs(t - start), t))
    found = []
    for t in times:
        table, _ = choose_table(avail, party, t, relaxed)
        if table:
            found.append(t)
            if len(found) == MAX_ALTERNATIVES:
                break
    return found
