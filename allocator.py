"""Responsibility: pick a table (R4-R6), or combined tables (R11), or find other
times (R7). Records why. Read-only: never changes booking state."""
from itertools import combinations

from availability import Availability
from models import Table
from rules import (ALT_WINDOW, MAX_ALTERNATIVES, MAX_COMBINED_TABLES,
                   MAX_SPARE_SEATS_COMBINED, hhmm, seating_slots, spare_seats_ok,
                   combined_spare_ok)


def _connected(avail: Availability, ids: tuple[str, ...]) -> bool:
    """R11: every table in the combination must touch the group (adjacency graph)."""
    seen, stack = {ids[0]}, [ids[0]]
    while stack:
        cur = stack.pop()
        for other in ids:
            if other not in seen and avail.are_adjacent(cur, other):
                seen.add(other)
                stack.append(other)
    return len(seen) == len(ids)


def choose_single(avail: Availability, party: int, start: int,
                  relaxed: bool = False) -> tuple[Table | None, list[str]]:
    trace = []
    largest = max((t.seats for t in avail.tables.values()), default=0)
    if party > largest:
        trace.append(f"R4: party of {party} is larger than any single table (max {largest} seats)")
        return None, trace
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
    trace.append(f"R4-R6: no single table fits a party of {party} at {hhmm(start)}")
    return None, trace


def choose_combination(avail: Availability, party: int, start: int,
                       relaxed: bool = False) -> tuple[list[Table] | None, list[str]]:
    """R11: fewest adjacent free tables, then fewest empty seats, then lowest ids."""
    if not avail.adjacent:
        return None, []
    free_ids = sorted(tid for tid in avail.tables if avail.is_free(tid, start)[0])
    best = None
    for size in range(2, min(MAX_COMBINED_TABLES, len(free_ids)) + 1):
        for ids in combinations(free_ids, size):
            seats = sum(avail.tables[i].seats for i in ids)
            if seats < party or not combined_spare_ok(seats, party, relaxed):
                continue
            if not _connected(avail, ids):
                continue
            key = (seats - party, ids)
            if best is None or key < best:
                best = key
        if best:
            break   # fewest tables wins before fewer empty seats
    if best is None:
        limit = "" if relaxed else f" with at most {MAX_SPARE_SEATS_COMBINED} empty seats"
        return None, [f"R11: no combination of free adjacent tables seats {party}{limit} at {hhmm(start)}"]
    spare, ids = best
    tables = [avail.tables[i] for i in ids]
    seats = sum(t.seats for t in tables)
    note = "R5-relaxed: existing booking" if relaxed else f"{spare} empty seats (max {MAX_SPARE_SEATS_COMBINED})"
    return tables, [f"R11: combined {'+'.join(ids)} ({seats} seats) chosen, fewest adjacent free tables ({note})"]


def choose_seating(avail: Availability, party: int, start: int,
                   relaxed: bool = False) -> tuple[list[Table] | None, list[str]]:
    """R4-R6 for a single table, then R11 for combined tables."""
    table, trace = choose_single(avail, party, start, relaxed)
    if table:
        return [table], trace
    tables, steps = choose_combination(avail, party, start, relaxed)
    return tables, trace + steps


def find_alternatives(avail: Availability, party: int, start: int,
                      relaxed: bool = False) -> list[int]:
    """R7: nearest start times first; on a tie the earlier time wins."""
    times = [t for t in seating_slots() if t != start and abs(t - start) <= ALT_WINDOW]
    times.sort(key=lambda t: (abs(t - start), t))
    found = []
    for t in times:
        tables, _ = choose_seating(avail, party, t, relaxed)
        if tables:
            found.append(t)
            if len(found) == MAX_ALTERNATIVES:
                break
    return found


def available_times(avail: Availability, party: int) -> list[tuple[int, list[Table]]]:
    """Every start time tonight a new booking of this size could be seated, with the seating."""
    out = []
    for t in seating_slots():
        tables, _ = choose_seating(avail, party, t)
        if tables:
            out.append((t, tables))
    return out
