"""Responsibility: check each rule, especially bookings that do not go as expected."""
import unittest

from explainer import explain
from main import TABLES
from models import Table
from rules import to_min
from service import BookingService


def t(s):
    return to_min(s)


class NewRequests(unittest.TestCase):
    def setUp(self):
        self.svc = BookingService(TABLES)

    def test_smallest_fitting_table_is_chosen(self):            # R6
        d = self.svc.request("Ana", 3, t("19:00"))
        self.assertEqual((d.kind, d.booking.table_id), ("confirmed", "T3"))

    def test_party_too_large_is_rejected(self):                 # R1
        d = self.svc.request("Fay", 9, t("19:00"))
        self.assertEqual(d.kind, "rejected")
        self.assertIn("R1", d.trace[-1])

    def test_booking_that_would_run_past_closing_is_rejected(self):  # R2
        self.assertEqual(self.svc.request("Gus", 2, t("20:30")).kind, "confirmed")
        self.assertEqual(self.svc.request("Gus", 2, t("20:45")).kind, "rejected")

    def test_off_grid_time_is_rejected(self):                   # R3
        self.assertEqual(self.svc.request("Ivy", 2, t("19:10")).kind, "rejected")

    def test_couple_does_not_get_the_big_table(self):           # R5 -> R7
        svc = BookingService([Table("T1", 2), Table("T6", 8)])
        svc.request("Ana", 2, t("19:00"))
        d = svc.request("Bo", 2, t("19:00"))
        self.assertEqual(d.kind, "alternatives")   # T6 is free but would waste 6 seats
        self.assertEqual(d.alternatives, [t("17:30"), t("20:30")])

    def test_alternatives_nearest_first_earlier_wins_tie(self):  # R7
        svc = BookingService([Table("T1", 2)])
        svc.request("Ana", 2, t("19:00"))
        d = svc.request("Bo", 2, t("19:00"))
        self.assertEqual(d.alternatives, [t("17:30"), t("20:30")])


class AvailabilityChanges(unittest.TestCase):
    def setUp(self):
        self.svc = BookingService(TABLES)
        for name, party in [("Ana", 2), ("Ben", 4), ("Cho", 4), ("Dev", 6)]:
            self.svc.request(name, party, t("19:00"))

    def test_unaffected_booking_is_left_alone(self):            # R8
        decisions = self.svc.block_table("T3", t("21:00"), t("22:00"), "deep clean")
        self.assertEqual(decisions, [])   # Ben's 19:00-20:30 does not overlap

    def test_moved_booking_may_take_bigger_table(self):         # R5-relaxed
        [d] = self.svc.block_table("T3", t("17:00"), t("22:00"), "broken")
        self.assertEqual((d.kind, d.booking.table_id), ("moved", "T6"))
        self.assertTrue(any("R5-relaxed" in s for s in d.trace))

    def test_booking_that_cannot_be_reseated_is_kept_and_flagged(self):  # R9
        self.svc.block_table("T3", t("17:00"), t("22:00"), "broken")
        [d] = self.svc.block_table("T6", t("18:30"), t("22:00"), "private party")
        self.assertEqual(d.kind, "needs_rebooking")
        self.assertEqual(d.booking.status, "needs_rebooking")
        self.assertIn(d.booking, self.svc.avail.bookings)        # never silently dropped
        self.assertEqual(d.alternatives, [t("17:30"), t("20:30")])
        self.assertIn("NEEDS REBOOKING", explain(d))

    def test_one_block_hits_several_bookings_with_mixed_outcomes(self):  # R8 + R9
        svc = BookingService([Table("A", 4), Table("B", 4)])
        late = svc.request("Late", 4, t("20:30")).booking      # A (tie -> lowest id)
        early = svc.request("Early", 4, t("17:00")).booking    # A
        svc.request("Busy", 4, t("17:30"))                     # B 17:30-19:00
        decisions = svc.block_table("A", t("17:00"), t("22:00"), "flood")
        # Handled oldest booking first, even though Late is later in the evening.
        self.assertEqual([d.booking for d in decisions], [late, early])
        self.assertEqual(late.table_id, "B")                   # B is free at 20:30
        self.assertEqual(early.status, "needs_rebooking")      # B busy from 17:30
        self.assertIsNone(early.table_id)
        self.assertIn("held by B3 (Busy)", "\n".join(decisions[1].trace))


if __name__ == "__main__":
    unittest.main(verbosity=2)
