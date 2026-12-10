"""FastAPI web server for the RAG-grounded Restaurant Booking Agent."""
from __future__ import annotations

from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import BookingAgent, serialize_decision
from main import TABLES
from rag import SimpleRulesRAG
from rules import DURATION, LAST_SEATING, OPEN, SLOT, hhmm, to_min
from service import BookingService

STATIC_DIR = Path(__file__).with_name("static")

app = FastAPI(title="TableMind — RAG-Grounded Booking Agent", version="1.0.0")

# Shared in-memory runtime state for the web app
rag_engine = SimpleRulesRAG()
booking_service = BookingService(TABLES)
booking_agent = BookingAgent(booking_service, rag_engine)


class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


class BookRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    party: int = Field(..., ge=1, le=20)
    time: str


class BlockRequest(BaseModel):
    table_id: str
    start: str
    end: str
    reason: str = "staff block"


class RebookRequest(BaseModel):
    booking_id: str
    time: str


class CancelRequest(BaseModel):
    booking_id: str


class DemoRequest(BaseModel):
    include_disruptions: bool = False


def _parse_hhmm_or_400(value: str) -> int:
    try:
        h, m = value.strip().split(":")
        mins = int(h) * 60 + int(m)
        if not (0 <= mins < 24 * 60):
            raise ValueError
        return mins
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid time format '{value}'. Use HH:MM.") from exc


def build_state_payload(inspect_time: str = "19:00") -> dict:
    inspect_min = _parse_hhmm_or_400(inspect_time)
    tables_status = []
    for t in sorted(booking_service.avail.tables.values(), key=lambda x: (x.seats, x.id)):
        free, why = booking_service.avail.is_free(t.id, inspect_min)
        state = "free"
        holder = None
        if not free:
            if why.startswith("blocked"):
                state = "blocked"
            else:
                state = "occupied"
            for bk in booking_service.avail.bookings:
                if (
                    bk.status == "confirmed"
                    and bk.table_id == t.id
                    and inspect_min < bk.start + DURATION
                    and bk.start < inspect_min + DURATION
                ):
                    holder = {
                        "id": bk.id,
                        "name": bk.name,
                        "party": bk.party,
                        "start": hhmm(bk.start),
                        "end": hhmm(bk.start + DURATION),
                    }
                    break
        tables_status.append({
            "id": t.id,
            "seats": t.seats,
            "free": free,
            "state": state,
            "reason": why,
            "holder": holder,
        })

    bookings = [
        {
            "id": b.id,
            "seq": b.seq,
            "name": b.name,
            "party": b.party,
            "start": hhmm(b.start),
            "end": hhmm(b.start + DURATION),
            "table_id": b.table_id,
            "status": b.status,
        }
        for b in booking_service.avail.bookings
    ]

    blocks = [
        {
            "table_id": blk.table_id,
            "start": hhmm(blk.start),
            "end": hhmm(blk.end),
            "reason": blk.reason,
        }
        for blk in booking_service.avail.blocks
    ]

    slots = [hhmm(m) for m in range(OPEN, LAST_SEATING + 1, SLOT)]

    return {
        "inspect_time": hhmm(inspect_min),
        "inspect_window_end": hhmm(inspect_min + DURATION),
        "slots": slots,
        "tables": tables_status,
        "bookings": bookings,
        "blocks": blocks,
        "stats": {
            "total_bookings": len(bookings),
            "confirmed": sum(1 for b in bookings if b["status"] == "confirmed"),
            "needs_rebooking": sum(1 for b in bookings if b["status"] == "needs_rebooking"),
            "active_blocks": len(blocks),
            "indexed_rules": len(rag_engine.chunks),
        },
    }


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/state")
def get_state(time: str = Query(default="19:00")):
    return build_state_payload(time)


@app.post("/api/chat")
def chat(req: ChatRequest):
    resp = booking_agent.handle(req.message, session_id=req.session_id)
    return {
        "agent": resp.to_dict(),
        "state": build_state_payload("19:00"),
    }


@app.post("/api/book")
def book(req: BookRequest):
    start = _parse_hhmm_or_400(req.time)
    decision = booking_service.request(req.name.strip(), req.party, start)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload(req.time),
    }


@app.post("/api/block")
def block(req: BlockRequest):
    if req.table_id not in booking_service.avail.tables:
        raise HTTPException(status_code=404, detail=f"Unknown table '{req.table_id}'.")
    start = _parse_hhmm_or_400(req.start)
    end = _parse_hhmm_or_400(req.end)
    if end <= start:
        raise HTTPException(status_code=400, detail="Block end time must be after start time.")
    decisions = booking_service.block_table(req.table_id, start, end, req.reason.strip() or "blocked")
    return {
        "decisions": [serialize_decision(d) for d in decisions],
        "state": build_state_payload(req.start),
    }


@app.post("/api/rebook")
def rebook(req: RebookRequest):
    start = _parse_hhmm_or_400(req.time)
    decision = booking_service.rebook_existing(req.booking_id, start)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload(req.time),
    }


@app.post("/api/cancel")
def cancel(req: CancelRequest):
    decision = booking_service.cancel_booking(req.booking_id)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload("19:00"),
    }


@app.post("/api/scenario/demo")
def run_demo(req: DemoRequest):
    global booking_service, booking_agent
    booking_service = BookingService(TABLES)
    booking_agent = BookingAgent(booking_service, rag_engine)

    decisions = []
    for name, party, t_str in [
        ("Ana", 2, "19:00"),
        ("Ben", 4, "19:00"),
        ("Cho", 4, "19:00"),
        ("Dev", 6, "19:00"),
        ("Eve", 2, "19:30"),
    ]:
        decisions.append(serialize_decision(booking_service.request(name, party, to_min(t_str))))

    if req.include_disruptions:
        for d in booking_service.block_table("T3", to_min("17:00"), to_min("22:00"), "broken leg"):
            decisions.append(serialize_decision(d))
        for d in booking_service.block_table("T6", to_min("18:30"), to_min("22:00"), "private party"):
            decisions.append(serialize_decision(d))

    return {
        "decisions": decisions,
        "state": build_state_payload("19:00"),
    }


@app.post("/api/reset")
def reset():
    global booking_service, booking_agent
    booking_service = BookingService(TABLES)
    booking_agent = BookingAgent(booking_service, rag_engine)
    return {"state": build_state_payload("19:00")}


@app.get("/api/rules")
def get_rules():
    return {
        "chunks": [
            {
                "id": c.id,
                "section": c.section,
                "title": c.title,
                "text": c.text,
            }
            for c in rag_engine.chunks
        ]
    }


@app.get("/api/rag/search")
def search_rag(q: str = Query(..., min_length=1), top_k: int = Query(default=4, ge=1, le=12)):
    hits = rag_engine.retrieve(q, top_k=top_k, min_score=0.01)
    return {"query": q, "results": [h.to_dict() for h in hits]}


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
