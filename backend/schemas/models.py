from typing import Literal, Optional
from pydantic import BaseModel, Field


# --- Auth ---
class PatientRegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=7, max_length=20)
    password: str = Field(..., min_length=6, max_length=100)
    age: int = Field(..., ge=0, le=120)
    gender: str = Field(default="Other", max_length=20)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=100)


# --- Tokens & Kiosk ---
class TokenBookRequest(BaseModel):
    doctor_id: int
    booked_date: Optional[str] = None  # YYYY-MM-DD; defaults to today


class WalkInRequest(BaseModel):
    doctor_id: int
    full_name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., min_length=7, max_length=20)
    age: int = Field(..., ge=0, le=120)
    gender: str = Field(default="Other", max_length=20)
    priority_code: Literal["regular", "senior", "emergency"] = "regular"
    booked_date: Optional[str] = None


class CheckInRequest(BaseModel):
    token_uuid: Optional[str] = None
    token_number: Optional[str] = None
    phone: Optional[str] = None


# --- Doctor & Queue Operations ---
class CompleteConsultRequest(BaseModel):
    handoff_stage: Literal["completed", "lab", "pharmacy"] = "completed"
    notes: Optional[str] = Field(default=None, max_length=500)


class DelayReportRequest(BaseModel):
    delay_mins: int = Field(..., ge=0, le=240)


class AvailabilityRequest(BaseModel):
    is_available: bool


class PriorityUpdateRequest(BaseModel):
    priority_code: Literal["regular", "senior", "emergency"]


# --- Admin & Enterprise Settings ---
class FacilitySettingsUpdate(BaseModel):
    facility_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    facility_mode: Optional[Literal["clinic", "hospital"]] = None
    enable_kiosk_checkin: Optional[bool] = None
    enable_stage_routing: Optional[bool] = None
    default_daily_cap: Optional[int] = Field(default=None, ge=1, le=500)


class DepartmentCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    floor_wing: str = Field(default="Ground Floor", max_length=80)


class DoctorCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=7, max_length=20)
    password: str = Field(..., min_length=6, max_length=100)
    department_id: int
    room_number: str = Field(default="OPD-1", max_length=30)
    opd_start_time: str = Field(default="09:00", max_length=10)
    opd_end_time: str = Field(default="17:00", max_length=10)
    max_daily_tokens: int = Field(default=40, ge=1, le=500)
    avg_consult_mins: float = Field(default=10.0, ge=1.0, le=120.0)


class StaffCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=7, max_length=20)
    password: str = Field(..., min_length=6, max_length=100)
    role: Literal["reception", "admin"] = "reception"
    department_id: Optional[int] = None
    desk_number: str = Field(default="Desk-1", max_length=30)


class DoctorLeaveRequest(BaseModel):
    doctor_id: int
    leave_date: str  # YYYY-MM-DD
    reason: Optional[str] = Field(default="Scheduled Leave", max_length=200)


class PriorityRuleUpdateRequest(BaseModel):
    weight: Optional[int] = Field(default=None, ge=1, le=1000)
    max_skips_before_boost: Optional[int] = Field(default=None, ge=0, le=20)
    is_active: Optional[bool] = None