"""Responsibility: know which table is busy when, and why. Makes no choices."""
from models import Block, Booking, Table
from rules import DURATION, hhmm


def _overlaps(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and b_start < a_end


class Availability:
    def __init__(self, tables: list[Table]):
        self.tables = {t.id: t for t in tables}
        self.bookings: list[Booking] = []
        self.blocks: list[Block] = []

    def is_free(self, table_id: str, start: int) -> tuple[bool, str]:
        """R4 (time part): is the table free for the whole booking, and if not, why?"""
        end = start + DURATION
        for b in self.blocks:
            if b.table_id == table_id and _overlaps(start, end, b.start, b.end):
                return False, f"blocked {hhmm(b.start)}-{hhmm(b.end)} ({b.reason})"
        for bk in self.bookings:
            if (bk.status == "confirmed" and bk.table_id == table_id
                    and _overlaps(start, end, bk.start, bk.start + DURATION)):
                return False, f"held by {bk.id} ({bk.name}) at {hhmm(bk.start)}"
        return True, "free"

    def bookings_hit_by(self, block: Block) -> list[Booking]:
        return [bk for bk in self.bookings
                if bk.status == "confirmed" and bk.table_id == block.table_id
                and _overlaps(bk.start, bk.start + DURATION, block.start, block.end)]
