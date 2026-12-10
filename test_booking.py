"""Responsibility: check each rule, especially bookings that do not go as expected."""
import unittest

from explainer import explain
from main import ADJACENT, TABLES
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
        d = self.svc.request("Fay", 21, t("19:00"))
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


class CombinedTables(unittest.TestCase):                        # R11
    def setUp(self):
        self.svc = BookingService(TABLES, ADJACENT)

    def test_party_over_8_gets_adjacent_tables(self):
        d = self.svc.request("Big", 12, t("19:00"))
        self.assertEqual(d.kind, "confirmed")
        self.assertEqual(d.booking.table_ids, ["T4", "T6"])    # 12 seats, 0 empty
        self.assertTrue(any("R11" in s for s in d.trace))

    def test_fewest_tables_then_fewest_empty_seats(self):
        self.assertEqual(self.svc.request("A", 9, t("19:00")).booking.table_ids, ["T3", "T5"])
        self.assertEqual(self.svc.request("B", 16, t("17:00")).booking.table_ids, ["T3", "T4", "T6"])

    def test_combined_tables_are_all_held(self):
        self.svc.request("Big", 12, t("19:00"))
        self.assertFalse(self.svc.avail.is_free("T4", t("19:30"))[0])
        self.assertFalse(self.svc.avail.is_free("T6", t("19:30"))[0])

    def test_small_party_combines_only_when_no_single_table(self):
        for name in ("A", "B"):
            self.svc.request(name, 4, t("19:00"))              # T3, T4
        self.svc.request("C", 6, t("19:00"))                   # T5
        self.svc.request("D", 8, t("19:00"))                   # T6
        d = self.svc.request("E", 3, t("19:00"))               # only T1+T2 left
        self.assertEqual(d.booking.table_ids, ["T1", "T2"])

    def test_non_adjacent_tables_are_never_combined(self):
        svc = BookingService(TABLES, [("T1", "T2")])
        self.assertEqual(svc.request("Big", 10, t("19:00")).kind, "alternatives")

    def test_largest_possible_party(self):
        d = self.svc.request("Max", 20, t("19:00"))
        self.assertEqual(d.booking.table_ids, ["T1", "T3", "T5", "T6"])   # 20 seats, 0 empty

    def test_block_on_one_table_reseats_whole_combination(self):  # R8
        self.svc.request("Big", 12, t("19:00"))                    # T4+T6
        [d] = self.svc.block_table("T6", t("19:00"), t("22:00"), "spill")
        self.assertEqual(d.kind, "moved")
        self.assertNotIn("T6", d.booking.table_ids)
        self.assertGreaterEqual(sum(self.svc.avail.tables[x].seats for x in d.booking.table_ids), 12)


class UnblockAndChanges(unittest.TestCase):                    # R12
    def setUp(self):
        self.svc = BookingService(TABLES, ADJACENT)
        for name, party in [("Ana", 2), ("Ben", 4), ("Cho", 4), ("Dev", 6), ("Eve", 2)]:
            self.svc.request(name, party, t("19:00"))

    def test_block_persists_until_unblocked(self):
        self.svc.block_table("T1", t("21:00"), t("22:00"), "x")
        self.assertEqual(len(self.svc.avail.blocks), 1)
        removed, _ = self.svc.unblock_table("T1")
        self.assertEqual(len(removed), 1)
        self.assertEqual(self.svc.avail.blocks, [])

    def test_unblock_reseats_flagged_bookings(self):
        self.svc.block_table("T3", t("17:00"), t("22:00"), "broken")   # Ben -> T6
        [d] = self.svc.block_table("T6", t("18:30"), t("22:00"), "private")
        self.assertEqual(d.booking.status, "needs_rebooking")
        _, decisions = self.svc.unblock_table("T3")
        self.assertEqual([x.booking.name for x in decisions], ["Ben"])
        self.assertEqual(decisions[0].booking.table_ids, ["T3"])
        self.assertEqual(decisions[0].booking.status, "confirmed")

    def test_unblock_unknown_does_nothing(self):
        self.assertEqual(self.svc.unblock_table("T2"), ([], []))

    def test_invalid_block_is_refused(self):
        with self.assertRaises(ValueError):
            self.svc.block_table("T1", t("20:00"), t("19:00"), "x")

    def test_failed_rebook_keeps_confirmed_booking(self):
        ben = self.svc.avail.bookings[1]
        self.svc.request("Big", 8, t("19:00"))                     # T6 taken
        self.assertEqual(self.svc.request("Late", 4, t("20:30")).booking.table_ids, ["T3"])
        d = self.svc.rebook_existing(ben.id, t("19:15"))
        self.assertEqual(d.kind, "alternatives")
        self.assertEqual((ben.status, ben.table_ids, ben.start), ("confirmed", ["T3"], t("19:00")))

    def test_change_party_keeps_table_when_it_fits(self):
        ben = self.svc.avail.bookings[1]
        d = self.svc.change_party(ben.id, 3)
        self.assertEqual((d.kind, ben.party, ben.table_ids), ("updated", 3, ["T3"]))

    def test_change_party_moves_to_bigger_seating(self):
        ana = self.svc.avail.bookings[0]
        d = self.svc.change_party(ana.id, 8)
        self.assertEqual((d.kind, ana.party, ana.table_ids), ("updated", 8, ["T6"]))

    def test_change_party_that_cannot_fit_keeps_original(self):
        ana = self.svc.avail.bookings[0]
        self.svc.request("Big", 8, t("19:00"))                     # T6 gone too
        d = self.svc.change_party(ana.id, 8)
        self.assertEqual(d.kind, "alternatives")
        self.assertEqual((ana.party, ana.table_ids), (2, ["T1"]))

    def test_cancel_is_reported_as_cancelled(self):
        d = self.svc.cancel_booking("B1")
        self.assertEqual(d.kind, "cancelled")
        self.assertIn("CANCELLED", explain(d))


if __name__ == "__main__":
    unittest.main(verbosity=2)
