# Booking rules (written before any prompt or code)

Every rule has an id. The code cites these ids in its explanations, so a guest or
a member of staff can trace any decision back to a line in this file.

## The restaurant
- Tables: T1 (2 seats), T2 (2), T3 (4), T4 (4), T5 (6), T6 (8). The largest single table seats 8.
- Floor layout (two rows): T1, T3, T5 along the back wall; T2, T4, T6 along the front.
- Adjacent tables that can be pushed together: T1-T2, T1-T3, T2-T4, T3-T4, T3-T5, T4-T6, T5-T6.
- A booking holds its table (or combined tables) for 90 minutes.

## Rules for a new request
| Id | Rule |
|----|------|
| R1 | Party size must be 1-20. Larger groups are rejected and told to call the restaurant. Parties over 8 need combined tables (R11). |
| R2 | Opening 17:00-22:00. A booking must finish by closing, so the last seating is 20:30. |
| R3 | Start times are on a 15-minute grid (:00, :15, :30, :45). |
| R4 | A table can be used only if it has enough seats and is free (no booking, no block) for the whole 90 minutes. |
| R5 | For a **new** booking, a table may have at most 2 empty seats (stops a couple taking the 8-top). |
| R6 | Of the tables that pass R4 and R5, choose the smallest; on a tie, the lowest table id. |
| R11 | Combining tables: if no single table passes R4 and R5 (always the case for parties over 8), adjacent tables may be pushed together, up to 4 tables. Every table in the combination must be free for the whole 90 minutes (R4) and a new booking may leave at most 4 empty seats across the combination. Choose the fewest tables, then the fewest empty seats, then the lowest table ids. |
| R7 | If no table or combination fits, book nothing and offer up to 3 other start times within 90 minutes, nearest first (earlier wins a tie). |

## Rules for when availability changes
| Id | Rule |
|----|------|
| R8 | When a table is blocked (broken, private event...), every confirmed booking that overlaps the block loses that table (a combined booking loses its whole combination). Those bookings are re-seated **at the same time**, oldest booking first. |
| R5-relaxed | When re-seating an existing booking, R5 and the R11 empty-seat limit are ignored: keeping a promise to a guest matters more than seat efficiency. R4 still applies. |
| R9 | If an existing booking cannot be re-seated, it is never silently dropped: it becomes `needs_rebooking` and gets alternatives (R7, with R5 relaxed) so staff can call the guest. |
| R12 | When a block is removed (table unblocked), every `needs_rebooking` booking is retried at its original time, oldest first (R5-relaxed). Changing an existing booking (new time or party size) keeps the original booking untouched if the change cannot be seated. |

## Rule for every decision
| Id | Rule |
|----|------|
| R10 | Every decision carries a trace: each rule checked, in order, and why it passed or failed. The explanation is built only from that trace. |
