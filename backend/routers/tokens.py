import uuid
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, status

from backend.core.security import get_current_user, require_roles
from backend.db.database import get_connection
from backend.schemas.models import CheckInRequest, TokenBookRequest
from backend.services.event_bus import event_bus
from backend.services.priority_engine import get_facility_flags, recalculate_queue

router = APIRouter(prefix="/api/tokens", tags=["Tokens & Check-In"])


def validate_booking_date(raw_date: str | None) -> str:
    today = date.today()
    if not raw_date:
        return today.isoformat()
    try:
        parsed = date.fromisoformat(raw_date)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date format. Use YYYY-MM-DD.",
        ) from exc

    if parsed < today:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot book tokens for a past date.",
        )
    if parsed > today + timedelta(days=7):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Future bookings are allowed up to 7 days in advance.",
        )
    return parsed.isoformat()


def generate_next_token_number(conn, doctor_id: int, booked_date: str) -> str:
    row = conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM opd_tokens
        WHERE doctor_id = ? AND booked_date = ?
        """,
        (doctor_id, booked_date),
    ).fetchone()
    seq = int(row["cnt"]) + 1
    return f"D{doctor_id}-{seq:03d}"


@router.post("/book", status_code=status.HTTP_201_CREATED)
def book_online_token(
    payload: TokenBookRequest,
    current_user: dict = Depends(require_roles("patient")),
):
    patient_id = current_user.get("patient_id")
    if not patient_id:
        raise HTTPException(status_code=400, detail="Patient profile missing.")

    target_date = validate_booking_date(payload.booked_date)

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

            if target_date == date.today().isoformat() and not doc["is_available"]:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Doctor is currently unavailable for today's OPD.",
                )

            leave = conn.execute(
                "SELECT reason FROM doctor_leaves WHERE doctor_id = ? AND leave_date = ?",
                (payload.doctor_id, target_date),
            ).fetchone()
            if leave:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Doctor is on leave on {target_date} ({leave['reason'] or 'Holiday'}).",
                )

            booked_today = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM opd_tokens
                WHERE doctor_id = ? AND booked_date = ? AND status != 'cancelled'
                """,
                (payload.doctor_id, target_date),
            ).fetchone()["cnt"]
            if booked_today >= int(doc["max_daily_tokens"]):
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Daily token limit reached for this doctor on the selected date.",
                )

            duplicate = conn.execute(
                """
                SELECT token_number
                FROM opd_tokens
                WHERE patient_id = ? AND doctor_id = ? AND booked_date = ?
                  AND status IN ('waiting', 'called', 'consulting', 'on_hold')
                LIMIT 1
                """,
                (patient_id, payload.doctor_id, target_date),
            ).fetchone()
            if duplicate:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"You already hold active token {duplicate['token_number']} for this doctor on {target_date}.",
                )

            patient = conn.execute(
                "SELECT is_senior FROM patients WHERE id = ?", (patient_id,)
            ).fetchone()
            priority_code = "senior" if (patient and patient["is_senior"]) else "regular"

            flags = get_facility_flags(conn)
            # In hospital mode with lobby kiosk enabled, online bookings require physical check-in
            is_checked_in = 0 if flags["enable_kiosk_checkin"] else 1

            token_uuid = str(uuid.uuid4())
            token_number = generate_next_token_number(conn, payload.doctor_id, target_date)

            cur = conn.execute(
                """
                INSERT INTO opd_tokens (
                    token_uuid, token_number, patient_id, doctor_id,
                    booked_date, booking_type, priority_code, care_stage,
                    status, is_checked_in
                ) VALUES (?, ?, ?, ?, ?, 'online', ?, 'doctor', 'waiting', ?)
                """,
                (
                    token_uuid,
                    token_number,
                    patient_id,
                    payload.doctor_id,
                    target_date,
                    priority_code,
                    is_checked_in,
                ),
            )
            token_id = cur.lastrowid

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
                    current_user["id"],
                    f"Online booking ({'pending lobby check-in' if not is_checked_in else 'auto checked-in'})",
                ),
            )

            recalculate_queue(conn, payload.doctor_id, target_date)
            created = conn.execute(
                """
                SELECT t.*, doc.name AS doctor_name, doc.room_number,
                       dept.name AS department_name, dept.floor_wing
                FROM opd_tokens t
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
            "action": "booked",
        },
    )
    return dict(created)


@router.get("/my")
def get_my_tokens(current_user: dict = Depends(require_roles("patient"))):
    patient_id = current_user.get("patient_id")
    with get_connection() as conn:
        tokens = conn.execute(
            """
            SELECT t.*, doc.name AS doctor_name, doc.room_number,
                   doc.reported_delay_mins, dept.name AS department_name, dept.floor_wing
            FROM opd_tokens t
            JOIN doctors doc ON doc.id = t.doctor_id
            JOIN departments dept ON dept.id = doc.department_id
            WHERE t.patient_id = ?
            ORDER BY t.booked_date DESC, t.id DESC
            LIMIT 25
            """,
            (patient_id,),
        ).fetchall()

        notifications = conn.execute(
            """
            SELECT id, token_id, message, notification_type, is_read, created_at
            FROM notifications
            WHERE patient_id = ?
            ORDER BY id DESC
            LIMIT 20
            """,
            (patient_id,),
        ).fetchall()

        return {
            "tokens": [dict(t) for t in tokens],
            "notifications": [dict(n) for n in notifications],
        }


@router.post("/notifications/read")
def mark_notifications_read(current_user: dict = Depends(require_roles("patient"))):
    patient_id = current_user.get("patient_id")
    with get_connection() as conn:
        conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE patient_id = ? AND is_read = 0",
            (patient_id,),
        )
    return {"status": "ok"}


@router.get("/track/{token_uuid}")
def track_token_by_uuid(token_uuid: str):
    """Public QR status endpoint (privacy-safe: omits phone & clinical notes)."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT t.id, t.token_uuid, t.token_number, t.booked_date, t.priority_code,
                   t.care_stage, t.status, t.is_checked_in, t.queue_position,
                   t.estimated_wait_mins, t.created_at,
                   doc.name AS doctor_name, doc.room_number, doc.reported_delay_mins,
                   dept.name AS department_name, dept.floor_wing
            FROM opd_tokens t
            JOIN doctors doc ON doc.id = t.doctor_id
            JOIN departments dept ON dept.id = doc.department_id
            WHERE t.token_uuid = ?
            """,
            (token_uuid,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Token not found.")
        return dict(row)


@router.post("/checkin")
def kiosk_or_reception_checkin(payload: CheckInRequest):
    """Checks in an arriving patient by QR token_uuid, token_number, or phone number (today)."""
    if not (payload.token_uuid or payload.token_number or payload.phone):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide token_uuid, token_number, or phone to check in.",
        )

    today_str = date.today().isoformat()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            if payload.token_uuid:
                rows = conn.execute(
                    """
                    SELECT t.*, p.full_name AS patient_name, doc.room_number
                    FROM opd_tokens t
                    JOIN patients p ON p.id = t.patient_id
                    JOIN doctors doc ON doc.id = t.doctor_id
                    WHERE t.token_uuid = ? AND t.booked_date = ? AND t.status = 'waiting'
                    """,
                    (payload.token_uuid.strip(), today_str),
                ).fetchall()
            elif payload.token_number:
                rows = conn.execute(
                    """
                    SELECT t.*, p.full_name AS patient_name, doc.room_number
                    FROM opd_tokens t
                    JOIN patients p ON p.id = t.patient_id
                    JOIN doctors doc ON doc.id = t.doctor_id
                    WHERE UPPER(t.token_number) = UPPER(?) AND t.booked_date = ? AND t.status = 'waiting'
                    """,
                    (payload.token_number.strip(), today_str),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT t.*, p.full_name AS patient_name, doc.room_number
                    FROM opd_tokens t
                    JOIN patients p ON p.id = t.patient_id
                    JOIN doctors doc ON doc.id = t.doctor_id
                    WHERE p.phone = ? AND t.booked_date = ? AND t.status = 'waiting'
                    """,
                    (payload.phone.strip(), today_str),
                ).fetchall()

            if not rows:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=404,
                    detail="No waiting token found for today matching those details.",
                )

            affected_doctors: set[int] = set()
            updated_ids: list[int] = []

            for row in rows:
                if not row["is_checked_in"]:
                    conn.execute(
                        "UPDATE opd_tokens SET is_checked_in = 1 WHERE id = ?",
                        (row["id"],),
                    )
                    conn.execute(
                        """
                        INSERT INTO queue_records (
                            token_id, doctor_id, previous_status, new_status, note
                        ) VALUES (?, ?, 'waiting', 'waiting', 'Lobby kiosk/reception check-in completed')
                        """,
                        (row["id"], row["doctor_id"]),
                    )
                affected_doctors.add(row["doctor_id"])
                updated_ids.append(row["id"])

            for doc_id in affected_doctors:
                recalculate_queue(conn, doc_id, today_str)

            placeholders = ",".join("?" for _ in updated_ids)
            refreshed = conn.execute(
                f"""
                SELECT t.id, t.token_uuid, t.token_number, t.queue_position,
                       t.estimated_wait_mins, t.is_checked_in, t.priority_code,
                       doc.name AS doctor_name, doc.room_number,
                       dept.name AS department_name, dept.floor_wing
                FROM opd_tokens t
                JOIN doctors doc ON doc.id = t.doctor_id
                JOIN departments dept ON dept.id = doc.department_id
                WHERE t.id IN ({placeholders})
                """,
                updated_ids,
            ).fetchall()
            conn.execute("COMMIT;")
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    for doc_id in affected_doctors:
        event_bus.publish_sync(
            "queue_updated",
            {"doctor_id": doc_id, "booked_date": today_str, "action": "checked_in"},
        )

    return {"checked_in_tokens": [dict(r) for r in refreshed]}


@router.post("/{token_id}/cancel")
def cancel_token(
    token_id: int,
    current_user: dict = Depends(get_current_user),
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

            if current_user["role"] == "patient" and tok["patient_id"] != current_user.get("patient_id"):
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=403, detail="You can only cancel your own token.")

            if tok["status"] not in ("waiting", "on_hold"):
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot cancel a token that is already '{tok['status']}'.",
                )

            conn.execute(
                "UPDATE opd_tokens SET status = 'cancelled', queue_position = NULL, estimated_wait_mins = 0 WHERE id = ?",
                (token_id,),
            )
            conn.execute(
                """
                INSERT INTO queue_records (
                    token_id, doctor_id, previous_status, new_status,
                    previous_position, changed_by_user_id, note
                ) VALUES (?, ?, ?, 'cancelled', ?, ?, 'Token cancelled')
                """,
                (
                    token_id,
                    tok["doctor_id"],
                    tok["status"],
                    tok["queue_position"],
                    current_user["id"],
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
            "action": "cancelled",
        },
    )
    return {"status": "cancelled", "token_id": token_id}