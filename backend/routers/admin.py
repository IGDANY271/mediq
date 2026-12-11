import csv
import io
import sqlite3
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from backend.core.security import hash_password, require_roles
from backend.db.database import get_connection
from backend.schemas.models import (
    DepartmentCreateRequest,
    DoctorCreateRequest,
    DoctorLeaveRequest,
    FacilitySettingsUpdate,
    PriorityRuleUpdateRequest,
    StaffCreateRequest,
)
from backend.services.event_bus import event_bus
from backend.services.priority_engine import get_facility_flags, recalculate_queue

router = APIRouter(prefix="/api/admin", tags=["Admin Command Center"])


@router.get("/settings")
def get_settings(current_user: dict = Depends(require_roles("admin"))):
    with get_connection() as conn:
        return get_facility_flags(conn)


@router.patch("/settings")
def update_settings(
    payload: FacilitySettingsUpdate,
    current_user: dict = Depends(require_roles("admin")),
):
    today_str = date.today().isoformat()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            current = get_facility_flags(conn)
            new_name = payload.facility_name or current["facility_name"]
            new_mode = payload.facility_mode or current["facility_mode"]
            new_kiosk = (
                int(payload.enable_kiosk_checkin)
                if payload.enable_kiosk_checkin is not None
                else int(current["enable_kiosk_checkin"])
            )
            new_routing = (
                int(payload.enable_stage_routing)
                if payload.enable_stage_routing is not None
                else int(current["enable_stage_routing"])
            )
            new_cap = (
                payload.default_daily_cap
                if payload.default_daily_cap is not None
                else int(current["default_daily_cap"])
            )

            conn.execute(
                """
                UPDATE facility_settings
                SET facility_name = ?, facility_mode = ?,
                    enable_kiosk_checkin = ?, enable_stage_routing = ?,
                    default_daily_cap = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
                """,
                (new_name, new_mode, new_kiosk, new_routing, new_cap),
            )

            # Recompute today's queues if kiosk check-in requirement changed
            if new_kiosk != int(current["enable_kiosk_checkin"]):
                doc_ids = [r["id"] for r in conn.execute("SELECT id FROM doctors").fetchall()]
                for did in doc_ids:
                    recalculate_queue(conn, did, today_str, trigger_notifications=False)

            updated = get_facility_flags(conn)
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync("facility_updated", updated)
    return updated


@router.post("/departments", status_code=status.HTTP_201_CREATED)
def create_department(
    payload: DepartmentCreateRequest,
    current_user: dict = Depends(require_roles("admin")),
):
    with get_connection() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO departments (name, floor_wing) VALUES (?, ?)",
                (payload.name.strip(), payload.floor_wing.strip()),
            )
            return {
                "id": cur.lastrowid,
                "name": payload.name.strip(),
                "floor_wing": payload.floor_wing.strip(),
            }
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Department name already exists.") from exc


@router.post("/doctors", status_code=status.HTTP_201_CREATED)
def create_doctor(
    payload: DoctorCreateRequest,
    current_user: dict = Depends(require_roles("admin")),
):
    email = payload.email.strip().lower()
    phone = payload.phone.strip()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            dept = conn.execute(
                "SELECT id FROM departments WHERE id = ?", (payload.department_id,)
            ).fetchone()
            if not dept:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Department not found.")

            u_cur = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, 'doctor')
                """,
                (payload.full_name.strip(), email, phone, hash_password(payload.password)),
            )
            user_id = u_cur.lastrowid

            d_cur = conn.execute(
                """
                INSERT INTO doctors (
                    user_id, department_id, name, room_number,
                    opd_start_time, opd_end_time, max_daily_tokens, avg_consult_mins
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    payload.department_id,
                    payload.full_name.strip(),
                    payload.room_number.strip(),
                    payload.opd_start_time,
                    payload.opd_end_time,
                    payload.max_daily_tokens,
                    payload.avg_consult_mins,
                ),
            )
            doctor_id = d_cur.lastrowid
            conn.execute("COMMIT;")
        except sqlite3.IntegrityError as exc:
            conn.execute("ROLLBACK;")
            raise HTTPException(
                status_code=409, detail="Email or phone already in use."
            ) from exc
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync("doctor_created", {"doctor_id": doctor_id})
    return {"id": doctor_id, "user_id": user_id, "name": payload.full_name.strip(), "email": email}


@router.get("/staff")
def list_staff(current_user: dict = Depends(require_roles("admin"))):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.name, s.staff_role, s.desk_number,
                   u.email, u.phone, u.is_active, dept.name AS department_name
            FROM staff s
            JOIN users u ON u.id = s.user_id
            LEFT JOIN departments dept ON dept.id = s.department_id
            ORDER BY s.id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


@router.post("/staff", status_code=status.HTTP_201_CREATED)
def create_staff(
    payload: StaffCreateRequest,
    current_user: dict = Depends(require_roles("admin")),
):
    email = payload.email.strip().lower()
    phone = payload.phone.strip()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            u_cur = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    payload.full_name.strip(),
                    email,
                    phone,
                    hash_password(payload.password),
                    payload.role,
                ),
            )
            user_id = u_cur.lastrowid

            s_cur = conn.execute(
                """
                INSERT INTO staff (user_id, department_id, name, staff_role, desk_number)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    payload.department_id,
                    payload.full_name.strip(),
                    payload.role,
                    payload.desk_number.strip(),
                ),
            )
            staff_id = s_cur.lastrowid
            conn.execute("COMMIT;")
        except sqlite3.IntegrityError as exc:
            conn.execute("ROLLBACK;")
            raise HTTPException(
                status_code=409, detail="Email or phone already in use."
            ) from exc
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    return {"id": staff_id, "name": payload.full_name.strip(), "role": payload.role, "email": email}


@router.get("/leaves")
def list_doctor_leaves(current_user: dict = Depends(require_roles("admin", "reception"))):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT dl.id, dl.doctor_id, doc.name AS doctor_name,
                   dl.leave_date, dl.reason, dl.created_at
            FROM doctor_leaves dl
            JOIN doctors doc ON doc.id = dl.doctor_id
            ORDER BY dl.leave_date ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


@router.post("/leaves", status_code=status.HTTP_201_CREATED)
def add_doctor_leave(
    payload: DoctorLeaveRequest,
    current_user: dict = Depends(require_roles("admin")),
):
    try:
        date.fromisoformat(payload.leave_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Use YYYY-MM-DD date format.") from exc

    with get_connection() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO doctor_leaves (doctor_id, leave_date, reason, created_by_user_id)
                VALUES (?, ?, ?, ?)
                """,
                (payload.doctor_id, payload.leave_date, payload.reason, current_user["id"]),
            )
            return {
                "id": cur.lastrowid,
                "doctor_id": payload.doctor_id,
                "leave_date": payload.leave_date,
                "reason": payload.reason,
            }
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail="Leave already scheduled for that doctor on this date."
            ) from exc


@router.delete("/leaves/{leave_id}")
def delete_doctor_leave(
    leave_id: int,
    current_user: dict = Depends(require_roles("admin")),
):
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM doctor_leaves WHERE id = ?", (leave_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Leave record not found.")
    return {"deleted": leave_id}


@router.get("/priority-rules")
def list_priority_rules(current_user: dict = Depends(require_roles("admin"))):
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM priority_rules ORDER BY weight DESC"
        ).fetchall()
        return [dict(r) for r in rows]


@router.patch("/priority-rules/{priority_code}")
def update_priority_rule(
    priority_code: str,
    payload: PriorityRuleUpdateRequest,
    current_user: dict = Depends(require_roles("admin")),
):
    today_str = date.today().isoformat()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            rule = conn.execute(
                "SELECT * FROM priority_rules WHERE priority_code = ?", (priority_code,)
            ).fetchone()
            if not rule:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Priority rule not found.")

            weight = payload.weight if payload.weight is not None else rule["weight"]
            cap = (
                payload.max_skips_before_boost
                if payload.max_skips_before_boost is not None
                else rule["max_skips_before_boost"]
            )
            active = int(payload.is_active) if payload.is_active is not None else rule["is_active"]

            conn.execute(
                """
                UPDATE priority_rules
                SET weight = ?, max_skips_before_boost = ?, is_active = ?
                WHERE priority_code = ?
                """,
                (weight, cap, active, priority_code),
            )
            for doc in conn.execute("SELECT id FROM doctors").fetchall():
                recalculate_queue(conn, doc["id"], today_str, trigger_notifications=False)
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync("rules_updated", {"priority_code": priority_code})
    return {"priority_code": priority_code, "weight": weight, "max_skips_before_boost": cap, "is_active": bool(active)}


@router.get("/analytics")
def get_opd_analytics(
    booked_date: str | None = Query(default=None),
    current_user: dict = Depends(require_roles("admin")),
):
    target_date = booked_date or date.today().isoformat()
    with get_connection() as conn:
        summary = conn.execute(
            """
            SELECT
                COUNT(*) AS total_tokens,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status = 'waiting' AND care_stage = 'doctor' THEN 1 ELSE 0 END) AS waiting,
                SUM(CASE WHEN status IN ('called', 'consulting') THEN 1 ELSE 0 END) AS in_consultation,
                SUM(CASE WHEN status = 'on_hold' THEN 1 ELSE 0 END) AS on_hold,
                SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled,
                SUM(CASE WHEN care_stage IN ('lab', 'pharmacy') AND status != 'completed' THEN 1 ELSE 0 END) AS ancillary_handoffs,
                SUM(CASE WHEN status = 'waiting' AND estimated_wait_mins > 30 THEN 1 ELSE 0 END) AS sla_breaches,
                ROUND(AVG(CASE WHEN status = 'waiting' AND queue_position IS NOT NULL THEN estimated_wait_mins END), 1) AS avg_est_wait_mins
            FROM opd_tokens
            WHERE booked_date = ?
            """,
            (target_date,),
        ).fetchone()

        avg_consult = conn.execute(
            """
            SELECT ROUND(AVG(cr.duration_mins), 1) AS avg_actual_consult_mins
            FROM consultation_records cr
            JOIN opd_tokens t ON t.id = cr.token_id
            WHERE t.booked_date = ? AND cr.duration_mins IS NOT NULL
            """,
            (target_date,),
        ).fetchone()

        doctor_stats = conn.execute(
            """
            SELECT doc.id, doc.name, doc.room_number, dept.name AS department_name,
                   doc.max_daily_tokens, doc.reported_delay_mins,
                   COUNT(t.id) AS total_tokens,
                   SUM(CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END) AS completed,
                   SUM(CASE WHEN t.status = 'waiting' AND t.care_stage = 'doctor' THEN 1 ELSE 0 END) AS waiting,
                   ROUND(AVG(cr.duration_mins), 1) AS avg_consult_mins
            FROM doctors doc
            JOIN departments dept ON dept.id = doc.department_id
            LEFT JOIN opd_tokens t ON t.doctor_id = doc.id AND t.booked_date = ? AND t.status != 'cancelled'
            LEFT JOIN consultation_records cr ON cr.token_id = t.id
            GROUP BY doc.id
            ORDER BY doc.id ASC
            """,
            (target_date,),
        ).fetchall()

        peak_hours = conn.execute(
            """
            SELECT STRFTIME('%H:00', created_at) AS hour_slot, COUNT(*) AS token_count
            FROM opd_tokens
            WHERE booked_date = ?
            GROUP BY hour_slot
            ORDER BY hour_slot ASC
            """,
            (target_date,),
        ).fetchall()

        sla_alerts = conn.execute(
            """
            SELECT t.token_number, p.full_name AS patient_name, doc.name AS doctor_name,
                   t.estimated_wait_mins, t.priority_code
            FROM opd_tokens t
            JOIN patients p ON p.id = t.patient_id
            JOIN doctors doc ON doc.id = t.doctor_id
            WHERE t.booked_date = ? AND t.status = 'waiting' AND t.estimated_wait_mins > 30
            ORDER BY t.estimated_wait_mins DESC
            LIMIT 10
            """,
            (target_date,),
        ).fetchall()

        recent_audit = conn.execute(
            """
            SELECT qr.id, t.token_number, doc.name AS doctor_name,
                   qr.previous_status, qr.new_status, qr.note, qr.changed_at
            FROM queue_records qr
            JOIN opd_tokens t ON t.id = qr.token_id
            JOIN doctors doc ON doc.id = qr.doctor_id
            WHERE t.booked_date = ?
            ORDER BY qr.id DESC
            LIMIT 15
            """,
            (target_date,),
        ).fetchall()

        kpis = dict(summary)
        kpis["avg_actual_consult_mins"] = avg_consult["avg_actual_consult_mins"] or 0.0

        return {
            "booked_date": target_date,
            "kpis": kpis,
            "doctor_stats": [dict(d) for d in doctor_stats],
            "peak_hours": [dict(h) for h in peak_hours],
            "sla_alerts": [dict(s) for s in sla_alerts],
            "recent_audit": [dict(a) for a in recent_audit],
        }


@router.get("/export-csv")
def export_opd_csv(
    booked_date: str | None = Query(default=None),
    current_user: dict = Depends(require_roles("admin")),
):
    target_date = booked_date or date.today().isoformat()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.token_number, t.booked_date, p.full_name AS patient_name,
                   p.phone, p.age, t.booking_type, t.priority_code,
                   doc.name AS doctor_name, dept.name AS department_name,
                   t.care_stage, t.status, t.is_checked_in,
                   t.estimated_wait_mins, cr.duration_mins, t.created_at
            FROM opd_tokens t
            JOIN patients p ON p.id = t.patient_id
            JOIN doctors doc ON doc.id = t.doctor_id
            JOIN departments dept ON dept.id = doc.department_id
            LEFT JOIN consultation_records cr ON cr.token_id = t.id
            WHERE t.booked_date = ?
            ORDER BY t.id ASC
            """,
            (target_date,),
        ).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Token Number",
            "Date",
            "Patient Name",
            "Phone",
            "Age",
            "Booking Type",
            "Priority",
            "Doctor",
            "Department",
            "Care Stage",
            "Status",
            "Checked In",
            "Est Wait (mins)",
            "Consult Duration (mins)",
            "Created At",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["token_number"],
                r["booked_date"],
                r["patient_name"],
                r["phone"],
                r["age"],
                r["booking_type"],
                r["priority_code"],
                r["doctor_name"],
                r["department_name"],
                r["care_stage"],
                r["status"],
                "Yes" if r["is_checked_in"] else "No",
                r["estimated_wait_mins"],
                r["duration_mins"] if r["duration_mins"] is not None else "",
                r["created_at"],
            ]
        )

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=mediq_opd_{target_date}.csv"},
    )