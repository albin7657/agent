"""Responsibility: know which table is busy when, and why. Makes no choices."""
from models import Block, Booking, Table
from rules import DURATION, hhmm, seating_slots


def _overlaps(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and b_start < a_end


class Availability:
    def __init__(self, tables: list[Table], adjacent: list[tuple[str, str]] | None = None):
        self.tables = {t.id: t for t in tables}
        # R11: which tables can be pushed together. Unknown ids are ignored.
        self.adjacent: set[frozenset[str]] = {
            frozenset(pair) for pair in (adjacent or [])
            if all(tid in self.tables for tid in pair)
        }
        self.bookings: list[Booking] = []
        self.blocks: list[Block] = []

    def is_free(self, table_id: str, start: int) -> tuple[bool, str]:
        """R4 (time part): is the table free for the whole booking, and if not, why?"""
        end = start + DURATION
        for b in self.blocks:
            if b.table_id == table_id and _overlaps(start, end, b.start, b.end):
                return False, f"blocked {hhmm(b.start)}-{hhmm(b.end)} ({b.reason})"
        holder = self.holder(table_id, start)
        if holder:
            return False, f"held by {holder.id} ({holder.name}) at {hhmm(holder.start)}"
        return True, "free"

    def holder(self, table_id: str, start: int) -> Booking | None:
        """The confirmed booking using this table during [start, start + DURATION), if any."""
        end = start + DURATION
        for bk in self.bookings:
            if (bk.status == "confirmed" and table_id in bk.table_ids
                    and _overlaps(start, end, bk.start, bk.start + DURATION)):
                return bk
        return None

    def are_adjacent(self, a: str, b: str) -> bool:
        return frozenset((a, b)) in self.adjacent

    def bookings_hit_by(self, block: Block) -> list[Booking]:
        return [bk for bk in self.bookings
                if bk.status == "confirmed" and block.table_id in bk.table_ids
                and _overlaps(bk.start, bk.start + DURATION, block.start, block.end)]

    def blocks_for(self, table_id: str) -> list[Block]:
        return sorted((b for b in self.blocks if b.table_id == table_id), key=lambda b: b.start)

    def free_starts(self, table_id: str) -> list[int]:
        """Every start time tonight at which this table is free for a full seating."""
        return [t for t in seating_slots() if self.is_free(table_id, t)[0]]
