"""Responsibility: apply the rules in order and own all booking state changes."""
from allocator import choose_table, find_alternatives
from availability import Availability
from models import Block, Booking, Decision, Table
from rules import check_request, hhmm


class BookingService:
    def __init__(self, tables: list[Table]):
        self.avail = Availability(tables)
        self._seq = 0

    # ---- new request: R1-R7 ----
    def request(self, name: str, party: int, start: int) -> Decision:
        subject = f"{name}, party of {party} at {hhmm(start)}"
        trace = []
        for rule_id, ok, reason in check_request(party, start):
            trace.append(f"{rule_id}: {reason}")
            if not ok:
                return Decision("rejected", subject, trace)

        table, steps = choose_table(self.avail, party, start)
        trace += steps
        if table is None:
            alts = find_alternatives(self.avail, party, start)
            trace.append(f"R7: offered {', '.join(map(hhmm, alts))}" if alts
                         else "R7: no other time within the window has a table")
            return Decision("alternatives", subject, trace, alternatives=alts)

        self._seq += 1
        booking = Booking(f"B{self._seq}", self._seq, name, party, start, table.id)
        self.avail.bookings.append(booking)
        return Decision("confirmed", subject, trace, booking=booking)

    # ---- availability change: R8, R5-relaxed, R9 ----
    def block_table(self, table_id: str, start: int, end: int, reason: str) -> list[Decision]:
        block = Block(table_id, start, end, reason)
        hit = sorted(self.avail.bookings_hit_by(block), key=lambda b: b.seq)  # R8: oldest first
        self.avail.blocks.append(block)

        decisions = []
        for order, bk in enumerate(hit, 1):
            subject = f"{bk.id} {bk.name}, party of {bk.party} at {hhmm(bk.start)}"
            trace = [f"R8: lost {table_id} ({reason}); re-seated at the same time, "
                     f"#{order} of {len(hit)} in booking order"]
            table, steps = choose_table(self.avail, bk.party, bk.start, relaxed=True)
            trace += steps
            if table:
                bk.status, bk.table_id = "confirmed", table.id
                decisions.append(Decision("moved", subject, trace, booking=bk))
            else:
                bk.status, bk.table_id = "needs_rebooking", None
                alts = find_alternatives(self.avail, bk.party, bk.start, relaxed=True)
                trace.append("R9: kept as needs_rebooking, staff to call guest; "
                             + (f"can offer {', '.join(map(hhmm, alts))}" if alts
                                else "no other time within the window"))
                decisions.append(Decision("needs_rebooking", subject, trace,
                                          booking=bk, alternatives=alts))
        return decisions

    # ---- web app actions: rebook a flagged booking (R1-R4, R5-relaxed) or cancel ----
    def rebook_existing(self, booking_id: str, new_start: int) -> Decision:
        bk = next((b for b in self.avail.bookings if b.id.upper() == booking_id.upper()), None)
        if bk is None:
            return Decision("rejected", f"Booking {booking_id}", [f"Lookup: {booking_id} was not found"])
        subject = f"{bk.id} {bk.name}, party of {bk.party} at {hhmm(new_start)}"
        trace = []
        for rule_id, ok, reason in check_request(bk.party, new_start):
            trace.append(f"{rule_id}: {reason}")
            if not ok:
                return Decision("rejected", subject, trace, booking=bk)
        was_confirmed = bk.status == "confirmed"
        old_table, old_start = bk.table_id, bk.start
        bk.status, bk.table_id = "needs_rebooking", None
        table, steps = choose_table(self.avail, bk.party, new_start, relaxed=True)
        trace += steps
        if table is None:
            if was_confirmed:
                bk.status, bk.table_id = "confirmed", old_table
            alts = find_alternatives(self.avail, bk.party, new_start, relaxed=True)
            trace.append("R9: kept as needs_rebooking, staff to call guest; "
                         + (f"can offer {', '.join(map(hhmm, alts))}" if alts
                            else "no other time within the window"))
            return Decision("needs_rebooking", subject, trace, booking=bk, alternatives=alts)
        bk.start = new_start
        bk.status = "confirmed"
        bk.table_id = table.id
        trace.append(f"R9: rebooked from {hhmm(old_start)} to {hhmm(new_start)} at {table.id}")
        return Decision("moved", subject, trace, booking=bk)

    def cancel_booking(self, booking_id: str) -> Decision:
        bk = next((b for b in self.avail.bookings if b.id.upper() == booking_id.upper()), None)
        if bk is None:
            return Decision("rejected", f"Booking {booking_id}", [f"Lookup: {booking_id} was not found"])
        self.avail.bookings.remove(bk)
        subject = f"{bk.id} {bk.name}, party of {bk.party} at {hhmm(bk.start)}"
        return Decision("rejected", subject, [f"Cancelled {bk.id} ({bk.name}); table {bk.table_id or '-'} released"])

