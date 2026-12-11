from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.core.security import require_roles
from backend.db.database import get_connection
from backend.schemas.models import AvailabilityRequest
from backend.services.event_bus import event_bus
from backend.services.wait_estimator import get_rolling_avg_duration

router = APIRouter(prefix="/api/doctors", tags=["Doctors & Departments"])


@router.get("/departments")
def list_departments():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT d.id, d.name, d.floor_wing, d.is_active,
                   COUNT(doc.id) AS doctor_count
            FROM departments d
            LEFT JOIN doctors doc ON doc.department_id = d.id
            WHERE d.is_active = 1
            GROUP BY d.id
            ORDER BY d.id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


@router.get("")
def list_doctors(
    department_id: int | None = Query(default=None),
    booked_date: str | None = Query(default=None),
):
    target_date = booked_date or date.today().isoformat()

    with get_connection() as conn:
        query = """
            SELECT doc.id, doc.name, doc.room_number, doc.department_id,
                   dept.name AS department_name, dept.floor_wing,
                   doc.opd_start_time, doc.opd_end_time, doc.max_daily_tokens,
                   doc.avg_consult_mins, doc.reported_delay_mins, doc.is_available
            FROM doctors doc
            JOIN departments dept ON dept.id = doc.department_id
            WHERE dept.is_active = 1
        """
        params: list = []
        if department_id is not None:
            query += " AND doc.department_id = ?"
            params.append(department_id)
        query += " ORDER BY dept.id ASC, doc.id ASC"

        rows = conn.execute(query, params).fetchall()
        result = []

        for row in rows:
            doc = dict(row)
            doc_id = doc["id"]

            leave = conn.execute(
                "SELECT reason FROM doctor_leaves WHERE doctor_id = ? AND leave_date = ?",
                (doc_id, target_date),
            ).fetchone()

            stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_booked,
                    SUM(CASE WHEN status = 'waiting' AND care_stage = 'doctor' AND queue_position IS NOT NULL THEN 1 ELSE 0 END) AS active_waiting,
                    SUM(CASE WHEN status IN ('called', 'consulting') AND care_stage = 'doctor' THEN 1 ELSE 0 END) AS in_room
                FROM opd_tokens
                WHERE doctor_id = ? AND booked_date = ? AND status != 'cancelled'
                """,
                (doc_id, target_date),
            ).fetchone()

            rolling_avg = get_rolling_avg_duration(conn, doc_id)
            active_waiting = int(stats["active_waiting"] or 0)
            total_booked = int(stats["total_booked"] or 0)
            in_room = int(stats["in_room"] or 0)

            doc["on_leave"] = leave is not None
            doc["leave_reason"] = leave["reason"] if leave else None
            doc["booked_count"] = total_booked
            doc["remaining_slots"] = max(0, int(doc["max_daily_tokens"]) - total_booked)
            doc["waiting_count"] = active_waiting
            doc["rolling_avg_mins"] = rolling_avg
            doc["est_new_wait_mins"] = int(
                round(((active_waiting + in_room) * rolling_avg) + int(doc["reported_delay_mins"]))
            )
            doc["booked_date"] = target_date
            result.append(doc)

        return result


@router.patch("/{doctor_id}/availability")
def toggle_availability(
    doctor_id: int,
    payload: AvailabilityRequest,
    current_user: dict = Depends(require_roles("doctor", "admin")),
):
    if current_user["role"] == "doctor" and current_user.get("doctor_id") != doctor_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own availability.",
        )

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            doc = conn.execute(
                "SELECT id, name FROM doctors WHERE id = ?", (doctor_id,)
            ).fetchone()
            if not doc:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Doctor not found.")

            conn.execute(
                "UPDATE doctors SET is_available = ? WHERE id = ?",
                (1 if payload.is_available else 0, doctor_id),
            )
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "doctor_availability",
        {"doctor_id": doctor_id, "is_available": payload.is_available},
    )
    return {"doctor_id": doctor_id, "is_available": payload.is_available}