import uuid
from datetime import date, datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.core.security import require_roles
from backend.db.database import get_connection
from backend.routers.tokens import generate_next_token_number, validate_booking_date
from backend.schemas.models import (
    CompleteConsultRequest,
    DelayReportRequest,
    PriorityUpdateRequest,
    WalkInRequest,
)
from backend.services.event_bus import event_bus
from backend.services.notifier import (
    notify_called,
    notify_delay,
    notify_handoff,
    notify_on_hold,
)
from backend.services.priority_engine import (
    decrement_rejoin_offsets,
    get_facility_flags,
    get_rule_caps,
    recalculate_queue,
    update_senior_streak_on_call,
)
from backend.services.wait_estimator import get_rolling_avg_duration

router = APIRouter(prefix="/api/queue", tags=["Queue & Clinical Operations"])


def _issue_walk_in_token(
    payload: WalkInRequest,
    changed_by_user_id: int | None,
    allow_emergency: bool,
) -> dict:
    target_date = validate_booking_date(payload.booked_date)
    phone = payload.phone.strip()
    full_name = payload.full_name.strip()
    is_senior = 1 if payload.age >= 60 else 0

    priority_code = payload.priority_code
    if not allow_emergency and priority_code == "emergency":
        priority_code = "senior" if is_senior else "regular"
    elif priority_code == "regular" and is_senior:
        priority_code = "senior"

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            doc = conn.execute(
                """
                SELECT doc.*, dept.name AS department_name, dept.floor_wing
                FROM doctors doc
                JOIN departments dept ON dept.id = doc.department_id
                WHERE doc.id = ?
                """,
                (payload.doctor_id,),
            ).fetchone()
            if not doc:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Doctor not found.")

            leave = conn.execute(
                "SELECT reason FROM doctor_leaves WHERE doctor_id = ? AND leave_date = ?",
                (payload.doctor_id, target_date),
            ).fetchone()
            if leave:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=400,
                    detail=f"Doctor is on leave on {target_date}.",
                )

            booked_count = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM opd_tokens
                WHERE doctor_id = ? AND booked_date = ? AND status != 'cancelled'
                """,
                (payload.doctor_id, target_date),
            ).fetchone()["cnt"]
            if priority_code != "emergency" and booked_count >= int(doc["max_daily_tokens"]):
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=400,
                    detail="Daily token capacity reached (only staff emergencies can override).",
                )

            patient = conn.execute(
                "SELECT id FROM patients WHERE phone = ? ORDER BY id ASC LIMIT 1",
                (phone,),
            ).fetchone()
            if patient:
                patient_id = patient["id"]
                conn.execute(
                    "UPDATE patients SET full_name = ?, age = ?, gender = ?, is_senior = ? WHERE id = ?",
                    (full_name, payload.age, payload.gender.strip(), is_senior, patient_id),
                )
            else:
                p_cur = conn.execute(
                    """
                    INSERT INTO patients (user_id, full_name, phone, age, gender, is_senior)
                    VALUES (NULL, ?, ?, ?, ?, ?)
                    """,
                    (full_name, phone, payload.age, payload.gender.strip(), is_senior),
                )
                patient_id = p_cur.lastrowid

            token_uuid = str(uuid.uuid4())
            token_number = generate_next_token_number(conn, payload.doctor_id, target_date)

            t_cur = conn.execute(
                """
                INSERT INTO opd_tokens (
                    token_uuid, token_number, patient_id, doctor_id,
                    booked_date, booking_type, priority_code, care_stage,
                    status, is_checked_in
                ) VALUES (?, ?, ?, ?, ?, 'walk_in', ?, 'doctor', 'waiting', 1)
                """,
                (
                    token_uuid,
                    token_number,
                    patient_id,
                    payload.doctor_id,
                    target_date,
                    priority_code,
                ),
            )
            token_id = t_cur.lastrowid

            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, NULL, 'waiting', ?, ?)
                """,
                (
                    token_id,
                    payload.doctor_id,
                    changed_by_user_id,
                    f"Walk-in registration ({priority_code})",
                ),
            )

            recalculate_queue(conn, payload.doctor_id, target_date)
            created = conn.execute(
                """
                SELECT t.*, p.full_name AS patient_name, p.phone AS patient_phone, p.age,
                       doc.name AS doctor_name, doc.room_number,
                       dept.name AS department_name, dept.floor_wing
                FROM opd_tokens t
                JOIN patients p ON p.id = t.patient_id
                JOIN doctors doc ON doc.id = t.doctor_id
                JOIN departments dept ON dept.id = doc.department_id
                WHERE t.id = ?
                """,
                (token_id,),
            ).fetchone()
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": payload.doctor_id,
            "booked_date": target_date,
            "token_number": token_number,
            "action": "walk_in",
            "priority": priority_code,
        },
    )
    return dict(created)


@router.post("/walk-in", status_code=status.HTTP_201_CREATED)
def register_walk_in_staff(
    payload: WalkInRequest,
    current_user: dict = Depends(require_roles("reception", "admin")),
):
    """Reception/Admin walk-in intake with emergency escalation support."""
    return _issue_walk_in_token(payload, current_user["id"], allow_emergency=True)


@router.post("/kiosk-walk-in", status_code=status.HTTP_201_CREATED)
def register_walk_in_kiosk(payload: WalkInRequest):
    """Public self-service lobby kiosk walk-in slip (cannot self-assign emergency)."""
    return _issue_walk_in_token(payload, None, allow_emergency=False)


@router.get("/doctor/{doctor_id}")
def get_doctor_queue(
    doctor_id: int,
    booked_date: str | None = Query(default=None),
    current_user: dict = Depends(require_roles("doctor", "reception", "admin")),
):
    if current_user["role"] == "doctor" and current_user.get("doctor_id") != doctor_id:
        raise HTTPException(status_code=403, detail="Access restricted to your own queue.")

    target_date = booked_date or date.today().isoformat()

    with get_connection() as conn:
        doc = conn.execute(
            """
            SELECT doc.*, dept.name AS department_name, dept.floor_wing
            FROM doctors doc
            JOIN departments dept ON dept.id = doc.department_id
            WHERE doc.id = ?
            """,
            (doctor_id,),
        ).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Doctor not found.")

        rows = conn.execute(
            """
            SELECT t.*, p.full_name AS patient_name, p.phone AS patient_phone,
                   p.age, p.gender, p.is_senior,
                   cr.started_at, cr.completed_at, cr.duration_mins
            FROM opd_tokens t
            JOIN patients p ON p.id = t.patient_id
            LEFT JOIN consultation_records cr ON cr.token_id = t.id
            WHERE t.doctor_id = ? AND t.booked_date = ?
            ORDER BY
                CASE WHEN t.queue_position IS NULL THEN 9999 ELSE t.queue_position END ASC,
                t.id ASC
            """,
            (doctor_id, target_date),
        ).fetchall()

        tokens = [dict(r) for r in rows]
        active = next(
            (t for t in tokens if t["care_stage"] == "doctor" and t["status"] in ("called", "consulting")),
            None,
        )
        waiting = [
            t for t in tokens
            if t["care_stage"] == "doctor" and t["status"] == "waiting" and t["queue_position"] is not None
        ]
        pending_checkin = [
            t for t in tokens
            if t["care_stage"] == "doctor" and t["status"] == "waiting" and t["queue_position"] is None
        ]
        on_hold = [t for t in tokens if t["status"] == "on_hold"]
        handoffs = [t for t in tokens if t["care_stage"] in ("lab", "pharmacy") and t["status"] != "completed"]
        completed_count = sum(1 for t in tokens if t["status"] == "completed")

        doc_dict = dict(doc)
        doc_dict["rolling_avg_mins"] = get_rolling_avg_duration(conn, doctor_id)

        return {
            "doctor": doc_dict,
            "booked_date": target_date,
            "facility": get_facility_flags(conn),
            "active_token": active,
            "waiting_queue": waiting,
            "pending_checkin": pending_checkin,
            "on_hold": on_hold,
            "handoffs": handoffs,
            "completed_count": completed_count,
        }


@router.get("/overview")
def get_reception_overview(
    booked_date: str | None = Query(default=None),
    current_user: dict = Depends(require_roles("reception", "admin")),
):
    target_date = booked_date or date.today().isoformat()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.*, p.full_name AS patient_name, p.phone AS patient_phone, p.age,
                   doc.name AS doctor_name, doc.room_number,
                   dept.name AS department_name, dept.floor_wing
            FROM opd_tokens t
            JOIN patients p ON p.id = t.patient_id
            JOIN doctors doc ON doc.id = t.doctor_id
            JOIN departments dept ON dept.id = doc.department_id
            WHERE t.booked_date = ?
            ORDER BY
                CASE t.status
                    WHEN 'consulting' THEN 1
                    WHEN 'called' THEN 2
                    WHEN 'waiting' THEN 3
                    WHEN 'on_hold' THEN 4
                    ELSE 5
                END,
                COALESCE(t.queue_position, 9999) ASC,
                t.id DESC
            """,
            (target_date,),
        ).fetchall()
        tokens = [dict(r) for r in rows]
        return {
            "booked_date": target_date,
            "facility": get_facility_flags(conn),
            "tokens": tokens,
            "on_hold": [t for t in tokens if t["status"] == "on_hold"],
            "pending_checkin": [
                t for t in tokens if t["status"] == "waiting" and not t["is_checked_in"]
            ],
            "handoffs": [
                t for t in tokens if t["care_stage"] in ("lab", "pharmacy") and t["status"] != "completed"
            ],
        }


@router.post("/doctor/{doctor_id}/call-next")
def call_next_patient(
    doctor_id: int,
    booked_date: str | None = Query(default=None),
    current_user: dict = Depends(require_roles("doctor", "admin")),
):
    if current_user["role"] == "doctor" and current_user.get("doctor_id") != doctor_id:
        raise HTTPException(status_code=403, detail="You can only call patients for your own room.")

    target_date = booked_date or date.today().isoformat()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            doc = conn.execute(
                "SELECT id, name, room_number FROM doctors WHERE id = ?", (doctor_id,)
            ).fetchone()
            if not doc:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Doctor not found.")

            active = conn.execute(
                """
                SELECT token_number, status FROM opd_tokens
                WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
                  AND status IN ('called', 'consulting')
                LIMIT 1
                """,
                (doctor_id, target_date),
            ).fetchone()
            if active:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=409,
                    detail=f"Token {active['token_number']} is currently '{active['status']}'. Complete or mark no-show first.",
                )

            recalculate_queue(conn, doctor_id, target_date, trigger_notifications=False)

            nxt = conn.execute(
                """
                SELECT t.*, p.full_name AS patient_name
                FROM opd_tokens t
                JOIN patients p ON p.id = t.patient_id
                WHERE t.doctor_id = ? AND t.booked_date = ? AND t.care_stage = 'doctor'
                  AND t.status = 'waiting' AND t.queue_position IS NOT NULL
                ORDER BY t.queue_position ASC
                LIMIT 1
                """,
                (doctor_id, target_date),
            ).fetchone()

            if not nxt:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=404,
                    detail="No checked-in waiting patients in queue.",
                )

            conn.execute(
                """
                UPDATE opd_tokens
                SET status = 'called', queue_position = NULL, estimated_wait_mins = 0, skip_offset = 0
                WHERE id = ?
                """,
                (nxt["id"],),
            )
            update_senior_streak_on_call(conn, doctor_id, nxt["priority_code"])
            decrement_rejoin_offsets(conn, doctor_id, target_date)

            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    previous_position, new_position, changed_by_user_id, note
                ) VALUES (?, ?, 'waiting', 'called', ?, NULL, ?, 'Called to consultation room')
                """,
                (nxt["id"], doctor_id, nxt["queue_position"], current_user["id"]),
            )

            notify_called(
                conn, nxt["id"], nxt["patient_id"], nxt["token_number"], doc["room_number"]
            )
            recalculate_queue(conn, doctor_id, target_date)
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "token_called",
        {
            "doctor_id": doctor_id,
            "booked_date": target_date,
            "token_number": nxt["token_number"],
            "room_number": doc["room_number"],
            "doctor_name": doc["name"],
        },
    )
    return {
        "called_token": {
            "id": nxt["id"],
            "token_number": nxt["token_number"],
            "patient_name": nxt["patient_name"],
            "priority_code": nxt["priority_code"],
            "room_number": doc["room_number"],
        }
    }


@router.post("/token/{token_id}/start")
def start_consultation(
    token_id: int,
    current_user: dict = Depends(require_roles("doctor", "admin")),
):
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            tok = conn.execute(
                "SELECT * FROM opd_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if not tok:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Token not found.")

            if current_user["role"] == "doctor" and current_user.get("doctor_id") != tok["doctor_id"]:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=403, detail="Unauthorized doctor.")

            if tok["status"] != "called":
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=400,
                    detail=f"Token must be 'called' before starting consultation (current: {tok['status']}).",
                )

            conn.execute(
                "UPDATE opd_tokens SET status = 'consulting' WHERE id = ?",
                (token_id,),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO consultation_records (
                    token_id, doctor_id, patient_id, started_at, handoff_stage
                ) VALUES (?, ?, ?, ?, 'completed')
                """,
                (token_id, tok["doctor_id"], tok["patient_id"], now_iso),
            )
            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, 'called', 'consulting', ?, 'Consultation started')
                """,
                (token_id, tok["doctor_id"], current_user["id"]),
            )
            recalculate_queue(conn, tok["doctor_id"], tok["booked_date"], trigger_notifications=False)
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": tok["doctor_id"],
            "booked_date": tok["booked_date"],
            "token_number": tok["token_number"],
            "action": "consulting",
        },
    )
    return {"status": "consulting", "token_id": token_id, "started_at": now_iso}


@router.post("/token/{token_id}/complete")
def complete_consultation(
    token_id: int,
    payload: CompleteConsultRequest,
    current_user: dict = Depends(require_roles("doctor", "admin")),
):
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            tok = conn.execute(
                "SELECT * FROM opd_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if not tok:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Token not found.")

            if current_user["role"] == "doctor" and current_user.get("doctor_id") != tok["doctor_id"]:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=403, detail="Unauthorized doctor.")

            if tok["status"] not in ("consulting", "called"):
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=400,
                    detail="Only active (called/consulting) tokens can be completed.",
                )

            flags = get_facility_flags(conn)
            target_stage = payload.handoff_stage
            if target_stage in ("lab", "pharmacy") and not flags["enable_stage_routing"]:
                target_stage = "completed"

            cr = conn.execute(
                "SELECT started_at FROM consultation_records WHERE token_id = ?",
                (token_id,),
            ).fetchone()
            if cr and cr["started_at"]:
                started_dt = datetime.fromisoformat(cr["started_at"])
                if started_dt.tzinfo is None:
                    started_dt = started_dt.replace(tzinfo=timezone.utc)
                duration_mins = round(max(1.0, (now_dt - started_dt).total_seconds() / 60.0), 1)
                conn.execute(
                    """
                    UPDATE consultation_records
                    SET completed_at = ?, duration_mins = ?, handoff_stage = ?, notes = ?
                    WHERE token_id = ?
                    """,
                    (now_iso, duration_mins, target_stage, payload.notes, token_id),
                )
            else:
                doc_avg = conn.execute(
                    "SELECT avg_consult_mins FROM doctors WHERE id = ?", (tok["doctor_id"],)
                ).fetchone()["avg_consult_mins"]
                duration_mins = round(float(doc_avg), 1)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO consultation_records (
                        token_id, doctor_id, patient_id, started_at, completed_at,
                        duration_mins, handoff_stage, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        token_id,
                        tok["doctor_id"],
                        tok["patient_id"],
                        now_iso,
                        now_iso,
                        duration_mins,
                        target_stage,
                        payload.notes,
                    ),
                )

            if target_stage in ("lab", "pharmacy"):
                new_status = "waiting"
                conn.execute(
                    """
                    UPDATE opd_tokens
                    SET care_stage = ?, status = 'waiting', queue_position = NULL, estimated_wait_mins = 0
                    WHERE id = ?
                    """,
                    (target_stage, token_id),
                )
                notify_handoff(conn, token_id, tok["patient_id"], tok["token_number"], target_stage)
                note_text = f"Doctor consult done ({duration_mins}m) -> Routed to {target_stage}"
            else:
                new_status = "completed"
                conn.execute(
                    """
                    UPDATE opd_tokens
                    SET care_stage = 'completed', status = 'completed', queue_position = NULL, estimated_wait_mins = 0
                    WHERE id = ?
                    """,
                    (token_id,),
                )
                note_text = f"Consultation completed ({duration_mins}m)"

            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    token_id,
                    tok["doctor_id"],
                    tok["status"],
                    new_status,
                    current_user["id"],
                    note_text,
                ),
            )

            recalculate_queue(conn, tok["doctor_id"], tok["booked_date"])
            rolling_avg = get_rolling_avg_duration(conn, tok["doctor_id"])
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": tok["doctor_id"],
            "booked_date": tok["booked_date"],
            "token_number": tok["token_number"],
            "action": f"completed_{target_stage}",
        },
    )
    return {
        "token_id": token_id,
        "care_stage": target_stage,
        "status": new_status,
        "duration_mins": duration_mins,
        "rolling_avg_mins": rolling_avg,
    }


@router.post("/token/{token_id}/complete-stage")
def complete_ancillary_stage(
    token_id: int,
    next_stage: str = Query(default="completed", pattern="^(pharmacy|completed)$"),
    current_user: dict = Depends(require_roles("reception", "doctor", "admin")),
):
    """Closes a Lab or Pharmacy routed token (or advances Lab -> Pharmacy)."""
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            tok = conn.execute(
                "SELECT * FROM opd_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if not tok:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Token not found.")
            if tok["care_stage"] not in ("lab", "pharmacy"):
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=400, detail="Token is not in Lab or Pharmacy stage.")

            new_status = "completed" if next_stage == "completed" else "waiting"
            conn.execute(
                "UPDATE opd_tokens SET care_stage = ?, status = ? WHERE id = ?",
                (next_stage, new_status, token_id),
            )
            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    token_id,
                    tok["doctor_id"],
                    tok["status"],
                    new_status,
                    current_user["id"],
                    f"Ancillary stage {tok['care_stage']} -> {next_stage}",
                ),
            )
            if next_stage == "pharmacy":
                notify_handoff(conn, token_id, tok["patient_id"], tok["token_number"], "pharmacy")
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": tok["doctor_id"],
            "booked_date": tok["booked_date"],
            "token_number": tok["token_number"],
            "action": f"stage_{next_stage}",
        },
    )
    return {"token_id": token_id, "care_stage": next_stage, "status": new_status}


@router.post("/token/{token_id}/no-show")
def mark_no_show(
    token_id: int,
    current_user: dict = Depends(require_roles("doctor", "reception", "admin")),
):
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            tok = conn.execute(
                "SELECT * FROM opd_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if not tok:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Token not found.")
            if tok["status"] != "called":
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=400, detail="Only 'called' tokens can be marked no-show.")

            conn.execute(
                """
                UPDATE opd_tokens
                SET status = 'on_hold', hold_count = hold_count + 1,
                    queue_position = NULL, estimated_wait_mins = 0
                WHERE id = ?
                """,
                (token_id,),
            )
            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, 'called', 'on_hold', ?, 'Marked no-show (placed on hold)')
                """,
                (token_id, tok["doctor_id"], current_user["id"]),
            )
            notify_on_hold(conn, token_id, tok["patient_id"], tok["token_number"])
            recalculate_queue(conn, tok["doctor_id"], tok["booked_date"])
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": tok["doctor_id"],
            "booked_date": tok["booked_date"],
            "token_number": tok["token_number"],
            "action": "on_hold",
        },
    )
    return {"token_id": token_id, "status": "on_hold"}


@router.post("/token/{token_id}/rejoin")
def rejoin_on_hold_patient(
    token_id: int,
    current_user: dict = Depends(require_roles("reception", "admin")),
):
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            tok = conn.execute(
                "SELECT * FROM opd_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if not tok:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Token not found.")
            if tok["status"] != "on_hold":
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=400, detail="Only 'on_hold' tokens can rejoin.")

            _, rejoin_offset = get_rule_caps(conn)
            conn.execute(
                """
                UPDATE opd_tokens
                SET status = 'waiting', is_checked_in = 1, skip_offset = ?
                WHERE id = ?
                """,
                (rejoin_offset, token_id),
            )
            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, 'on_hold', 'waiting', ?, ?)
                """,
                (
                    token_id,
                    tok["doctor_id"],
                    current_user["id"],
                    f"Rejoined queue at offset {rejoin_offset}",
                ),
            )
            recalculate_queue(conn, tok["doctor_id"], tok["booked_date"])
            updated = conn.execute(
                "SELECT queue_position, estimated_wait_mins FROM opd_tokens WHERE id = ?",
                (token_id,),
            ).fetchone()
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": tok["doctor_id"],
            "booked_date": tok["booked_date"],
            "token_number": tok["token_number"],
            "action": "rejoined",
        },
    )
    return {
        "token_id": token_id,
        "status": "waiting",
        "queue_position": updated["queue_position"],
        "estimated_wait_mins": updated["estimated_wait_mins"],
    }


@router.patch("/token/{token_id}/priority")
def update_token_priority(
    token_id: int,
    payload: PriorityUpdateRequest,
    current_user: dict = Depends(require_roles("reception", "admin")),
):
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            tok = conn.execute(
                "SELECT * FROM opd_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if not tok:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail="Token not found.")
            if tok["status"] != "waiting":
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=400, detail="Can only change priority of waiting tokens.")

            conn.execute(
                "UPDATE opd_tokens SET priority_code = ?, is_checked_in = 1 WHERE id = ?",
                (payload.priority_code, token_id),
            )
            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    changed_by_user_id, note
                ) VALUES (?, ?, 'waiting', 'waiting', ?, ?)
                """,
                (
                    token_id,
                    tok["doctor_id"],
                    current_user["id"],
                    f"Priority changed: {tok['priority_code']} -> {payload.priority_code}",
                ),
            )
            recalculate_queue(conn, tok["doctor_id"], tok["booked_date"])
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "queue_updated",
        {
            "doctor_id": tok["doctor_id"],
            "booked_date": tok["booked_date"],
            "token_number": tok["token_number"],
            "action": "priority_changed",
            "priority": payload.priority_code,
        },
    )
    return {"token_id": token_id, "priority_code": payload.priority_code}


@router.post("/doctor/{doctor_id}/delay")
def report_doctor_delay(
    doctor_id: int,
    payload: DelayReportRequest,
    current_user: dict = Depends(require_roles("doctor", "admin")),
):
    if current_user["role"] == "doctor" and current_user.get("doctor_id") != doctor_id:
        raise HTTPException(status_code=403, detail="You can only report delay for your own room.")

    today_str = date.today().isoformat()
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
                "UPDATE doctors SET reported_delay_mins = ? WHERE id = ?",
                (payload.delay_mins, doctor_id),
            )
            recalculate_queue(conn, doctor_id, today_str, trigger_notifications=False)
            notify_delay(conn, doctor_id, today_str, payload.delay_mins, doc["name"])
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    event_bus.publish_sync(
        "delay_reported",
        {"doctor_id": doctor_id, "delay_mins": payload.delay_mins},
    )
    return {"doctor_id": doctor_id, "reported_delay_mins": payload.delay_mins}