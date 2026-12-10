"""FastAPI web server for the RAG-grounded Restaurant Booking Agent."""
from __future__ import annotations

from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import BookingAgent, serialize_decision
from main import ADJACENT, TABLES
from rag import SimpleRulesRAG
from rules import DURATION, MAX_PARTY, hhmm, seating_slots, to_min
from service import BookingService

STATIC_DIR = Path(__file__).with_name("static")

app = FastAPI(title="TableMind — RAG-Grounded Booking Agent", version="1.0.0")

# Shared in-memory runtime state for the web app
rag_engine = SimpleRulesRAG()
booking_service = BookingService(TABLES, ADJACENT)
booking_agent = BookingAgent(booking_service, rag_engine)

DEFAULT_VIEW = "19:00"


class ViewRequest(BaseModel):
    # The time the floor plan is being inspected at. Every response returns the
    # floor at this time so the 3D view never jumps away from the selected slot.
    view_time: str = DEFAULT_VIEW


class ChatRequest(ViewRequest):
    message: str
    session_id: str = "default"


class BookRequest(ViewRequest):
    name: str = Field(..., min_length=1, max_length=40)
    party: int = Field(..., ge=1, le=MAX_PARTY)
    time: str


class BlockRequest(ViewRequest):
    table_id: str
    start: str
    end: str
    reason: str = "staff block"


class UnblockRequest(ViewRequest):
    table_id: str
    block_id: str | None = None


class RebookRequest(ViewRequest):
    booking_id: str
    time: str


class PartyRequest(ViewRequest):
    booking_id: str
    party: int = Field(..., ge=1, le=MAX_PARTY)


class CancelRequest(ViewRequest):
    booking_id: str


class DemoRequest(ViewRequest):
    include_disruptions: bool = False


def _new_runtime() -> None:
    global booking_service, booking_agent
    booking_service = BookingService(TABLES, ADJACENT)
    booking_agent = BookingAgent(booking_service, rag_engine)


def _parse_hhmm_or_400(value: str) -> int:
    try:
        h, m = value.strip().split(":")
        mins = int(h) * 60 + int(m)
        if not (0 <= mins < 24 * 60):
            raise ValueError
        return mins
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid time format '{value}'. Use HH:MM.") from exc


def build_state_payload(inspect_time: str = DEFAULT_VIEW) -> dict:
    inspect_min = _parse_hhmm_or_400(inspect_time)
    avail = booking_service.avail
    tables_status = []
    for t in sorted(avail.tables.values(), key=lambda x: (x.seats, x.id)):
        free, why = avail.is_free(t.id, inspect_min)
        state = "free" if free else ("blocked" if why.startswith("blocked") else "occupied")
        holder = None
        bk = avail.holder(t.id, inspect_min)
        if bk is not None:
            holder = {
                "id": bk.id,
                "name": bk.name,
                "party": bk.party,
                "start": hhmm(bk.start),
                "end": hhmm(bk.start + DURATION),
                "tables": list(bk.table_ids),   # >1 when tables are combined (R11)
            }
        tables_status.append({
            "id": t.id,
            "seats": t.seats,
            "free": free,
            "state": state,
            "reason": why,
            "holder": holder,
            # Every block on this table tonight, even ones outside the inspected
            # window, so staff can always see and remove them.
            "blocks": [
                {"id": b.id, "start": hhmm(b.start), "end": hhmm(b.end), "reason": b.reason}
                for b in avail.blocks_for(t.id)
            ],
            "free_starts": [hhmm(m) for m in avail.free_starts(t.id)],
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
            "table_ids": list(b.table_ids),
            "status": b.status,
        }
        for b in sorted(booking_service.avail.bookings, key=lambda b: (b.start, b.seq))
    ]

    blocks = [
        {
            "id": blk.id,
            "table_id": blk.table_id,
            "start": hhmm(blk.start),
            "end": hhmm(blk.end),
            "reason": blk.reason,
        }
        for blk in sorted(booking_service.avail.blocks, key=lambda b: (b.start, b.table_id))
    ]

    slots = [hhmm(m) for m in seating_slots()]

    return {
        "inspect_time": hhmm(inspect_min),
        "inspect_window_end": hhmm(inspect_min + DURATION),
        "slots": slots,
        "max_party": MAX_PARTY,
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
def get_state(time: str = Query(default=DEFAULT_VIEW)):
    return build_state_payload(time)


@app.post("/api/chat")
def chat(req: ChatRequest):
    resp = booking_agent.handle(req.message, session_id=req.session_id)
    return {
        "agent": resp.to_dict(),
        "state": build_state_payload(req.view_time),
    }


@app.post("/api/book")
def book(req: BookRequest):
    start = _parse_hhmm_or_400(req.time)
    decision = booking_service.request(req.name.strip(), req.party, start)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload(req.view_time),
    }


def _table_or_404(table_id: str) -> str:
    tid = table_id.strip().upper()
    if tid not in booking_service.avail.tables:
        raise HTTPException(status_code=404, detail=f"Unknown table '{table_id}'.")
    return tid


@app.post("/api/block")
def block(req: BlockRequest):
    table_id = _table_or_404(req.table_id)
    start = _parse_hhmm_or_400(req.start)
    end = _parse_hhmm_or_400(req.end)
    if end <= start:
        raise HTTPException(status_code=400, detail="Block end time must be after start time.")
    decisions = booking_service.block_table(table_id, start, end, req.reason.strip() or "blocked")
    return {
        "decisions": [serialize_decision(d) for d in decisions],
        "state": build_state_payload(req.view_time),
    }


@app.post("/api/unblock")
def unblock(req: UnblockRequest):
    table_id = _table_or_404(req.table_id)
    removed, decisions = booking_service.unblock_table(table_id, req.block_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"{table_id} has no matching block.")
    return {
        "removed": [{"id": b.id, "table_id": b.table_id, "start": hhmm(b.start), "end": hhmm(b.end),
                     "reason": b.reason} for b in removed],
        "decisions": [serialize_decision(d) for d in decisions],
        "state": build_state_payload(req.view_time),
    }


@app.post("/api/rebook")
def rebook(req: RebookRequest):
    start = _parse_hhmm_or_400(req.time)
    decision = booking_service.rebook_existing(req.booking_id, start)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload(req.view_time),
    }


@app.post("/api/party")
def change_party(req: PartyRequest):
    decision = booking_service.change_party(req.booking_id, req.party)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload(req.view_time),
    }


@app.post("/api/cancel")
def cancel(req: CancelRequest):
    decision = booking_service.cancel_booking(req.booking_id)
    return {
        "decision": serialize_decision(decision),
        "state": build_state_payload(req.view_time),
    }


@app.get("/api/availability")
def availability(party: int = Query(..., ge=1, le=MAX_PARTY)):
    from allocator import available_times
    return {
        "party": party,
        "times": [{"time": hhmm(t), "tables": [x.id for x in tables]}
                  for t, tables in available_times(booking_service.avail, party)],
    }


@app.post("/api/scenario/demo")
def run_demo(req: DemoRequest):
    _new_runtime()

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
        "state": build_state_payload(req.view_time),
    }


@app.post("/api/reset")
def reset(req: ViewRequest | None = None):
    _new_runtime()
    return {"state": build_state_payload(req.view_time if req else DEFAULT_VIEW)}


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
