"""Responsibility: plain data shapes shared by every component. No logic."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Table:
    id: str
    seats: int


@dataclass(frozen=True)
class Block:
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
    table_id: str | None
    status: str = "confirmed"   # confirmed | needs_rebooking


@dataclass
class Decision:
    kind: str           # confirmed | rejected | alternatives | moved | needs_rebooking
    subject: str        # who the decision is about
    trace: list[str]    # R10: every rule checked, in order
    booking: Booking | None = None
    alternatives: list[int] = field(default_factory=list)
