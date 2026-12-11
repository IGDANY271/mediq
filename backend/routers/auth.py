import sqlite3
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm

from backend.auth import create_access_token, get_current_user, hash_password, verify_password
from backend.database import get_connection
from backend.models import PatientRegisterRequest, TokenResponse, UserOut

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register_patient(payload: PatientRegisterRequest):
    is_senior = 1 if (payload.age is not None and payload.age >= 60) else 0
    pwd_hash = hash_password(payload.password)

    with get_connection() as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, 'patient')
                """,
                (payload.full_name, payload.email.lower(), payload.phone, pwd_hash),
            )
            user_id = cursor.lastrowid

            conn.execute(
                """
                INSERT INTO patients (user_id, full_name, phone, age, gender, is_senior)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, payload.full_name, payload.phone, payload.age, payload.gender, is_senior),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An account with this email or phone number already exists.",
            )

    token = create_access_token(user_id=user_id, role="patient")
    return TokenResponse(
        access_token=token,
        role="patient",
        user_id=user_id,
        full_name=payload.full_name,
    )


@router.post("/login", response_model=TokenResponse)
def login(form_data: OAuth2PasswordRequestForm = Depends()):
    # OAuth2 form uses 'username' field; users enter their email here
    email = form_data.username.strip().lower()
    with get_connection() as conn:
        user = conn.execute(
            "SELECT id, full_name, email, password_hash, role, is_active FROM users WHERE email = ?",
            (email,),
        ).fetchone()

    if not user or not verify_password(form_data.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user["is_active"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    token = create_access_token(user_id=user["id"], role=user["role"])
    return TokenResponse(
        access_token=token,
        role=user["role"],
        user_id=user["id"],
        full_name=user["full_name"],
    )


@router.get("/me", response_model=UserOut)
def read_current_user(current_user: dict = Depends(get_current_user)):
    return current_user