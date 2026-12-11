import sqlite3
from fastapi import APIRouter, Depends, HTTPException, status

from backend.core.security import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from backend.db.database import get_connection
from backend.schemas.models import LoginRequest, PatientRegisterRequest
from backend.services.priority_engine import get_facility_flags

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.get("/config")
def get_public_facility_config():
    """Returns facility mode & UI feature flags (Clinic vs. Hospital mode)."""
    with get_connection() as conn:
        return get_facility_flags(conn)


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_patient(payload: PatientRegisterRequest):
    email = payload.email.strip().lower()
    phone = payload.phone.strip()
    is_senior = 1 if payload.age >= 60 else 0

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = ? OR phone = ?", (email, phone)
            ).fetchone()
            if existing:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An account with this email or phone number already exists.",
                )

            cur = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, 'patient')
                """,
                (
                    payload.full_name.strip(),
                    email,
                    phone,
                    hash_password(payload.password),
                ),
            )
            user_id = cur.lastrowid

            pat_cur = conn.execute(
                """
                INSERT INTO patients (user_id, full_name, phone, age, gender, is_senior)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    payload.full_name.strip(),
                    phone,
                    payload.age,
                    payload.gender.strip(),
                    is_senior,
                ),
            )
            patient_id = pat_cur.lastrowid
            conn.execute("COMMIT;")
        except sqlite3.IntegrityError as exc:
            conn.execute("ROLLBACK;")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Duplicate email or phone number.",
            ) from exc
        except HTTPException:
            raise
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    token = create_access_token(user_id, "patient", payload.full_name.strip(), email)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user_id,
            "patient_id": patient_id,
            "full_name": payload.full_name.strip(),
            "email": email,
            "phone": phone,
            "role": "patient",
            "is_senior": bool(is_senior),
        },
    }


@router.post("/login")
def login(payload: LoginRequest):
    email = payload.email.strip().lower()

    with get_connection() as conn:
        user = conn.execute(
            """
            SELECT id, full_name, email, phone, password_hash, role, is_active
            FROM users
            WHERE email = ?
            """,
            (email,),
        ).fetchone()

        if not user or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        if not user["is_active"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account has been deactivated.",
            )

        extra = {}
        if user["role"] == "doctor":
            doc = conn.execute(
                "SELECT id, room_number, department_id FROM doctors WHERE user_id = ?",
                (user["id"],),
            ).fetchone()
            if doc:
                extra["doctor_id"] = doc["id"]
                extra["room_number"] = doc["room_number"]
                extra["department_id"] = doc["department_id"]
        elif user["role"] == "patient":
            pat = conn.execute(
                "SELECT id, age, is_senior FROM patients WHERE user_id = ?",
                (user["id"],),
            ).fetchone()
            if pat:
                extra["patient_id"] = pat["id"]
                extra["age"] = pat["age"]
                extra["is_senior"] = bool(pat["is_senior"])

    token = create_access_token(user["id"], user["role"], user["full_name"], user["email"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user["id"],
            "full_name": user["full_name"],
            "email": user["email"],
            "phone": user["phone"],
            "role": user["role"],
            **extra,
        },
    }


@router.get("/me")
def get_me(current_user: dict = Depends(get_current_user)):
    return current_user