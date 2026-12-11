import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status

from backend.auth import require_roles
from backend.database import get_connection
from backend.models import TokenBookRequest, TokenOut

router = APIRouter(prefix="/api/tokens", tags=["OPD Tokens"])


def _fetch_token_detail(conn, token_id: int) -> dict:
    row = conn.execute(
        """
        SELECT
            t.id, t.token_uuid, t.token_number,
            t.patient_id, p.full_name AS patient_name,
            t.doctor_id, d.name AS doctor_name, d.department, d.room_number,
            t.booking_type, t.priority_code, t.status,
            t.queue_position, t.estimated_wait_mins, t.booked_date, t.created_at
        FROM opd_tokens t
        JOIN patients p ON t.patient_id = p.id
        JOIN doctors d ON t.doctor_id = d.id
        WHERE t.id = ?
        """,
        (token_id,),
    ).fetchone()
    return dict(row)


@router.post("/book", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def book_digital_token(
    payload: TokenBookRequest,
    current_user: dict = Depends(require_roles("patient")),
):
    with get_connection() as conn:
        # 1. Verify patient profile
        patient = conn.execute(
            "SELECT id, full_name, is_senior FROM patients WHERE user_id = ?",
            (current_user["id"],),
        ).fetchone()
        if not patient:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Patient profile not found for this account.",
            )

        # 2. Verify doctor exists and is available
        doctor = conn.execute(
            "SELECT id, name, department, room_number, avg_consult_mins, reported_delay_mins, is_available FROM doctors WHERE id = ?",
            (payload.doctor_id,),
        ).fetchone()
        if not doctor:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doctor not found.")
        if not doctor["is_available"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected doctor is currently unavailable.",
            )

        # 3. Prevent duplicate active token for the same doctor today
        duplicate = conn.execute(
            """
            SELECT token_number FROM opd_tokens
            WHERE patient_id = ? AND doctor_id = ?
              AND booked_date = DATE('now', 'localtime')
              AND status IN ('waiting', 'called', 'consulting')
            """,
            (patient["id"], doctor["id"]),
        ).fetchone()
        if duplicate:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"You already have an active token ({duplicate['token_number']}) for this doctor today.",
            )

        # 4. Atomic token sequence & priority calculation
        conn.execute("BEGIN IMMEDIATE")
        total_today = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM opd_tokens
            WHERE doctor_id = ? AND booked_date = DATE('now', 'localtime')
            """,
            (doctor["id"],),
        ).fetchone()["cnt"]

        seq_num = total_today + 1
        token_number = f"D{doctor['id']}-{seq_num:03d}"
        token_uuid = str(uuid.uuid4())
        priority_code = "senior" if patient["is_senior"] else "regular"

        ahead_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM opd_tokens
            WHERE doctor_id = ? AND booked_date = DATE('now', 'localtime')
              AND status IN ('waiting', 'called', 'consulting')
            """,
            (doctor["id"],),
        ).fetchone()["cnt"]

        queue_position = ahead_count + 1
        estimated_wait = round(ahead_count * doctor["avg_consult_mins"] + doctor["reported_delay_mins"])

        cursor = conn.execute(
            """
            INSERT INTO opd_tokens (
                token_uuid, token_number, patient_id, doctor_id,
                booking_type, priority_code, status, queue_position, estimated_wait_mins
            )
            VALUES (?, ?, ?, ?, 'online', ?, 'waiting', ?, ?)
            """,
            (
                token_uuid,
                token_number,
                patient["id"],
                doctor["id"],
                priority_code,
                queue_position,
                estimated_wait,
            ),
        )
        token_id = cursor.lastrowid

        conn.execute(
            """
            INSERT INTO queue_records (
                token_id, doctor_id, previous_status, new_status,
                previous_position, new_position, changed_by_user_id, note
            )
            VALUES (?, ?, NULL, 'waiting', NULL, ?, ?, 'Digital token booked by patient')
            """,
            (token_id, doctor["id"], queue_position, current_user["id"]),
        )
        conn.commit()

        return _fetch_token_detail(conn, token_id)


@router.get("/my", response_model=List[TokenOut])
def get_my_tokens(current_user: dict = Depends(require_roles("patient"))):
    with get_connection() as conn:
        patient = conn.execute(
            "SELECT id FROM patients WHERE user_id = ?",
            (current_user["id"],),
        ).fetchone()
        if not patient:
            return []

        rows = conn.execute(
            """
            SELECT
                t.id, t.token_uuid, t.token_number,
                t.patient_id, p.full_name AS patient_name,
                t.doctor_id, d.name AS doctor_name, d.department, d.room_number,
                t.booking_type, t.priority_code, t.status,
                t.queue_position, t.estimated_wait_mins, t.booked_date, t.created_at
            FROM opd_tokens t
            JOIN patients p ON t.patient_id = p.id
            JOIN doctors d ON t.doctor_id = d.id
            WHERE t.patient_id = ?
            ORDER BY t.id DESC
            """,
            (patient["id"],),
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/{token_uuid}", response_model=TokenOut)
def get_token_by_uuid(token_uuid: str):
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT
                t.id, t.token_uuid, t.token_number,
                t.patient_id, p.full_name AS patient_name,
                t.doctor_id, d.name AS doctor_name, d.department, d.room_number,
                t.booking_type, t.priority_code, t.status,
                t.queue_position, t.estimated_wait_mins, t.booked_date, t.created_at
            FROM opd_tokens t
            JOIN patients p ON t.patient_id = p.id
            JOIN doctors d ON t.doctor_id = d.id
            WHERE t.token_uuid = ?
            """,
            (token_uuid,),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Token not found.")
    return dict(row)