# Prompts, one per component (written after RULES.md)

Each prompt gives one component one job. Split them between the pair: one person
writes a component while the other checks it against RULES.md, then swap.

1. **rules.py**: "Hold every constant and check from RULES.md (R1-R5) in one place.
   Return each check as (rule id, passed, reason). Do not know about tables in use or bookings."
2. **availability.py**: "Know which table is busy when. Store tables, bookings and blocks;
   answer 'is table X free from time t for 90 minutes, and if not, why?'. Make no choices."
3. **allocator.py**: "Given what is free, pick a table by R4-R6, or adjacent combined tables by R11, or find other times by R7.
   Record every table you looked at and why it was used or skipped."
4. **service.py**: "Take requests and availability changes and apply R1-R12 in order using
   the other components. Change booking state only here. Return a Decision with its trace."
5. **explainer.py**: "Turn a Decision into plain sentences for staff. Use only the trace;
   never re-run any rule."
6. **main.py**: "Run a normal evening, then change availability in the same program
   and show every affected decision with its explanation."
7. **test_booking.py**: "Test the rules, including bookings that do not go as expected."
