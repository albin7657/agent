"""Grounded Booking Agent combining SimpleRulesRAG + BookingService.

Design principle (anti-hallucination):
1. All policy questions are answered ONLY from retrieved RULES.md chunks.
   If no rule chunk matches, the agent refuses to guess.
2. All booking, blocking, rebooking, and availability decisions are executed
   deterministically by BookingService (R1-R10). The agent never invents
   table assignments, capacities, or alternative times.
3. Optional Gemini phrasing (only if GEMINI_API_KEY/GOOGLE_API_KEY is set)
   is strictly fed the retrieved RAG chunks and Decision trace, never raw
   decision authority.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from explainer import explain
from models import Decision
from rag import RetrievedChunk, SimpleRulesRAG
from rules import CLOSE, LAST_SEATING, OPEN, hhmm, to_min
from service import BookingService

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "couple": 2, "solo": 1,
}

NON_NAME_WORDS = {
    "a", "an", "the", "table", "tables", "seat", "seats", "booking", "book",
    "reserve", "reservation", "party", "people", "person", "guests", "guest",
    "tonight", "today", "evening", "dinner", "please", "thanks", "thank",
    "me", "us", "for", "at", "from", "to", "until", "by", "on", "in", "under",
    "name", "available", "availability", "free", "check", "rebook", "move",
}


def serialize_decision(d: Decision) -> dict:
    return {
        "kind": d.kind,
        "subject": d.subject,
        "trace": list(d.trace),
        "explanation": explain(d),
        "alternatives": [hhmm(t) for t in d.alternatives],
        "booking": (
            {
                "id": d.booking.id,
                "seq": d.booking.seq,
                "name": d.booking.name,
                "party": d.booking.party,
                "start": hhmm(d.booking.start),
                "table_id": d.booking.table_id,
                "status": d.booking.status,
            }
            if d.booking else None
        ),
    }


def _extract_rule_ids_from_traces(decisions: list[Decision]) -> list[str]:
    found: list[str] = []
    for d in decisions:
        for step in d.trace:
            for match in re.findall(r"R(?:10|[1-9])(?:-relaxed)?", step):
                if match not in found:
                    found.append(match)
    return found


def parse_all_times(text: str) -> list[int]:
    """Extract clock times like '19:00', '7pm', '7:30 pm', '20:30' in order."""
    matches: list[tuple[int, int]] = []

    # 24h or 12h with colon: 19:00, 7:30pm, 7:30 pm
    for m in re.finditer(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?\b", text, re.IGNORECASE):
        h, minute = int(m.group(1)), int(m.group(2))
        ampm = (m.group(3) or "").lower()
        if minute >= 60 or h > 23:
            continue
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
        matches.append((m.start(), h * 60 + minute))

    # Bare hour with am/pm: 7pm, 8 pm
    for m in re.finditer(r"\b(\d{1,2})\s*(am|pm)\b", text, re.IGNORECASE):
        # Skip if already part of HH:MM matched above
        if any(abs(m.start() - pos) <= 3 for pos, _ in matches):
            continue
        h = int(m.group(1))
        ampm = m.group(2).lower()
        if h > 12 or h == 0:
            continue
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
        matches.append((m.start(), h * 60))

    matches.sort(key=lambda x: x[0])
    return [val for _, val in matches]


def parse_party_size(text: str) -> int | None:
    patterns = [
        r"\bparty\s+of\s+(\d+)\b",
        r"\bgroup\s+of\s+(\d+)\b",
        r"\btable\s+for\s+(\d+)\b",
        r"\b(?:book|reserve|seat)\s+(\d+)\b",
        r"\bfor\s+(\d+)\s*(?:people|persons|guests|ppl|seats?)?\b",
        r"\b(\d+)\s*(?:people|persons|guests|ppl)\b",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return int(m.group(1))

    lower = text.lower()
    if re.search(r"\ba\s+couple\b|\bcouple\b", lower):
        return 2
    for word, num in WORD_NUMBERS.items():
        if re.search(rf"\b(?:party\s+of|for)\s+{word}\b|\b{word}\s+(?:people|guests|persons)\b", lower):
            return num
    return None


def parse_guest_name(text: str) -> str | None:
    # Explicit patterns first: "name is Maya", "under Maya", "for Maya"
    explicit = [
        r"\b(?:name\s+is|named|under(?:\s+name)?)\s+([A-Za-z][A-Za-z'-]{1,24})\b",
        r"\bfor\s+([A-Za-z][A-Za-z'-]{1,24})\b",
        r"\bbook\s+([A-Za-z][A-Za-z'-]{1,24})\b",
    ]
    for pat in explicit:
        for m in re.finditer(pat, text, re.IGNORECASE):
            cand = m.group(1)
            if cand.lower() not in NON_NAME_WORDS and cand.lower() not in WORD_NUMBERS:
                return cand.capitalize()
    return None


def parse_table_id(text: str, valid_ids: set[str]) -> str | None:
    for m in re.finditer(r"\b([A-Za-z]\d+|\d+)\b", text):
        cand = m.group(1).upper()
        if cand in valid_ids:
            return cand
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

    def handle(self, message: str, session_id: str = "default") -> AgentResponse:
        msg = message.strip()
        if not msg:
            return AgentResponse(
                reply="Tell me what you'd like to do — for example, book a table, block a table, check availability, or ask about booking rules.",
                intent="empty",
            )

        lower = msg.lower()
        valid_tables = set(self.service.avail.tables.keys())

        # Check if user is completing a multi-turn pending booking
        starts_new_command = bool(
            re.search(r"\b(book|reserve|block|cancel|rebook|reschedule|move|why|what are|how|explain)\b", lower)
        )
        if session_id in self.pending and not starts_new_command:
            if any(kw in lower for kw in ("nevermind", "forget it", "cancel request", "start over")):
                self.pending.pop(session_id, None)
                return AgentResponse(reply="Cleared that pending booking request. What would you like to do next?", intent="cancelled_pending")

            pend = self.pending[session_id]
            if pend.party is None:
                p = parse_party_size(msg)
                if p is None and re.fullmatch(r"\s*\d+\s*", msg):
                    p = int(msg.strip())
                if p is not None:
                    pend.party = p
            if pend.start is None:
                ts = parse_all_times(msg)
                if ts:
                    pend.start = ts[0]
            if pend.name is None:
                n = parse_guest_name(msg)
                if n is None and re.fullmatch(r"\s*[A-Za-z][A-Za-z'-]{1,24}\s*", msg):
                    cand = msg.strip()
                    if cand.lower() not in NON_NAME_WORDS and cand.lower() not in WORD_NUMBERS:
                        n = cand.capitalize()
                if n is not None:
                    pend.name = n

            if pend.name and pend.party is not None and pend.start is not None:
                self.pending.pop(session_id, None)
                return self._execute_booking(msg, pend.name, pend.party, pend.start)
            return self._prompt_missing_booking_slots(session_id, pend)

        # 1. Cancel existing booking
        if re.search(r"\b(cancel|delete|remove)\b", lower) and parse_booking_id(msg):
            bid = parse_booking_id(msg)
            assert bid is not None
            decision = self.service.cancel_booking(bid)
            chunks = self.rag.retrieve("booking confirmed table", top_k=2)
            return AgentResponse(
                reply=explain(decision),
                intent="cancel_booking",
                rag_chunks=[c.to_dict() for c in chunks],
                decisions=[serialize_decision(decision)],
            )

        # 2. Rebook an existing booking (e.g. "Rebook B2 at 17:30")
        if re.search(r"\b(rebook|reschedule|move)\b", lower) and parse_booking_id(msg):
            bid = parse_booking_id(msg)
            times = parse_all_times(msg)
            assert bid is not None
            if not times:
                return AgentResponse(
                    reply=f"What time should I try rebooking {bid} to? (Seating hours are {hhmm(OPEN)}–{hhmm(LAST_SEATING)} on 15-minute slots.)",
                    intent="rebook_needs_time",
                    rag_chunks=[c.to_dict() for c in self.rag.get_by_ids(["R2", "R3", "R9"])],
                )
            decision = self.service.rebook_existing(bid, times[0])
            rule_ids = _extract_rule_ids_from_traces([decision])
            chunks = self.rag.get_by_ids(rule_ids)
            quick_actions = [
                {
                    "type": "rebook",
                    "label": f"Rebook {bid} at {hhmm(t)}",
                    "booking_id": bid,
                    "time": hhmm(t),
                }
                for t in decision.alternatives
            ]
            return AgentResponse(
                reply=self._format_decision_reply(decision),
                intent="rebook",
                rag_chunks=[c.to_dict() for c in chunks],
                decisions=[serialize_decision(decision)],
                quick_actions=quick_actions,
            )

        # 3. Block table (availability change: R8, R5-relaxed, R9)
        table_id = parse_table_id(msg, valid_tables)
        is_block_intent = bool(
            table_id and re.search(r"\b(block|broken|break|out|unavailable|private|maintenance|flood|closed)\b", lower)
        )
        if is_block_intent and table_id:
            times = parse_all_times(msg)
            if len(times) >= 2:
                b_start, b_end = times[0], times[1]
            elif len(times) == 1:
                b_start, b_end = times[0], CLOSE
            else:
                b_start, b_end = OPEN, CLOSE

            reason = self._extract_block_reason(msg)
            decisions = self.service.block_table(table_id, b_start, b_end, reason)
            rule_ids = _extract_rule_ids_from_traces(decisions) or ["R8", "R5-relaxed", "R9"]
            chunks = self.rag.get_by_ids(rule_ids)

            if not decisions:
                reply = (
                    f"Blocked {table_id} from {hhmm(b_start)} to {hhmm(b_end)} ({reason}). "
                    f"Per R8, no confirmed bookings overlapped this block, so existing bookings were left alone."
                )
                return AgentResponse(
                    reply=reply,
                    intent="block_table",
                    rag_chunks=[c.to_dict() for c in chunks],
                )

            lines = [f"Blocked {table_id} from {hhmm(b_start)} to {hhmm(b_end)} ({reason}). Impacted bookings (processed oldest first per R8):"]
            quick_actions = []
            for d in decisions:
                lines.append(self._format_decision_reply(d))
                if d.kind == "needs_rebooking" and d.booking and d.alternatives:
                    for alt in d.alternatives:
                        quick_actions.append({
                            "type": "rebook",
                            "label": f"Rebook {d.booking.id} ({d.booking.name}) at {hhmm(alt)}",
                            "booking_id": d.booking.id,
                            "time": hhmm(alt),
                        })

            return AgentResponse(
                reply="\n\n".join(lines),
                intent="block_table",
                rag_chunks=[c.to_dict() for c in chunks],
                decisions=[serialize_decision(d) for d in decisions],
                quick_actions=quick_actions,
            )

        # 4. Status / Floor plan query
        if re.search(r"\b(floor\s*plan|show\s+bookings|list\s+bookings|all\s+bookings|current\s+bookings|needs\s+rebooking|show\s+blocks)\b", lower):
            return self._handle_status_query()

        # 5. Policy / Rule Q&A vs Availability Check vs New Booking
        is_question = lower.endswith("?") or bool(
            re.match(r"^(why|what|when|how|can|could|does|do|is|are|explain|tell me)\b", lower)
        )
        has_book_verb = bool(re.search(r"\b(book|reserve|seat|make a booking|add booking|new booking)\b", lower))
        has_avail_words = bool(re.search(
            r"(?<!-)\b(available|availability|free\s+tables?|tables?\s+free|is\s+[a-z]\d+\s+free|open\s+tables|which\s+tables|what\s+tables)\b",
            lower,
        ))

        if has_avail_words and not has_book_verb:
            return self._handle_availability_query(msg, table_id)

        # If it asks a policy question ("Why can't a couple take T6?", "What is the last seating?")
        # without an explicit booking action, answer using RAG over RULES.md.
        if is_question and not has_book_verb:
            return self._handle_policy_qa(msg)

        # 6. New booking intent (or anything mentioning party/time/book)
        party = parse_party_size(msg)
        times = parse_all_times(msg)
        name = parse_guest_name(msg)
        if has_book_verb or (party is not None and times):
            if name and party is not None and times:
                return self._execute_booking(msg, name, party, times[0])
            pend = PendingBooking(name=name, party=party, start=times[0] if times else None)
            self.pending[session_id] = pend
            return self._prompt_missing_booking_slots(session_id, pend)

        # 7. Fallback to grounded RAG policy Q&A
        return self._handle_policy_qa(msg)

    def _prompt_missing_booking_slots(self, session_id: str, pend: PendingBooking) -> AgentResponse:
        missing = []
        if pend.party is None:
            missing.append("party size (1–8)")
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
        chunks = self.rag.retrieve("party size opening last seating 15-minute grid", top_k=3)
        return AgentResponse(
            reply=f"{prefix}Please provide the {', '.join(missing)}.",
            intent="slot_filling",
            rag_chunks=[c.to_dict() for c in chunks],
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
                {
                    "type": "book",
                    "label": f"Book {name} (party of {party}) at {hhmm(alt)}",
                    "name": name,
                    "party": party,
                    "time": hhmm(alt),
                }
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
        if d.kind == "confirmed" and d.booking:
            return (
                f"Confirmed {d.booking.id} for {d.booking.name} (party of {d.booking.party}) "
                f"at {hhmm(d.booking.start)} on table {d.booking.table_id}.\n"
                f"Rule trace: {'; '.join(d.trace)}"
            )
        if d.kind == "moved" and d.booking:
            return (
                f"Moved {d.booking.id} ({d.booking.name}, party of {d.booking.party} at {hhmm(d.booking.start)}) "
                f"to table {d.booking.table_id}.\n"
                f"Rule trace: {'; '.join(d.trace)}"
            )
        if d.kind == "alternatives":
            opts = ", ".join(hhmm(t) for t in d.alternatives) if d.alternatives else "none within ±90 minutes"
            return (
                f"Could not book {d.subject}. No table fits right now; alternative start times offered: {opts}.\n"
                f"Rule trace: {'; '.join(d.trace)}"
            )
        if d.kind == "needs_rebooking":
            opts = ", ".join(hhmm(t) for t in d.alternatives) if d.alternatives else "none within ±90 minutes"
            return (
                f"{d.subject} could not be re-seated and is flagged as NEEDS REBOOKING (staff to call guest). "
                f"Alternative times: {opts}.\n"
                f"Rule trace: {'; '.join(d.trace)}"
            )
        return f"Rejected {d.subject}.\nRule trace: {'; '.join(d.trace)}"

    def _handle_availability_query(self, msg: str, table_id: str | None) -> AgentResponse:
        times = parse_all_times(msg)
        party = parse_party_size(msg)
        chunks = self.rag.get_by_ids(["RESTAURANT", "R4", "R5", "R6"])

        if not times:
            tables_desc = ", ".join(f"{t.id} ({t.seats} seats)" for t in sorted(self.service.avail.tables.values(), key=lambda x: x.id))
            return AgentResponse(
                reply=f"Tables: {tables_desc}. Specify a start time (e.g., 19:00) to check live availability for a 90-minute seating.",
                intent="availability_query",
                rag_chunks=[c.to_dict() for c in chunks],
            )

        start = times[0]
        if start < OPEN or start > LAST_SEATING or start % 15 != 0:
            return AgentResponse(
                reply=f"{hhmm(start)} is not a valid seating start time. Per R2 & R3, seatings run {hhmm(OPEN)}–{hhmm(LAST_SEATING)} on 15-minute slots.",
                intent="availability_query",
                rag_chunks=[c.to_dict() for c in self.rag.get_by_ids(["R2", "R3"])],
            )

        if table_id:
            free, why = self.service.avail.is_free(table_id, start)
            seats = self.service.avail.tables[table_id].seats
            status_txt = "FREE" if free else f"NOT FREE ({why})"
            return AgentResponse(
                reply=f"At {hhmm(start)} (90-min window to {hhmm(start + 90)}), {table_id} ({seats} seats) is {status_txt}.",
                intent="availability_query",
                rag_chunks=[c.to_dict() for c in chunks],
            )

        lines = [f"Live table status for {hhmm(start)}–{hhmm(start + 90)}:"]
        for t in sorted(self.service.avail.tables.values(), key=lambda x: (x.seats, x.id)):
            free, why = self.service.avail.is_free(t.id, start)
            fit_note = ""
            if party is not None and free:
                if t.seats < party:
                    fit_note = " — too small (R4)"
                elif t.seats - party > 2:
                    fit_note = " — blocked for new booking by R5 (>2 empty seats)"
                else:
                    fit_note = " — fits (R4/R5)"
            lines.append(f"• {t.id} ({t.seats} seats): {'FREE' if free else why}{fit_note}")

        return AgentResponse(
            reply="\n".join(lines),
            intent="availability_query",
            rag_chunks=[c.to_dict() for c in chunks],
        )

    def _handle_status_query(self) -> AgentResponse:
        bookings = self.service.avail.bookings
        blocks = self.service.avail.blocks
        chunks = self.rag.get_by_ids(["RESTAURANT", "R8", "R9"])

        parts = []
        if not bookings:
            parts.append("No bookings yet tonight.")
        else:
            parts.append(f"Bookings ({len(bookings)}):")
            for b in bookings:
                parts.append(f"• {b.id} {b.name}, party of {b.party} at {hhmm(b.start)} -> {b.table_id or '-'} [{b.status}]")

        if blocks:
            parts.append(f"\nActive blocks ({len(blocks)}):")
            for blk in blocks:
                parts.append(f"• {blk.table_id} blocked {hhmm(blk.start)}–{hhmm(blk.end)} ({blk.reason})")

        return AgentResponse(
            reply="\n".join(parts),
            intent="status_query",
            rag_chunks=[c.to_dict() for c in chunks],
        )

    def _handle_policy_qa(self, msg: str) -> AgentResponse:
        chunks = self.rag.retrieve(msg, top_k=3, min_score=0.10)
        if not chunks:
            return AgentResponse(
                reply=(
                    "I cannot answer that because it is not covered in RULES.md. "
                    "To avoid hallucinating, I only answer questions grounded in the restaurant's documented booking rules (R1–R10) and live table state."
                ),
                intent="out_of_scope",
                rag_chunks=[],
            )

        citations = "\n".join(f"• [{c.chunk.id}] {c.chunk.text}" for c in chunks)
        draft = f"Based on RULES.md:\n{citations}"
        reply, mode = self._maybe_gemini_phrase(msg, draft, chunks)
        return AgentResponse(
            reply=reply,
            intent="policy_qa",
            rag_chunks=[c.to_dict() for c in chunks],
            mode=mode,
        )

    @staticmethod
    def _extract_block_reason(msg: str) -> str:
        m = re.search(r"\b(?:because(?:\s+of)?|reason|for)\s+(.+)$", msg, re.IGNORECASE)
        if m:
            cleaned = re.sub(r"\b(?:from|to|at)\s+\d{1,2}[:.]?\d{0,2}\s*(?:am|pm)?\b", "", m.group(1), flags=re.IGNORECASE).strip(" .,-")
            if cleaned:
                return cleaned[:60]
        for kw in ("broken leg", "broken", "private party", "private event", "flood", "maintenance", "deep clean"):
            if kw in msg.lower():
                return kw
        return "blocked by staff"
