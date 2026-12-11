from typing import Literal, Optional
from pydantic import BaseModel, EmailStr, Field


# --- Auth & User Schemas ---
class PatientRegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(..., min_length=8, max_length=15)
    password: str = Field(..., min_length=6)
    age: Optional[int] = Field(None, ge=0, le=120)
    gender: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    user_id: int
    full_name: str


class UserOut(BaseModel):
    id: int
    full_name: str
    email: str
    phone: Optional[str]
    role: str
    is_active: int


# --- Doctor Schemas ---
class DoctorCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(..., min_length=8, max_length=15)
    password: str = Field(..., min_length=6)
    department: str = Field(..., min_length=2, max_length=100)
    room_number: Optional[str] = None
    avg_consult_mins: float = Field(default=10.0, gt=0)


class DoctorAvailabilityUpdate(BaseModel):
    is_available: bool


class DoctorOut(BaseModel):
    id: int
    user_id: Optional[int]
    name: str
    department: str
    room_number: Optional[str]
    avg_consult_mins: float
    reported_delay_mins: int
    is_available: int


# --- Staff Schemas ---
class StaffCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(..., min_length=8, max_length=15)
    password: str = Field(..., min_length=6)
    staff_role: Literal["reception", "admin"] = "reception"
    desk_number: Optional[str] = None


class StaffOut(BaseModel):
    id: int
    user_id: int
    name: str
    email: str
    phone: Optional[str]
    staff_role: str
    desk_number: Optional[str]

# --- Token Schemas (Phase 2) ---
class TokenBookRequest(BaseModel):
    doctor_id: int


class TokenOut(BaseModel):
    id: int
    token_uuid: str
    token_number: str
    patient_id: int
    patient_name: str
    doctor_id: int
    doctor_name: str
    department: str
    room_number: Optional[str]
    booking_type: str
    priority_code: str
    status: str
    queue_position: Optional[int]
    estimated_wait_mins: int
    booked_date: str
    created_at: str