"""Responsibility: run the normal evening, then the changed scenario, in one program."""
from explainer import explain
from models import Table
from rules import hhmm, to_min
from service import BookingService

TABLES = [Table("T1", 2), Table("T2", 2), Table("T3", 4),
          Table("T4", 4), Table("T5", 6), Table("T6", 8)]

# R11: tables that sit next to each other and can be pushed together.
#   back:  T1 - T3 - T5
#           |    |    |
#   front: T2 - T4 - T6
ADJACENT = [("T1", "T2"), ("T1", "T3"), ("T2", "T4"), ("T3", "T4"),
            ("T3", "T5"), ("T4", "T6"), ("T5", "T6")]


def floor_plan(svc: BookingService) -> str:
    rows = [f"  {b.id:<3} {b.name:<5} {b.party} at {hhmm(b.start)} -> "
            f"{b.table_id or '-':<3} [{b.status}]" for b in svc.avail.bookings]
    return "\n".join(rows)


def main():
    svc = BookingService(TABLES, ADJACENT)

    print("=== Scenario 1: normal evening ===\n")
    for name, party, time in [
        ("Ana", 2, "19:00"), ("Ben", 4, "19:00"), ("Cho", 4, "19:00"),
        ("Dev", 6, "19:00"), ("Eve", 2, "19:30"),
        ("Fay", 21, "19:00"),  # too large even for combined tables
        ("Gus", 2, "21:00"),   # after last seating
        ("Hal", 4, "19:15"),   # no 4-top free, 8-top breaks R5
        ("Ivo", 12, "17:00"),  # over 8: combined tables (R11)
    ]:
        print(explain(svc.request(name, party, to_min(time))), "\n")
    print("Floor plan:\n" + floor_plan(svc))

    print("\n=== Scenario 2: availability changes (same program, same bookings) ===\n")
    print(">> 18:00 - T3 has a broken leg, out for the night\n")
    for d in svc.block_table("T3", to_min("17:00"), to_min("22:00"), "broken leg"):
        print(explain(d), "\n")

    print(">> 18:10 - T6 taken for a private party from 18:30\n")
    for d in svc.block_table("T6", to_min("18:30"), to_min("22:00"), "private party"):
        print(explain(d), "\n")

    print("Floor plan:\n" + floor_plan(svc))

    print("\n>> 19:45 - T6's private party cancelled, block removed (R12)\n")
    _, decisions = svc.unblock_table("T6")
    for d in decisions:
        print(explain(d), "\n")
    print("Floor plan:\n" + floor_plan(svc))


if __name__ == "__main__":
    main()
