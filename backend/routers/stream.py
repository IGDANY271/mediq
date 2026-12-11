import asyncio
from datetime import date
from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from backend.db.database import get_connection
from backend.services.event_bus import event_bus
from backend.services.priority_engine import get_facility_flags

router = APIRouter(tags=["Real-Time SSE & Display"])


@router.get("/api/stream/queue")
async def stream_queue_events(request: Request):
    """Server-Sent Events stream pushing real-time queue mutations to all screens."""
    raw_last_id = request.headers.get("last-event-id")
    last_event_id = int(raw_last_id) if (raw_last_id and raw_last_id.isdigit()) else None

    queue = event_bus.subscribe(last_event_id=last_event_id)

    async def event_generator():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield frame
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            event_bus.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/display")
def get_waiting_room_display(
    department_id: int | None = Query(default=None),
    floor: str | None = Query(default=None),
):
    """Privacy-safe Waiting Room TV Board feed (omits patient names and phone numbers)."""
    today_str = date.today().isoformat()
    with get_connection() as conn:
        facility = get_facility_flags(conn)
        query = """
            SELECT doc.id, doc.name AS doctor_name, doc.room_number,
                   doc.reported_delay_mins, doc.is_available,
                   dept.id AS department_id, dept.name AS department_name, dept.floor_wing
            FROM doctors doc
            JOIN departments dept ON dept.id = doc.department_id
            WHERE dept.is_active = 1
        """
        params: list = []
        if department_id is not None:
            query += " AND dept.id = ?"
            params.append(department_id)
        if floor:
            query += " AND LOWER(dept.floor_wing) LIKE LOWER(?)"
            params.append(f"%{floor.strip()}%")
        query += " ORDER BY dept.id ASC, doc.id ASC"

        doctors = conn.execute(query, params).fetchall()
        boards = []

        for doc in doctors:
            active = conn.execute(
                """
                SELECT token_number, status, priority_code
                FROM opd_tokens
                WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
                  AND status IN ('called', 'consulting')
                ORDER BY id ASC
                LIMIT 1
                """,
                (doc["id"], today_str),
            ).fetchone()

            upcoming = conn.execute(
                """
                SELECT token_number, queue_position, estimated_wait_mins, priority_code
                FROM opd_tokens
                WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
                  AND status = 'waiting' AND queue_position IS NOT NULL
                ORDER BY queue_position ASC
                LIMIT 4
                """,
                (doc["id"], today_str),
            ).fetchall()

            boards.append(
                {
                    "doctor_id": doc["id"],
                    "doctor_name": doc["doctor_name"],
                    "room_number": doc["room_number"],
                    "department_id": doc["department_id"],
                    "department_name": doc["department_name"],
                    "floor_wing": doc["floor_wing"],
                    "reported_delay_mins": doc["reported_delay_mins"],
                    "is_available": bool(doc["is_available"]),
                    "current_token": dict(active) if active else None,
                    "upcoming_tokens": [dict(u) for u in upcoming],
                }
            )

        handoff_rows = conn.execute(
            """
            SELECT token_number, care_stage
            FROM opd_tokens
            WHERE booked_date = ? AND care_stage IN ('lab', 'pharmacy') AND status != 'completed'
            ORDER BY id DESC
            LIMIT 12
            """,
            (today_str,),
        ).fetchall()

        return {
            "booked_date": today_str,
            "facility": facility,
            "boards": boards,
            "ancillary_calls": [dict(h) for h in handoff_rows],
        }