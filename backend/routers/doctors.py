import sqlite3
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status

from backend.auth import hash_password, require_roles
from backend.database import get_connection
from backend.models import DoctorAvailabilityUpdate, DoctorCreate, DoctorOut

router = APIRouter(prefix="/api/doctors", tags=["Doctors"])


@router.get("/", response_model=List[DoctorOut])
def list_doctors(available_only: bool = False):
    query = "SELECT * FROM doctors"
    if available_only:
        query += " WHERE is_available = 1"
    query += " ORDER BY id ASC"

    with get_connection() as conn:
        rows = conn.execute(query).fetchall()
    return [dict(row) for row in rows]


@router.post("/", response_model=DoctorOut, status_code=status.HTTP_201_CREATED)
def create_doctor(
    payload: DoctorCreate,
    _: dict = Depends(require_roles("admin")),
):
    pwd_hash = hash_password(payload.password)
    with get_connection() as conn:
        try:
            user_cur = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, 'doctor')
                """,
                (payload.name, payload.email.lower(), payload.phone, pwd_hash),
            )
            user_id = user_cur.lastrowid

            doc_cur = conn.execute(
                """
                INSERT INTO doctors (user_id, name, department, room_number, avg_consult_mins)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, payload.name, payload.department, payload.room_number, payload.avg_consult_mins),
            )
            doctor_id = doc_cur.lastrowid
            conn.commit()
            doctor = conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email or phone already registered.",
            )

    return dict(doctor)


@router.patch("/{doctor_id}/availability", response_model=DoctorOut)
def update_doctor_availability(
    doctor_id: int,
    payload: DoctorAvailabilityUpdate,
    _: dict = Depends(require_roles("admin", "reception", "doctor")),
):
    with get_connection() as conn:
        existing = conn.execute("SELECT id FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doctor not found")

        conn.execute(
            "UPDATE doctors SET is_available = ? WHERE id = ?",
            (1 if payload.is_available else 0, doctor_id),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()

    return dict(updated)