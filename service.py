"""Responsibility: apply the rules in order and own all booking state changes."""
from allocator import choose_seating, find_alternatives
from availability import Availability
from models import Block, Booking, Decision, Table
from rules import check_request, hhmm


def _seat_desc(tables: list[Table]) -> str:
    return "+".join(t.id for t in tables)


class BookingService:
    def __init__(self, tables: list[Table], adjacent: list[tuple[str, str]] | None = None):
        self.avail = Availability(tables, adjacent)
        self._seq = 0
        self._block_seq = 0

    # ---- lookups ----
    def get_booking(self, booking_id: str) -> Booking | None:
        return next((b for b in self.avail.bookings if b.id.upper() == booking_id.upper()), None)

    def find_bookings(self, name: str) -> list[Booking]:
        return [b for b in self.avail.bookings if b.name.lower() == name.lower()]

    @staticmethod
    def _subject(bk: Booking, start: int | None = None) -> str:
        return f"{bk.id} {bk.name}, party of {bk.party} at {hhmm(bk.start if start is None else start)}"

    # ---- new request: R1-R7, R11 ----
    def request(self, name: str, party: int, start: int) -> Decision:
        subject = f"{name}, party of {party} at {hhmm(start)}"
        trace = []
        for rule_id, ok, reason in check_request(party, start):
            trace.append(f"{rule_id}: {reason}")
            if not ok:
                return Decision("rejected", subject, trace)

        tables, steps = choose_seating(self.avail, party, start)
        trace += steps
        if tables is None:
            alts = find_alternatives(self.avail, party, start)
            trace.append(f"R7: offered {', '.join(map(hhmm, alts))}" if alts
                         else "R7: no other time within the window has a table")
            return Decision("alternatives", subject, trace, alternatives=alts)

        self._seq += 1
        booking = Booking(f"B{self._seq}", self._seq, name, party, start, [t.id for t in tables])
        self.avail.bookings.append(booking)
        return Decision("confirmed", subject, trace, booking=booking)

    # ---- availability change: R8, R5-relaxed, R9 ----
    def block_table(self, table_id: str, start: int, end: int, reason: str) -> list[Decision]:
        if table_id not in self.avail.tables:
            raise ValueError(f"Unknown table '{table_id}'")
        if end <= start:
            raise ValueError("Block end time must be after its start time")
        self._block_seq += 1
        block = Block(f"K{self._block_seq}", table_id, start, end, reason)
        hit = sorted(self.avail.bookings_hit_by(block), key=lambda b: b.seq)  # R8: oldest first
        self.avail.blocks.append(block)

        decisions = []
        for order, bk in enumerate(hit, 1):
            lost = bk.table_id
            trace = [f"R8: lost {lost} ({table_id} blocked: {reason}); re-seated at the same time, "
                     f"#{order} of {len(hit)} in booking order"]
            # Release its own tables first, so the rest of a combination can be reused.
            bk.status, bk.table_ids = "needs_rebooking", []
            tables, steps = choose_seating(self.avail, bk.party, bk.start, relaxed=True)
            trace += steps
            if tables:
                bk.status, bk.table_ids = "confirmed", [t.id for t in tables]
                decisions.append(Decision("moved", self._subject(bk), trace, booking=bk))
            else:
                alts = find_alternatives(self.avail, bk.party, bk.start, relaxed=True)
                trace.append("R9: kept as needs_rebooking, staff to call guest; "
                             + (f"can offer {', '.join(map(hhmm, alts))}" if alts
                                else "no other time within the window"))
                decisions.append(Decision("needs_rebooking", self._subject(bk), trace,
                                          booking=bk, alternatives=alts))
        return decisions

    # ---- availability change: R12 ----
    def unblock_table(self, table_id: str, block_id: str | None = None) -> tuple[list[Block], list[Decision]]:
        """Remove one block (by id) or every block on the table, then retry flagged bookings."""
        removed = [b for b in self.avail.blocks
                   if b.table_id == table_id and (block_id is None or b.id.upper() == block_id.upper())]
        if not removed:
            return [], []
        self.avail.blocks = [b for b in self.avail.blocks if b not in removed]

        decisions = []
        flagged = sorted((b for b in self.avail.bookings if b.status == "needs_rebooking"),
                         key=lambda b: b.seq)
        for bk in flagged:
            tables, steps = choose_seating(self.avail, bk.party, bk.start, relaxed=True)
            if tables:
                bk.status, bk.table_ids = "confirmed", [t.id for t in tables]
                trace = [f"R12: {table_id} unblocked; retried needs_rebooking booking at its original time"]
                decisions.append(Decision("moved", self._subject(bk), trace + steps, booking=bk))
        return removed, decisions

    # ---- changes to an existing booking: R1-R4, R11, R5-relaxed, R12 ----
    def rebook_existing(self, booking_id: str, new_start: int) -> Decision:
        bk = self.get_booking(booking_id)
        if bk is None:
            return Decision("rejected", f"Booking {booking_id}", [f"Lookup: {booking_id} was not found"])
        subject = self._subject(bk, new_start)
        trace = []
        for rule_id, ok, reason in check_request(bk.party, new_start):
            trace.append(f"{rule_id}: {reason}")
            if not ok:
                return Decision("rejected", subject, trace, booking=bk)
        was_confirmed = bk.status == "confirmed"
        old_tables, old_start = list(bk.table_ids), bk.start
        bk.status, bk.table_ids = "needs_rebooking", []          # release own tables while searching
        tables, steps = choose_seating(self.avail, bk.party, new_start, relaxed=True)
        trace += steps
        if tables is None:
            alts = find_alternatives(self.avail, bk.party, new_start, relaxed=True)
            opts = f"can offer {', '.join(map(hhmm, alts))}" if alts else "no other time within the window"
            if was_confirmed:
                # R12: a failed change never loses the guest's original booking.
                bk.status, bk.table_ids = "confirmed", old_tables
                trace.append(f"R12: change not possible, original booking kept at "
                             f"{hhmm(old_start)} on {bk.table_id}; {opts}")
                return Decision("alternatives", subject, trace, booking=bk, alternatives=alts)
            trace.append(f"R9: kept as needs_rebooking, staff to call guest; {opts}")
            return Decision("needs_rebooking", subject, trace, booking=bk, alternatives=alts)
        bk.start = new_start
        bk.status = "confirmed"
        bk.table_ids = [t.id for t in tables]
        trace.append(f"R9: rebooked from {hhmm(old_start)} to {hhmm(new_start)} at {bk.table_id}")
        return Decision("moved", subject, trace, booking=bk)

    def change_party(self, booking_id: str, new_party: int) -> Decision:
        bk = self.get_booking(booking_id)
        if bk is None:
            return Decision("rejected", f"Booking {booking_id}", [f"Lookup: {booking_id} was not found"])
        subject = f"{bk.id} {bk.name}, party of {bk.party} -> {new_party} at {hhmm(bk.start)}"
        trace = []
        for rule_id, ok, reason in check_request(new_party, bk.start):
            if rule_id == "R1":
                trace.append(f"{rule_id}: {reason}")
                if not ok:
                    return Decision("rejected", subject, trace, booking=bk)

        current_seats = sum(self.avail.tables[t].seats for t in bk.table_ids)
        if bk.status == "confirmed" and new_party <= current_seats:
            bk.party = new_party
            trace.append(f"R4: current {bk.table_id} ({current_seats} seats) still fits {new_party}; table kept")
            return Decision("updated", subject, trace, booking=bk)

        old_tables, old_status = list(bk.table_ids), bk.status
        bk.status, bk.table_ids = "needs_rebooking", []
        tables, steps = choose_seating(self.avail, new_party, bk.start)   # bigger party = new seats, R5 applies
        trace += steps
        if tables is None:
            bk.status, bk.table_ids = old_status, old_tables
            alts = find_alternatives(self.avail, new_party, bk.start)
            trace.append(f"R12: no seating for {new_party} at {hhmm(bk.start)}; original booking kept"
                         + (f"; a party of {new_party} could come at {', '.join(map(hhmm, alts))}" if alts else ""))
            return Decision("alternatives", subject, trace, booking=bk, alternatives=alts)
        bk.party, bk.status, bk.table_ids = new_party, "confirmed", [t.id for t in tables]
        trace.append(f"R12: party size changed to {new_party}, now at {bk.table_id}")
        return Decision("updated", subject, trace, booking=bk)

    def cancel_booking(self, booking_id: str) -> Decision:
        bk = self.get_booking(booking_id)
        if bk is None:
            return Decision("rejected", f"Booking {booking_id}", [f"Lookup: {booking_id} was not found"])
        self.avail.bookings.remove(bk)
        return Decision("cancelled", self._subject(bk),
                        [f"Cancelled {bk.id} ({bk.name}); table {bk.table_id or '-'} released"], booking=bk)
