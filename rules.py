"""Responsibility: the rules from RULES.md, and nothing else.

Every constant and check lives here so that changing a rule means changing one
file. Checks return (rule_id, passed, reason) so callers can build a trace (R10).
"""

OPEN = 17 * 60          # minutes after midnight
CLOSE = 22 * 60
DURATION = 90
LAST_SEATING = CLOSE - DURATION   # R2: 20:30
SLOT = 15                          # R3
MIN_PARTY, MAX_PARTY = 1, 20       # R1
MAX_SPARE_SEATS = 2                # R5
MAX_COMBINED_TABLES = 4            # R11
MAX_SPARE_SEATS_COMBINED = 4       # R11
ALT_WINDOW = 90                    # R7
MAX_ALTERNATIVES = 3               # R7


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def seating_slots() -> list[int]:
    """Every valid start time tonight (R2 + R3)."""
    return list(range(OPEN, LAST_SEATING + 1, SLOT))


def check_request(party: int, start: int) -> list[tuple[str, bool, str]]:
    """R1-R3: checks that need no knowledge of which tables are free."""
    checks = []

    ok = MIN_PARTY <= party <= MAX_PARTY
    checks.append(("R1", ok,
        f"party of {party} is within {MIN_PARTY}-{MAX_PARTY}" if ok else
        f"party of {party} is outside {MIN_PARTY}-{MAX_PARTY}; groups over {MAX_PARTY} must call the restaurant"))

    ok = OPEN <= start <= LAST_SEATING
    checks.append(("R2", ok,
        f"{hhmm(start)} is within seating hours {hhmm(OPEN)}-{hhmm(LAST_SEATING)}" if ok else
        f"{hhmm(start)} is outside seating hours {hhmm(OPEN)}-{hhmm(LAST_SEATING)} "
        f"(a {DURATION}-minute booking must end by {hhmm(CLOSE)})"))

    ok = start % SLOT == 0
    checks.append(("R3", ok,
        f"{hhmm(start)} is on the {SLOT}-minute grid" if ok else
        f"{hhmm(start)} is not on the {SLOT}-minute grid"))

    return checks


def spare_seats_ok(seats: int, party: int, relaxed: bool) -> tuple[bool, str]:
    """R5, or R5-relaxed when re-seating an existing booking."""
    spare = seats - party
    if relaxed:
        return True, f"R5-relaxed: {spare} empty seats allowed because this is an existing booking"
    if spare <= MAX_SPARE_SEATS:
        return True, f"R5: {spare} empty seats (max {MAX_SPARE_SEATS})"
    return False, f"R5: would leave {spare} empty seats (max {MAX_SPARE_SEATS} for a new booking)"


def combined_spare_ok(seats: int, party: int, relaxed: bool) -> bool:
    """R11 empty-seat limit for combined tables (ignored when re-seating, R5-relaxed)."""
    return relaxed or seats - party <= MAX_SPARE_SEATS_COMBINED
