"""Responsibility: turn a Decision into plain text. Uses only the trace (R10)."""
from models import Decision
from rules import hhmm

HEADLINES = {
    "confirmed": "CONFIRMED at table {table}",
    "moved": "MOVED to table {table}",
    "rejected": "REJECTED",
    "alternatives": "NOT BOOKED, other times offered",
    "needs_rebooking": "NEEDS REBOOKING, call the guest",
}


def explain(d: Decision) -> str:
    table = d.booking.table_id if d.booking else "-"
    lines = [f"{d.subject}: {HEADLINES[d.kind].format(table=table)}"]
    lines += [f"    because {step}" for step in d.trace]
    if d.alternatives:
        lines.append(f"    options: {', '.join(map(hhmm, d.alternatives))}")
    return "\n".join(lines)
