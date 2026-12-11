import sqlite3
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status

from backend.auth import hash_password, require_roles
from backend.database import get_connection
from backend.models import StaffCreate, StaffOut

router = APIRouter(prefix="/api/staff", tags=["Staff"])


@router.get("/", response_model=List[StaffOut])
def list_staff(_: dict = Depends(require_roles("admin"))):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.user_id, s.name, u.email, u.phone, s.staff_role, s.desk_number
            FROM staff s
            JOIN users u ON s.user_id = u.id
            ORDER BY s.id ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


@router.post("/", response_model=StaffOut, status_code=status.HTTP_201_CREATED)
def create_staff(
    payload: StaffCreate,
    _: dict = Depends(require_roles("admin")),
):
    pwd_hash = hash_password(payload.password)
    with get_connection() as conn:
        try:
            user_cur = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, ?)
                """,
                (payload.name, payload.email.lower(), payload.phone, pwd_hash, payload.staff_role),
            )
            user_id = user_cur.lastrowid

            staff_cur = conn.execute(
                """
                INSERT INTO staff (user_id, name, staff_role, desk_number)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, payload.name, payload.staff_role, payload.desk_number),
            )
            staff_id = staff_cur.lastrowid
            conn.commit()
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email or phone already registered.",
            )

    return StaffOut(
        id=staff_id,
        user_id=user_id,
        name=payload.name,
        email=payload.email.lower(),
        phone=payload.phone,
        staff_role=payload.staff_role,
        desk_number=payload.desk_number,
    )