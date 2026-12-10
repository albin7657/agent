"""Responsibility: plain data shapes shared by every component. No logic."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Table:
    id: str
    seats: int


@dataclass(frozen=True)
class Block:
    id: str
    table_id: str
    start: int
    end: int
    reason: str


@dataclass
class Booking:
    id: str
    seq: int            # order the booking was made; used by R8 (oldest first)
    name: str
    party: int
    start: int
    table_ids: list[str] = field(default_factory=list)   # several ids = combined tables (R11)
    status: str = "confirmed"   # confirmed | needs_rebooking

    @property
    def table_id(self) -> str | None:
        """Display form: 'T3', or 'T3+T5' for combined tables, or None if unseated."""
        return "+".join(self.table_ids) if self.table_ids else None


@dataclass
class Decision:
    # confirmed | rejected | alternatives | moved | needs_rebooking | cancelled | updated | unblocked
    kind: str
    subject: str        # who the decision is about
    trace: list[str]    # R10: every rule checked, in order
    booking: Booking | None = None
    alternatives: list[int] = field(default_factory=list)
