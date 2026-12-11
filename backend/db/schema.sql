-- 1. Single-Row Runtime Configuration (Clinic vs. Multi-Specialty Hospital Mode)
CREATE TABLE IF NOT EXISTS facility_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    facility_name TEXT NOT NULL DEFAULT 'MediQ Health Center',
    facility_mode TEXT NOT NULL DEFAULT 'hospital' CHECK (facility_mode IN ('clinic', 'hospital')),
    enable_kiosk_checkin INTEGER NOT NULL DEFAULT 1,
    enable_stage_routing INTEGER NOT NULL DEFAULT 1,
    default_daily_cap INTEGER NOT NULL DEFAULT 40,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 2. Clinical Departments & Floor/Wing Mapping
CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    floor_wing TEXT NOT NULL DEFAULT 'Ground Floor',
    is_active INTEGER NOT NULL DEFAULT 1
);

-- 3. Unified Users (Authentication & Role-Based Access Control)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    phone TEXT UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('patient', 'reception', 'doctor', 'admin')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 4. Patient Profiles (Online & Walk-In)
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER UNIQUE,
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    age INTEGER,
    gender TEXT,
    is_senior INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 5. Doctors & Live Queue State
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER UNIQUE,
    department_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    room_number TEXT NOT NULL DEFAULT 'OPD-1',
    opd_start_time TEXT NOT NULL DEFAULT '09:00',
    opd_end_time TEXT NOT NULL DEFAULT '17:00',
    max_daily_tokens INTEGER NOT NULL DEFAULT 40,
    avg_consult_mins REAL NOT NULL DEFAULT 10.0,
    reported_delay_mins INTEGER NOT NULL DEFAULT 0,
    senior_streak INTEGER NOT NULL DEFAULT 0,
    is_available INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (department_id) REFERENCES departments(id) ON DELETE RESTRICT
);

-- 6. Doctor Leaves & Holiday Blocking
CREATE TABLE IF NOT EXISTS doctor_leaves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id INTEGER NOT NULL,
    leave_date TEXT NOT NULL,
    reason TEXT,
    created_by_user_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (doctor_id, leave_date),
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 7. Reception & Administrative Staff
CREATE TABLE IF NOT EXISTS staff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    department_id INTEGER,
    name TEXT NOT NULL,
    staff_role TEXT NOT NULL DEFAULT 'reception',
    desk_number TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (department_id) REFERENCES departments(id) ON DELETE SET NULL
);

-- 8. Configurable Priority & Fairness Rules
CREATE TABLE IF NOT EXISTS priority_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    priority_code TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    weight INTEGER NOT NULL,
    max_skips_before_boost INTEGER NOT NULL DEFAULT 2,
    is_active INTEGER NOT NULL DEFAULT 1
);

-- 9. OPD Tokens (Core Multi-Stage Queue State)
CREATE TABLE IF NOT EXISTS opd_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_uuid TEXT NOT NULL UNIQUE,
    token_number TEXT NOT NULL,
    patient_id INTEGER NOT NULL,
    doctor_id INTEGER NOT NULL,
    booked_date TEXT NOT NULL DEFAULT (DATE('now', 'localtime')),
    booking_type TEXT NOT NULL DEFAULT 'online' CHECK (booking_type IN ('online', 'walk_in')),
    priority_code TEXT NOT NULL DEFAULT 'regular',
    care_stage TEXT NOT NULL DEFAULT 'doctor' CHECK (care_stage IN ('doctor', 'lab', 'pharmacy', 'completed')),
    status TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'called', 'consulting', 'completed', 'on_hold', 'cancelled')),
    is_checked_in INTEGER NOT NULL DEFAULT 1,
    queue_position INTEGER,
    skip_offset INTEGER NOT NULL DEFAULT 0,
    hold_count INTEGER NOT NULL DEFAULT 0,
    estimated_wait_mins INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
    FOREIGN KEY (priority_code) REFERENCES priority_rules(priority_code)
);

-- 10. Immutable Queue Audit Log
CREATE TABLE IF NOT EXISTS queue_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER NOT NULL,
    doctor_id INTEGER NOT NULL,
    previous_status TEXT,
    new_status TEXT NOT NULL,
    previous_position INTEGER,
    new_position INTEGER,
    changed_by_user_id INTEGER,
    note TEXT,
    changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (token_id) REFERENCES opd_tokens(id) ON DELETE CASCADE,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
    FOREIGN KEY (changed_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 11. Consultation Timing & Handoff Records (Rolling Wait-Time Prediction)
CREATE TABLE IF NOT EXISTS consultation_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER NOT NULL UNIQUE,
    doctor_id INTEGER NOT NULL,
    patient_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    duration_mins REAL,
    handoff_stage TEXT NOT NULL DEFAULT 'completed',
    notes TEXT,
    FOREIGN KEY (token_id) REFERENCES opd_tokens(id) ON DELETE CASCADE,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

-- 12. Real-Time Patient Notifications
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER NOT NULL,
    patient_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    notification_type TEXT NOT NULL DEFAULT 'turn_approaching',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (token_id) REFERENCES opd_tokens(id) ON DELETE CASCADE,
    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tokens_doctor_date_status ON opd_tokens (doctor_id, booked_date, status);
CREATE INDEX IF NOT EXISTS idx_tokens_uuid ON opd_tokens (token_uuid);
CREATE INDEX IF NOT EXISTS idx_notifications_patient ON notifications (patient_id, is_read);
