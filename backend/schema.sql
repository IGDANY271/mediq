-- 1. Users (Authentication & Role-Based Access)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    phone TEXT UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('patient', 'reception', 'doctor', 'admin')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 2. Patients (Online + Walk-in Profiles)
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

-- 3. Doctors
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER UNIQUE,
    name TEXT NOT NULL,
    department TEXT NOT NULL,
    room_number TEXT,
    avg_consult_mins REAL NOT NULL DEFAULT 10.0,
    reported_delay_mins INTEGER NOT NULL DEFAULT 0,
    is_available INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 4. Staff (Reception & Admin Personnel)
CREATE TABLE IF NOT EXISTS staff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    name TEXT NOT NULL,
    staff_role TEXT NOT NULL DEFAULT 'reception',
    desk_number TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- 5. Priority Rules
CREATE TABLE IF NOT EXISTS priority_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    priority_code TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    weight INTEGER NOT NULL,
    max_skips_before_boost INTEGER NOT NULL DEFAULT 3,
    is_active INTEGER NOT NULL DEFAULT 1
);

-- 6. OPD Tokens
CREATE TABLE IF NOT EXISTS opd_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_uuid TEXT NOT NULL UNIQUE,
    token_number TEXT NOT NULL,
    patient_id INTEGER NOT NULL,
    doctor_id INTEGER NOT NULL,
    booking_type TEXT NOT NULL DEFAULT 'online' CHECK(booking_type IN ('online', 'walk_in')),
    priority_code TEXT NOT NULL DEFAULT 'regular',
    status TEXT NOT NULL DEFAULT 'waiting' CHECK(status IN ('waiting', 'called', 'consulting', 'completed', 'no_show', 'late', 'cancelled')),
    queue_position INTEGER,
    estimated_wait_mins INTEGER NOT NULL DEFAULT 0,
    booked_date TEXT NOT NULL DEFAULT (DATE('now', 'localtime')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
    FOREIGN KEY (priority_code) REFERENCES priority_rules(priority_code)
);

-- 7. Queue Records (Audit Trail of Queue Movements)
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

-- 8. Consultation Records (Duration Tracking for Wait-Time Prediction)
CREATE TABLE IF NOT EXISTS consultation_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER NOT NULL UNIQUE,
    doctor_id INTEGER NOT NULL,
    patient_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    duration_mins REAL,
    notes TEXT,
    FOREIGN KEY (token_id) REFERENCES opd_tokens(id) ON DELETE CASCADE,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

-- 9. Notifications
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