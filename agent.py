"""Grounded Booking Agent combining SimpleRulesRAG + BookingService.

Design principle (anti-hallucination):
1. All policy questions are answered ONLY from retrieved RULES.md chunks.
   If no rule chunk matches, the agent refuses to guess.
2. All booking, blocking, rebooking, and availability decisions are executed
   deterministically by BookingService / the allocator (R1-R12). The agent never
   invents table assignments, capacities, or alternative times.
3. Optional Gemini phrasing (only if GEMINI_API_KEY/GOOGLE_API_KEY is set)
   is strictly fed the retrieved RAG chunks and Decision trace, never raw
   decision authority.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from allocator import available_times, choose_seating, find_alternatives
from explainer import explain
from models import Booking, Decision
from rag import RetrievedChunk, SimpleRulesRAG
from rules import (CLOSE, DURATION, LAST_SEATING, MAX_PARTY, OPEN, SLOT, check_request,
                   hhmm, seating_slots)
from service import BookingService

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "couple": 2, "solo": 1,
}

NON_NAME_WORDS = {
    "a", "an", "the", "table", "tables", "seat", "seats", "booking", "book", "bookings",
    "reserve", "reservation", "reservations", "party", "people", "person", "guests", "guest",
    "tonight", "today", "evening", "dinner", "lunch", "please", "thanks", "thank",
    "me", "us", "my", "our", "we", "for", "at", "from", "to", "until", "by", "on", "in", "under",
    "name", "available", "availability", "free", "check", "rebook", "move", "private",
    "group", "family", "friends", "birthday", "anniversary", "business", "date", "event",
    "now", "later", "next", "earliest", "latest", "soonest", "first", "last", "it", "its",
    "that", "this", "what", "whats", "let", "lets", "who", "there", "here", "any", "some",
    "all", "everyone", "pax", "ppl", "hours", "hour", "minutes", "block", "unblock",
    "cancel", "change", "my", "is", "was", "be", "how", "when", "where", "which", "why",
}

HELP_TEXT = (
    "Here's what I can do (every decision follows RULES.md R1–R12):\n"
    "• Book: \"Book a table for 4 for Maya at 7pm\" — parties of 9–20 get combined tables (R11).\n"
    "• Check availability: \"What times are free for 6?\", \"Is there a table for 2 at 19:30?\", "
    "\"Which tables are free at 8pm?\", \"When is T3 free?\", \"Earliest table for 10?\"\n"
    "• Find a booking: \"Find Maya's booking\" or \"Status of B3\".\n"
    "• Change a booking: \"Move B2 to 20:00\", \"Change B2 to 6 people\".\n"
    "• Cancel: \"Cancel B3\" or \"Cancel Maya's booking\".\n"
    "• Staff: \"Block T3 from 19:00 to 21:00 because broken leg\", \"Unblock T3\", "
    "\"Show bookings\", \"How busy are we at 19:00?\"\n"
    "• Policy: \"What's the last seating?\", \"Why can't a couple take the 8-top?\", "
    "\"Can you seat 12 people?\""
)

_PARTY_SUFFIX = r"(?:people|persons|guests|ppl|pax|diners|of\s+us|seats?)"


def serialize_decision(d: Decision) -> dict:
    return {
        "kind": d.kind,
        "subject": d.subject,
        "trace": list(d.trace),
        "explanation": explain(d),
        "alternatives": [hhmm(t) for t in d.alternatives],
        "booking": _serialize_booking(d.booking) if d.booking else None,
    }


def _serialize_booking(b: Booking) -> dict:
    return {
        "id": b.id,
        "seq": b.seq,
        "name": b.name,
        "party": b.party,
        "start": hhmm(b.start),
        "end": hhmm(b.start + DURATION),
        "table_id": b.table_id,
        "table_ids": list(b.table_ids),
        "status": b.status,
    }


def _extract_rule_ids_from_traces(decisions: list[Decision]) -> list[str]:
    found: list[str] = []
    for d in decisions:
        for step in d.trace:
            for match in re.findall(r"\bR\d+(?:-relaxed)?\b", step):
                if match not in found:
                    found.append(match)
    return found


def _ranges(times: list[int]) -> str:
    """[17:00, 17:15, 17:30, 20:00] -> '17:00–17:30, 20:00'."""
    if not times:
        return "none"
    out, run_start, prev = [], times[0], times[0]
    for t in times[1:] + [None]:
        if t is not None and t - prev == SLOT:
            prev = t
            continue
        out.append(hhmm(run_start) if run_start == prev else f"{hhmm(run_start)}–{hhmm(prev)}")
        if t is not None:
            run_start = prev = t
    return ", ".join(out)


def _to_24h(h: int, ampm: str) -> int | None:
    ampm = ampm.lower()
    if ampm:
        if not 1 <= h <= 12:
            return None
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
    return h if 0 <= h <= 23 else None


def parse_all_times(text: str) -> list[int]:
    """Extract clock times in order: '19:00', '7pm', '7:30 pm', '7.30pm', 'at 7', 'from 7 to 9'."""
    matches: list[tuple[int, int, int]] = []   # (start, end, minutes)

    def taken(s: int, e: int) -> bool:
        return any(s < me and ms < e for ms, me, _ in matches)

    for m in re.finditer(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?\b", text, re.IGNORECASE):
        h, minute = _to_24h(int(m.group(1)), m.group(3) or ""), int(m.group(2))
        if h is None or minute >= 60:
            continue
        matches.append((m.start(), m.end(), h * 60 + minute))

    for m in re.finditer(r"\b(\d{1,2})\s*(am|pm|o'?clock)\b", text, re.IGNORECASE):
        if taken(m.start(), m.end()):
            continue
        suffix = m.group(2).lower()
        h = int(m.group(1))
        if suffix.startswith("o"):
            h = h + 12 if 1 <= h <= 11 else h     # "7 o'clock" at a dinner restaurant
            h = h if 0 <= h <= 23 else None
        else:
            h = _to_24h(h, suffix)
        if h is not None:
            matches.append((m.start(), m.end(), h * 60))

    # Bare hours after a time word: "at 7", "from 7 to 9". Evening is assumed for 1-11.
    for m in re.finditer(
        rf"\b(at|from|around|until|till|to|-)\s*(\d{{1,2}})\b(?![:.]\d)(?!\s*(?:{_PARTY_SUFFIX}|am|pm))",
        text, re.IGNORECASE,
    ):
        if taken(m.start(2), m.end(2)):
            continue
        word = m.group(1).lower()
        if word in ("to", "until", "till", "-") and not any(ms < m.start() for ms, _, _ in matches):
            continue   # "change B2 to 6" is a party size, not a time
        h = int(m.group(2))
        if 1 <= h <= 11:
            h += 12
        if 12 <= h <= 23:
            matches.append((m.start(2), m.end(2), h * 60))

    matches.sort()
    return [val for _, _, val in matches]


def parse_party_size(text: str) -> int | None:
    not_time = r"(?![:.]\d)(?!\s*(?:am|pm|o'?clock))"
    patterns = [
        rf"\bparty\s+(?:size\s+)?(?:of\s+)?(\d+)\b{not_time}",
        rf"\bgroup\s+of\s+(\d+)\b{not_time}",
        rf"\btable\s+for\s+(\d+)\b{not_time}",
        rf"\b(?:we\s+are|we're|there\s+are|there'll\s+be)\s+(\d+)\b{not_time}",
        rf"\b(?:book|reserve|seat|fit|accommodate)\s+(\d+)\b{not_time}",
        rf"\b(\d+)\s*{_PARTY_SUFFIX}\b",
        rf"\bfor\s+(\d+)\b{not_time}",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return int(m.group(1))

    lower = text.lower()
    for word, num in WORD_NUMBERS.items():
        if re.search(
            rf"\b(?:party\s+of|group\s+of|table\s+for|for|we\s+are|we're|seat|fit)\s+{word}\b"
            rf"|\b{word}\s+{_PARTY_SUFFIX}\b",
            lower,
        ):
            return num
    if re.search(r"\b(?:a\s+)?couple\b", lower):
        return 2
    return None


def _ok_name(cand: str) -> bool:
    low = cand.lower()
    return low not in NON_NAME_WORDS and low not in WORD_NUMBERS and not re.fullmatch(r"[tbk]\d+", low)


def parse_guest_name(text: str) -> str | None:
    explicit = [
        r"\b(?:name\s+is|named|called|under(?:\s+(?:the\s+)?name)?|guest\s+is)\s+([A-Za-z][A-Za-z'-]{1,24})\b",
        r"\b([A-Za-z][A-Za-z-]{1,24})'s\s+(?:booking|reservation|table)\b",
        r"\b(?:booking|reservation)s?\s+(?:for|of)\s+([A-Za-z][A-Za-z'-]{1,24})\b",
        r"\bfor\s+([A-Za-z][A-Za-z'-]{1,24})\b",
        r"\bbook\s+([A-Za-z][A-Za-z'-]{1,24})\b",
    ]
    for pat in explicit:
        for m in re.finditer(pat, text, re.IGNORECASE):
            cand = m.group(1)
            if _ok_name(cand):
                return cand[0].upper() + cand[1:]
    return None


def parse_table_id(text: str, valid_ids: set[str]) -> str | None:
    for m in re.finditer(r"\b([A-Za-z]\d+)\b", text):
        cand = m.group(1).upper()
        if cand in valid_ids:
            return cand
    # "table 3", "table #3", "table no. 3" (but not "table 3 people")
    m = re.search(rf"\btable\s*(?:#|no\.?\s*|number\s+)?(\d+)\b(?!\s*{_PARTY_SUFFIX})", text, re.IGNORECASE)
    if m and f"T{m.group(1)}" in valid_ids:
        return f"T{m.group(1)}"
    return None


def parse_booking_id(text: str) -> str | None:
    m = re.search(r"\b(B\d+)\b", text, re.IGNORECASE)
    return m.group(1).upper() if m else None


@dataclass
class PendingBooking:
    name: str | None = None
    party: int | None = None
    start: int | None = None


@dataclass
class AgentResponse:
    reply: str
    intent: str
    rag_chunks: list[dict] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)
    quick_actions: list[dict] = field(default_factory=list)
    mode: str = "Local RAG + Deterministic Rules Engine"

    def to_dict(self) -> dict:
        return {
            "reply": self.reply,
            "intent": self.intent,
            "rag_chunks": self.rag_chunks,
            "decisions": self.decisions,
            "quick_actions": self.quick_actions,
            "mode": self.mode,
        }


class BookingAgent:
    """Conversational, RAG-grounded booking agent over BookingService."""

    def __init__(self, service: BookingService, rag: SimpleRulesRAG | None = None):
        self.service = service
        self.rag = rag or SimpleRulesRAG()
        self.pending: dict[str, PendingBooking] = {}

    def reset_session(self, session_id: str) -> None:
        self.pending.pop(session_id, None)

    def _chunks(self, ids: list[str]) -> list[dict]:
        return [c.to_dict() for c in self.rag.get_by_ids(ids)]

    def _maybe_gemini_phrase(self, user_msg: str, draft: str, chunks: list[RetrievedChunk]) -> tuple[str, str]:
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not api_key:
            return draft, "Local RAG + Deterministic Rules Engine"
        try:
            import google.generativeai as genai  # type: ignore

            genai.configure(api_key=api_key)
            model = genai.GenerativeModel("gemini-2.0-flash")
            rag_context = "\n".join(f"- [{c.chunk.id}] {c.chunk.text}" for c in chunks) or "(none)"
            prompt = (
                "You are a concise, factual restaurant booking assistant.\n"
                "STRICT GROUNDING RULE: Rephrase the Verified System Result clearly and politely, "
                "citing ONLY facts and rule IDs present in Verified System Result and Retrieved RULES.md Context. "
                "Do NOT invent any rules, times, tables, menu items, or numbers.\n\n"
                f"User message: {user_msg}\n\n"
                f"Retrieved RULES.md Context:\n{rag_context}\n\n"
                f"Verified System Result:\n{draft}\n"
            )
            resp = model.generate_content(prompt)
            text = (resp.text or "").strip()
            if text:
                return text, "Gemini + Local RAG + Deterministic Rules Engine"
        except Exception:
            pass
        return draft, "Local RAG + Deterministic Rules Engine"

    # ------------------------------------------------------------------ routing
    def handle(self, message: str, session_id: str = "default") -> AgentResponse:
        msg = message.strip()
        if not msg:
            return AgentResponse(reply=HELP_TEXT, intent="help")

        lower = msg.lower()
        valid_tables = set(self.service.avail.tables.keys())
        table_id = parse_table_id(msg, valid_tables)
        booking_id = parse_booking_id(msg)
        times = parse_all_times(msg)
        party = parse_party_size(msg)

        has_book_verb = bool(re.search(r"\b(book|reserve|make a (?:booking|reservation)|new booking|add booking)\b", lower))
        is_question = lower.endswith("?") or bool(
            re.match(r"^(why|what|when|how|can|could|does|do|is|are|was|were|will|explain|tell me|which|any)\b", lower)
        )

        # 0. Abandon a half-finished booking
        if session_id in self.pending and re.search(r"\b(never\s*mind|forget it|cancel (?:that|this|request)|start over|stop)\b", lower):
            self.pending.pop(session_id, None)
            return AgentResponse(reply="Cleared that pending booking request. What would you like to do next?",
                                 intent="cancelled_pending")

        # 1. Help / greeting
        if re.fullmatch(r"(hi|hello|hey|help|menu|options|start|what can you do\??|how does this work\??)[!. ]*", lower) \
                or re.search(r"\bwhat can you (do|help)\b", lower):
            return AgentResponse(reply=HELP_TEXT, intent="help")

        # 2. Continue a multi-turn booking
        starts_new_command = bool(re.search(
            r"\b(book|reserve|block|unblock|cancel|rebook|reschedule|move|change|why|how|explain|available|availability"
            r"|free|show|list|find|status|help|which|when)\b", lower))
        if session_id in self.pending and not starts_new_command:
            return self._continue_pending(session_id, msg)

        # 3. Unblock / reopen a table (R12) — before "block" so "unblock" never blocks
        if re.search(r"\b(unblock|re-?open|reopened|fixed|repaired|back in service|available again)\b"
                     r"|\b(?:remove|lift|clear|delete)\b.*\bblocks?\b", lower) \
                and not (is_question and "unblock" not in lower):
            return self._handle_unblock(msg, table_id)

        # 4. Cancel a booking (by id or by name)
        if re.search(r"\b(cancel|delete|remove|drop)\b", lower) and (booking_id or "book" in lower or "reserv" in lower
                                                                      or parse_guest_name(msg)):
            return self._handle_cancel(msg, booking_id)

        # 5. Change an existing booking: time (rebook) or party size
        change_verb = re.search(r"\b(rebook|reschedule|move|change|shift|push|switch|update|modify|make it|increase|reduce|decrease)\b", lower)
        if booking_id and change_verb:
            if times:
                return self._handle_rebook(booking_id, times[0])
            new_party = party
            if new_party is None:
                m = re.search(r"\bto\s+(\d+)\b(?![:.]\d)", lower)
                new_party = int(m.group(1)) if m else None
            if new_party is not None:
                return self._handle_change_party(booking_id, new_party)
            return AgentResponse(
                reply=(f"What should I change on {booking_id}? Give a new time "
                       f"(e.g. \"move {booking_id} to 20:00\") or a party size (\"change {booking_id} to 6 people\")."),
                intent="change_needs_detail",
                rag_chunks=self._chunks(["R2", "R3", "R12"]),
            )

        # 6. Block a table (R8, R5-relaxed, R9). Never for booking requests or questions.
        block_words = re.search(
            r"\b(block|blocked|broken|break|out of (?:order|service)|maintenance|flood(?:ed)?|closed|reserved for staff"
            r"|private (?:party|event|function))\b", lower)
        polite_request = bool(re.match(r"^(can|could|would|will)\s+you\s+(please\s+)?block\b", lower))
        if table_id and block_words and not has_book_verb and (not is_question or polite_request):
            return self._handle_block(msg, table_id, times)
        # Questions about one table ("Is T3 blocked?", "Is T3 fixed yet?") -> that table's schedule
        if table_id and is_question and re.search(r"\b(blocked|broken|fixed|repaired|working|out of order|busy|booked)\b", lower):
            return self._handle_availability_query(msg, table_id, None, times)

        # 7. Look up a booking
        if booking_id and (re.fullmatch(r"\s*b\d+\s*\??", lower)
                           or re.search(r"\b(status|find|show|details?|check|look|where|what|when|which|info)\b", lower)):
            return self._handle_lookup(booking_id=booking_id)
        if re.search(r"\b(booking|reservation)s?\b", lower) and re.search(
                r"\b(find|look\s*up|lookup|check|show|status|details?|do (?:i|we) have|my|what time|when)\b", lower):
            name = parse_guest_name(msg)
            if name:
                return self._handle_lookup(name=name)

        # 8. Floor plan / bookings list / occupancy
        if re.search(r"\b(floor\s*plan|show\s+(?:all\s+)?bookings|list\s+(?:all\s+)?bookings|all\s+bookings"
                     r"|current\s+bookings|tonight's\s+bookings|needs\s+rebooking|show\s+blocks|list\s+blocks"
                     r"|blocked\s+tables|which\s+tables\s+are\s+blocked)\b", lower):
            return self._handle_status_query()
        if re.search(r"\b(how\s+busy|occupancy|how\s+full|summary|overview|seats\s+left|capacity\s+(?:at|left|now))\b", lower):
            return self._handle_occupancy(times[0] if times else None)

        # 9. Availability (never books anything)
        has_avail_words = bool(re.search(
            r"(?<!-)\b(available|unavailable|availability|free|vacant|open\s+tables?|openings|any\s+tables?|room\s+for"
            r"|is\s+there\s+(?:a\s+)?(?:table|space|room)|do\s+you\s+have\s+(?:a\s+)?(?:table|space|room)"
            r"|can\s+you\s+(?:fit|seat|accommodate|take)|when\s+can|what\s+times|which\s+times?|slots"
            r"|earliest|latest|soonest|next\s+(?:available|free|table|slot))\b",
            lower,
        ))
        if has_avail_words and not has_book_verb:
            return self._handle_availability_query(msg, table_id, party, times)

        # 10. Policy question answered from RULES.md
        if is_question and not has_book_verb:
            return self._handle_policy_qa(msg)

        # 11. New booking
        name = parse_guest_name(msg)
        if has_book_verb or (party is not None and times):
            if name and party is not None and times:
                return self._execute_booking(msg, name, party, times[0])
            pend = PendingBooking(name=name, party=party, start=times[0] if times else None)
            self.pending[session_id] = pend
            return self._prompt_missing_booking_slots(pend)

        # 12. Fallback to grounded RAG policy Q&A
        return self._handle_policy_qa(msg)

    # ------------------------------------------------------------------ booking
    def _continue_pending(self, session_id: str, msg: str) -> AgentResponse:
        pend = self.pending[session_id]
        party_known_before = pend.party is not None
        if pend.party is None:
            p = parse_party_size(msg)
            if p is None and re.fullmatch(r"\s*\d+\s*", msg):
                p = int(msg.strip())
            if p is None:
                w = msg.strip().lower()
                p = WORD_NUMBERS.get(w)
            if p is not None:
                pend.party = p
        if pend.start is None:
            ts = parse_all_times(msg)
            if not ts:
                m = re.fullmatch(r"\s*(\d{1,2})\s*", msg)
                if m and party_known_before and 1 <= int(m.group(1)) <= 11:
                    ts = [(int(m.group(1)) + 12) * 60]   # bare "7" once party is known
            if ts:
                pend.start = ts[0]
        if pend.name is None:
            n = parse_guest_name(msg)
            if n is None and re.fullmatch(r"\s*[A-Za-z][A-Za-z'-]{1,24}\s*", msg):
                cand = msg.strip()
                if _ok_name(cand):
                    n = cand[0].upper() + cand[1:]
            if n is not None:
                pend.name = n

        if pend.name and pend.party is not None and pend.start is not None:
            self.pending.pop(session_id, None)
            return self._execute_booking(msg, pend.name, pend.party, pend.start)
        return self._prompt_missing_booking_slots(pend)

    def _prompt_missing_booking_slots(self, pend: PendingBooking) -> AgentResponse:
        missing = []
        if pend.party is None:
            missing.append(f"party size (1–{MAX_PARTY})")
        if pend.start is None:
            missing.append(f"start time ({hhmm(OPEN)}–{hhmm(LAST_SEATING)} on 15-min slots)")
        if pend.name is None:
            missing.append("guest name")

        have = []
        if pend.party is not None:
            have.append(f"party of {pend.party}")
        if pend.start is not None:
            have.append(f"at {hhmm(pend.start)}")
        if pend.name is not None:
            have.append(f"under {pend.name}")

        prefix = f"Got it ({', '.join(have)}). " if have else ""
        hint = ""
        if pend.party is not None and pend.start is None:
            times = [t for t, _ in available_times(self.service.avail, pend.party)]
            hint = f" Times that currently have room for {pend.party}: {_ranges(times)}." if times else \
                f" Note: no start time tonight currently has room for {pend.party}."
        return AgentResponse(
            reply=f"{prefix}Please provide the {', '.join(missing)}.{hint}",
            intent="slot_filling",
            rag_chunks=self._chunks(["R1", "R2", "R3"]),
        )

    def _execute_booking(self, user_msg: str, name: str, party: int, start: int) -> AgentResponse:
        decision = self.service.request(name, party, start)
        rule_ids = _extract_rule_ids_from_traces([decision])
        chunks = self.rag.get_by_ids(rule_ids)
        draft = self._format_decision_reply(decision)
        reply, mode = self._maybe_gemini_phrase(user_msg, draft, chunks)

        quick_actions = []
        if decision.kind == "alternatives" and decision.alternatives:
            quick_actions = [
                {"type": "book", "label": f"Book {name} (party of {party}) at {hhmm(alt)}",
                 "name": name, "party": party, "time": hhmm(alt)}
                for alt in decision.alternatives
            ]

        return AgentResponse(
            reply=reply,
            intent="book_table",
            rag_chunks=[c.to_dict() for c in chunks],
            decisions=[serialize_decision(decision)],
            quick_actions=quick_actions,
            mode=mode,
        )

    def _format_decision_reply(self, d: Decision) -> str:
        trace = f"\nRule trace: {'; '.join(d.trace)}"
        if d.kind == "confirmed" and d.booking:
            combo = " (tables pushed together per R11)" if len(d.booking.table_ids) > 1 else ""
            return (f"Confirmed {d.booking.id} for {d.booking.name} (party of {d.booking.party}) "
                    f"at {hhmm(d.booking.start)}–{hhmm(d.booking.start + DURATION)} on table "
                    f"{d.booking.table_id}{combo}.{trace}")
        if d.kind == "moved" and d.booking:
            return (f"Moved {d.booking.id} ({d.booking.name}, party of {d.booking.party} at "
                    f"{hhmm(d.booking.start)}) to table {d.booking.table_id}.{trace}")
        if d.kind == "updated" and d.booking:
            return (f"Updated {d.booking.id} ({d.booking.name}): party of {d.booking.party} at "
                    f"{hhmm(d.booking.start)} on table {d.booking.table_id}.{trace}")
        if d.kind == "cancelled" and d.booking:
            return f"Cancelled {d.booking.id} ({d.booking.name}); table {d.booking.table_id or '-'} released.{trace}"
        if d.kind == "alternatives":
            opts = ", ".join(hhmm(t) for t in d.alternatives) if d.alternatives else "none within ±90 minutes"
            head = (f"Could not change {d.subject}; the original booking is unchanged."
                    if d.booking else f"Could not book {d.subject}. No table or combination fits.")
            return f"{head} Alternative start times: {opts}.{trace}"
        if d.kind == "needs_rebooking":
            opts = ", ".join(hhmm(t) for t in d.alternatives) if d.alternatives else "none within ±90 minutes"
            return (f"{d.subject} could not be re-seated and is flagged as NEEDS REBOOKING (staff to call guest). "
                    f"Alternative times: {opts}.{trace}")
        if d.trace and d.trace[0].startswith("Lookup:"):
            return f"I couldn't find {d.subject}. Say \"show bookings\" to list tonight's bookings."
        return f"Rejected {d.subject}.{trace}"

    # ------------------------------------------------------------------ changes
    def _decision_response(self, d: Decision, intent: str, quick_actions: list[dict] | None = None) -> AgentResponse:
        return AgentResponse(
            reply=self._format_decision_reply(d),
            intent=intent,
            rag_chunks=self._chunks(_extract_rule_ids_from_traces([d])),
            decisions=[serialize_decision(d)],
            quick_actions=quick_actions or [],
        )

    def _handle_rebook(self, booking_id: str, start: int) -> AgentResponse:
        d = self.service.rebook_existing(booking_id, start)
        qas = [{"type": "rebook", "label": f"Move {booking_id} to {hhmm(t)}", "booking_id": booking_id, "time": hhmm(t)}
               for t in d.alternatives]
        return self._decision_response(d, "rebook", qas)

    def _handle_change_party(self, booking_id: str, new_party: int) -> AgentResponse:
        d = self.service.change_party(booking_id, new_party)
        return self._decision_response(d, "change_party")

    def _handle_cancel(self, msg: str, booking_id: str | None) -> AgentResponse:
        if booking_id:
            return self._decision_response(self.service.cancel_booking(booking_id), "cancel_booking")
        name = parse_guest_name(msg)
        if not name:
            return AgentResponse(reply="Which booking should I cancel? Give the booking id (e.g. B3) or the guest name.",
                                 intent="cancel_needs_detail")
        matches = self.service.find_bookings(name)
        if not matches:
            return AgentResponse(reply=f"I couldn't find any booking under {name}. Say \"show bookings\" to see tonight's list.",
                                 intent="cancel_booking")
        if len(matches) > 1:
            return AgentResponse(
                reply=f"{name} has {len(matches)} bookings — which one should I cancel?\n"
                      + "\n".join(self._booking_line(b) for b in matches),
                intent="cancel_needs_detail",
                quick_actions=[{"type": "chat", "label": f"Cancel {b.id} ({hhmm(b.start)})", "message": f"cancel {b.id}"}
                               for b in matches],
            )
        return self._decision_response(self.service.cancel_booking(matches[0].id), "cancel_booking")

    # ------------------------------------------------------------------ blocks
    def _handle_block(self, msg: str, table_id: str, times: list[int]) -> AgentResponse:
        if len(times) >= 2:
            b_start, b_end = times[0], times[1]
        elif len(times) == 1:
            b_start = times[0]
            dur = re.search(r"\bfor\s+(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?)\b", msg, re.IGNORECASE)
            if dur:
                n = float(dur.group(1))
                b_end = b_start + int(n * 60 if dur.group(2).lower().startswith("h") else n)
            else:
                b_end = CLOSE
        else:
            b_start, b_end = OPEN, CLOSE
        if b_end <= b_start:
            return AgentResponse(reply=f"The block must end after it starts ({hhmm(b_start)} → {hhmm(b_end)}). "
                                       f"Try e.g. \"Block {table_id} from 19:00 to 21:00\".",
                                 intent="block_table")

        reason = self._extract_block_reason(msg)
        decisions = self.service.block_table(table_id, b_start, b_end, reason)
        rule_ids = _extract_rule_ids_from_traces(decisions) or ["R8", "R5-relaxed", "R9"]
        chunks = [c.to_dict() for c in self.rag.get_by_ids(rule_ids)]
        undo = [{"type": "unblock", "label": f"Undo: unblock {table_id}", "table_id": table_id}]

        if not decisions:
            return AgentResponse(
                reply=(f"Blocked {table_id} from {hhmm(b_start)} to {hhmm(b_end)} ({reason}). "
                       f"Per R8, no confirmed bookings overlapped this block, so existing bookings were left alone."),
                intent="block_table", rag_chunks=chunks, quick_actions=undo,
            )

        lines = [f"Blocked {table_id} from {hhmm(b_start)} to {hhmm(b_end)} ({reason}). "
                 f"Impacted bookings (processed oldest first per R8):"]
        quick_actions = []
        for d in decisions:
            lines.append(self._format_decision_reply(d))
            if d.kind == "needs_rebooking" and d.booking:
                for alt in d.alternatives:
                    quick_actions.append({"type": "rebook", "label": f"Rebook {d.booking.id} ({d.booking.name}) at {hhmm(alt)}",
                                          "booking_id": d.booking.id, "time": hhmm(alt)})
        return AgentResponse(
            reply="\n\n".join(lines), intent="block_table", rag_chunks=chunks,
            decisions=[serialize_decision(d) for d in decisions], quick_actions=quick_actions + undo,
        )

    def _handle_unblock(self, msg: str, table_id: str | None) -> AgentResponse:
        blocks = self.service.avail.blocks
        if not blocks:
            return AgentResponse(reply="No tables are blocked right now.", intent="unblock_table")
        if table_id is None:
            if re.search(r"\ball\b", msg.lower()):
                targets = sorted({b.table_id for b in blocks})
            else:
                return AgentResponse(
                    reply="Which table should I unblock? Currently blocked:\n"
                          + "\n".join(f"• {b.table_id} {hhmm(b.start)}–{hhmm(b.end)} ({b.reason})" for b in blocks),
                    intent="unblock_needs_detail",
                    quick_actions=[{"type": "unblock", "label": f"Unblock {t}", "table_id": t}
                                   for t in sorted({b.table_id for b in blocks})],
                )
        else:
            targets = [table_id]

        removed_all, decisions = [], []
        for tid in targets:
            removed, ds = self.service.unblock_table(tid)
            removed_all += removed
            decisions += ds
        if not removed_all:
            return AgentResponse(reply=f"{table_id} has no block to remove.", intent="unblock_table")

        lines = ["Removed block(s): " + "; ".join(
            f"{b.table_id} {hhmm(b.start)}–{hhmm(b.end)} ({b.reason})" for b in removed_all) + "."]
        if decisions:
            lines.append("Per R12, flagged bookings were retried at their original time:")
            lines += [self._format_decision_reply(d) for d in decisions]
        still = [b for b in self.service.avail.bookings if b.status == "needs_rebooking"]
        if still:
            lines.append("Still needing rebooking: " + ", ".join(f"{b.id} ({b.name})" for b in still))
        return AgentResponse(
            reply="\n\n".join(lines), intent="unblock_table",
            rag_chunks=self._chunks(["R12", "R5-relaxed"]),
            decisions=[serialize_decision(d) for d in decisions],
        )

    # ------------------------------------------------------------------ lookups
    @staticmethod
    def _booking_line(b: Booking) -> str:
        where = b.table_id or "no table (needs rebooking)"
        return f"• {b.id} {b.name}, party of {b.party}, {hhmm(b.start)}–{hhmm(b.start + DURATION)} → {where} [{b.status}]"

    def _handle_lookup(self, booking_id: str | None = None, name: str | None = None) -> AgentResponse:
        if booking_id:
            b = self.service.get_booking(booking_id)
            found = [b] if b else []
            who = booking_id
        else:
            found = self.service.find_bookings(name or "")
            who = name
        if not found:
            return AgentResponse(reply=f"I couldn't find a booking for {who}. Say \"show bookings\" to list tonight's bookings.",
                                 intent="lookup_booking")
        qas = []
        for b in found:
            qas.append({"type": "chat", "label": f"Cancel {b.id}", "message": f"cancel {b.id}"})
            if b.status == "needs_rebooking":
                for t in find_alternatives(self.service.avail, b.party, b.start, relaxed=True):
                    qas.append({"type": "rebook", "label": f"Rebook {b.id} at {hhmm(t)}", "booking_id": b.id, "time": hhmm(t)})
        return AgentResponse(reply="\n".join(self._booking_line(b) for b in found), intent="lookup_booking",
                             quick_actions=qas)

    def _handle_status_query(self) -> AgentResponse:
        bookings = sorted(self.service.avail.bookings, key=lambda b: (b.start, b.id))
        blocks = self.service.avail.blocks
        parts = []
        if not bookings:
            parts.append("No bookings yet tonight.")
        else:
            covers = sum(b.party for b in bookings if b.status == "confirmed")
            parts.append(f"Bookings ({len(bookings)}, {covers} guests confirmed):")
            parts += [self._booking_line(b) for b in bookings]
        if blocks:
            parts.append(f"\nActive blocks ({len(blocks)}):")
            parts += [f"• {blk.table_id} blocked {hhmm(blk.start)}–{hhmm(blk.end)} ({blk.reason})" for blk in blocks]
        return AgentResponse(reply="\n".join(parts), intent="status_query",
                             rag_chunks=self._chunks(["RESTAURANT", "R8", "R9"]))

    def _handle_occupancy(self, start: int | None) -> AgentResponse:
        avail = self.service.avail
        total = sum(t.seats for t in avail.tables.values())
        times = [start] if start is not None else seating_slots()[::4]   # hourly when no time given
        lines = [f"Capacity: {len(avail.tables)} tables, {total} seats in all (largest table 8; bigger groups use R11)."]
        for t in times:
            free_tables = [tid for tid in sorted(avail.tables) if avail.is_free(tid, t)[0]]
            free_seats = sum(avail.tables[tid].seats for tid in free_tables)
            biggest = self._largest_seatable(t)
            lines.append(f"• {hhmm(t)}: {len(free_tables)}/{len(avail.tables)} tables free ({free_seats} seats)"
                         f"{', largest new party we can seat: ' + str(biggest) if biggest else ', fully booked'}")
        return AgentResponse(reply="\n".join(lines), intent="occupancy", rag_chunks=self._chunks(["RESTAURANT", "R11"]))

    def _largest_seatable(self, start: int) -> int:
        for p in range(MAX_PARTY, 0, -1):
            if choose_seating(self.service.avail, p, start)[0]:
                return p
        return 0

    # ------------------------------------------------------------------ availability
    def _handle_availability_query(self, msg: str, table_id: str | None, party: int | None,
                                   times: list[int]) -> AgentResponse:
        avail = self.service.avail
        lower = msg.lower()
        chunks = self._chunks(["RESTAURANT", "R4", "R5", "R6", "R11"])

        if party is not None and not 1 <= party <= MAX_PARTY:
            return AgentResponse(reply=f"Per R1 we take parties of 1–{MAX_PARTY}; a group of {party} should call the restaurant.",
                                 intent="availability_query", rag_chunks=self._chunks(["R1"]))

        start = times[0] if times else None
        if start is not None:
            bad = [reason for rid, ok, reason in check_request(party or 1, start) if not ok and rid in ("R2", "R3")]
            if bad:
                near = sorted(seating_slots(), key=lambda t: (abs(t - start), t))[:2]
                return AgentResponse(
                    reply=f"{bad[0]}. Per R2 & R3, seatings start {hhmm(OPEN)}–{hhmm(LAST_SEATING)} on 15-minute slots. "
                          f"Nearest valid start times: {', '.join(map(hhmm, sorted(near)))}.",
                    intent="availability_query", rag_chunks=self._chunks(["R2", "R3"]))

        # A specific table
        if table_id:
            t = avail.tables[table_id]
            if start is not None:
                free, why = avail.is_free(table_id, start)
                reply = f"At {hhmm(start)}–{hhmm(start + DURATION)}, {table_id} ({t.seats} seats) is {'FREE' if free else f'NOT FREE ({why})'}."
                if not free:
                    reply += f" {table_id} can still start a seating at: {_ranges(avail.free_starts(table_id))}."
            else:
                taken = [b for b in avail.bookings if b.status == "confirmed" and table_id in b.table_ids]
                reply = f"{table_id} ({t.seats} seats) can start a 90-minute seating at: {_ranges(avail.free_starts(table_id))}."
                if taken:
                    reply += "\nBooked: " + "; ".join(f"{b.id} {b.name} {hhmm(b.start)}–{hhmm(b.start + DURATION)}" for b in sorted(taken, key=lambda b: b.start))
                blocks = avail.blocks_for(table_id)
                if blocks:
                    reply += "\nBlocked: " + "; ".join(f"{hhmm(b.start)}–{hhmm(b.end)} ({b.reason})" for b in blocks)
            return AgentResponse(reply=reply, intent="availability_query", rag_chunks=chunks)

        # A party size, at a time or across the evening
        if party is not None:
            if start is not None:
                tables, trace = choose_seating(avail, party, start)
                if tables:
                    ids = "+".join(t.id for t in tables)
                    how = "combined tables " if len(tables) > 1 else "table "
                    reply = (f"Yes — a party of {party} can be seated at {hhmm(start)}–{hhmm(start + DURATION)} on {how}{ids}. "
                             f"Nothing is booked yet.")
                    qas = [{"type": "chat", "label": f"Book {party} at {hhmm(start)}", "message": f"Book a table for {party} at {hhmm(start)}"}]
                else:
                    alts = find_alternatives(avail, party, start)
                    reply = (f"No — nothing fits a party of {party} at {hhmm(start)}. "
                             + (f"Nearest times with room (R7): {', '.join(map(hhmm, alts))}." if alts
                                else "No other time within 90 minutes has room either."))
                    qas = [{"type": "chat", "label": f"Book {party} at {hhmm(t)}", "message": f"Book a table for {party} at {hhmm(t)}"}
                           for t in alts]
                return AgentResponse(reply=reply + "\nRule trace: " + "; ".join(trace), intent="availability_query",
                                     rag_chunks=chunks, quick_actions=qas)

            options = available_times(avail, party)
            if not options:
                return AgentResponse(reply=f"Sorry, no start time tonight has room for a party of {party}.",
                                     intent="availability_query", rag_chunks=chunks)
            if re.search(r"\b(earliest|soonest|first|next)\b", lower):
                options = options[:1]
            elif re.search(r"\b(latest|last)\b", lower):
                options = options[-1:]
            if len(options) == 1:
                t, tables = options[0]
                reply = f"For a party of {party}, {hhmm(t)} is available on {'+'.join(x.id for x in tables)}."
            else:
                reply = f"For a party of {party}, these start times have room tonight: {_ranges([t for t, _ in options])}."
                if any(len(tbls) > 1 for _, tbls in options):
                    reply += " (Some use combined tables per R11.)"
            qas = [{"type": "chat", "label": f"Book {party} at {hhmm(t)}", "message": f"Book a table for {party} at {hhmm(t)}"}
                   for t, _ in options[:4]]
            return AgentResponse(reply=reply, intent="availability_query", rag_chunks=chunks, quick_actions=qas)

        # A time but no party: per-table status
        if start is not None:
            lines = [f"Live table status for {hhmm(start)}–{hhmm(start + DURATION)}:"]
            for t in sorted(avail.tables.values(), key=lambda x: (x.seats, x.id)):
                free, why = avail.is_free(t.id, start)
                lines.append(f"• {t.id} ({t.seats} seats): {'FREE' if free else why}")
            biggest = self._largest_seatable(start)
            lines.append(f"Largest new party we can seat at {hhmm(start)}: {biggest}" if biggest
                         else f"We are fully booked at {hhmm(start)}.")
            return AgentResponse(reply="\n".join(lines), intent="availability_query", rag_chunks=chunks)

        # Nothing specific: evening overview
        lines = [f"Seating runs {hhmm(OPEN)}–{hhmm(LAST_SEATING)} (90-minute tables, close {hhmm(CLOSE)}). "
                 f"Free start times per table tonight:"]
        for t in sorted(avail.tables.values(), key=lambda x: (x.seats, x.id)):
            lines.append(f"• {t.id} ({t.seats} seats): {_ranges(avail.free_starts(t.id))}")
        lines.append("Tell me a party size (and optionally a time) and I'll check exactly what fits.")
        return AgentResponse(reply="\n".join(lines), intent="availability_query", rag_chunks=chunks)

    # ------------------------------------------------------------------ policy
    def _handle_policy_qa(self, msg: str) -> AgentResponse:
        chunks = self.rag.retrieve(msg, top_k=3, min_score=0.10)
        if not chunks:
            return AgentResponse(
                reply=(
                    "I cannot answer that because it is not covered in RULES.md. "
                    "To avoid hallucinating, I only answer questions grounded in the restaurant's documented booking rules (R1–R12) and live table state. "
                    "Say \"help\" to see what I can do."
                ),
                intent="out_of_scope",
                rag_chunks=[],
            )

        citations = "\n".join(f"• [{c.chunk.id}] {c.chunk.text}" for c in chunks)
        draft = f"Based on RULES.md:\n{citations}"
        reply, mode = self._maybe_gemini_phrase(msg, draft, chunks)
        return AgentResponse(reply=reply, intent="policy_qa", rag_chunks=[c.to_dict() for c in chunks], mode=mode)

    @staticmethod
    def _extract_block_reason(msg: str) -> str:
        m = re.search(r"\b(?:because(?:\s+of)?|reason(?:\s+is)?|due\s+to|for)\s+(.+)$", msg, re.IGNORECASE)
        if m:
            cleaned = re.sub(r"\b(?:from|to|at|until|till)\s+\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?\b", "", m.group(1), flags=re.IGNORECASE)
            cleaned = re.sub(r"\b\d+(?:\.\d+)?\s*(?:hours?|hrs?|h|minutes?|mins?)\b", "", cleaned, flags=re.IGNORECASE)
            cleaned = cleaned.strip(" .,-")
            if cleaned:
                return cleaned[:60]
        for kw in ("broken leg", "broken", "private party", "private event", "flood", "maintenance", "deep clean",
                   "out of order", "out of service"):
            if kw in msg.lower():
                return kw
        return "blocked by staff"
