CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    department TEXT NOT NULL,
    is_available INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE,
    age INTEGER
);

CREATE TABLE IF NOT EXISTS opd_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_uuid TEXT NOT NULL UNIQUE,
    token_number INTEGER NOT NULL,
    patient_id INTEGER NOT NULL,
    doctor_id INTEGER NOT NULL,
    priority TEXT DEFAULT 'normal',       -- 'emergency', 'senior', 'normal'
    status TEXT DEFAULT 'waiting',        -- 'waiting', 'called', 'consulting', 'completed', 'skipped'
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (doctor_id) REFERENCES doctors(id)
);