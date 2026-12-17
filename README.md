# MediQ — Real-Time OPD Queue & Token Management Platform

A responsive, mobile-first hospital and clinic Outpatient Department (OPD) queue and token management web application built with **FastAPI**, **SQLite (WAL mode)**, **Server-Sent Events (SSE)**, and vanilla HTML/CSS/JavaScript.

## Core Features
- **Single-Codebase Operating Modes:** Toggle live between **Multi-Specialty Hospital Mode** (departments, kiosk check-in gate, Lab/Pharmacy stage routing) and **Clinic Mode**.
- **Starvation-Free Priority Engine:** Emergency tokens move ahead in FIFO order; Senior Citizen tokens (age 60+) are interleaved with a configurable consecutive cap (default: `2`) so regular patients are never starved. Late-rejoining `on_hold` tokens re-enter with a configurable `skip_offset` (default: `2`).
- **Rolling Wait-Time Prediction:** Blends up to the doctor's last 5 actual consultation durations with their baseline average, active elapsed consultation time, and reported delays.
- **Atomic Concurrency Safety:** SQLite `WAL` mode paired with explicit `BEGIN IMMEDIATE` transactions prevents duplicate token numbers and double-call race conditions.
- **Real-Time Live Updates (SSE):** Async `event_bus` pushes queue changes, calls, delays, and facility setting updates to connected browsers with replay support via `Last-Event-ID`.
- **Offline QR Pass & Thermal Slip Printing:** Built-in zero-dependency ISO QR code SVG generator (`qrcode.js`) and 80mm thermal slip `@media print` styling.
- **Role-Based Security:** Argon2id password hashing (`pwdlib`), JWT bearer tokens (`HS256`), and role guards for `patient`, `reception`, `doctor`, and `admin`.

## Architecture
4-layer backend design:
`main.py` (Entrypoint & HTML page serving) → `backend/core/` & `backend/schemas/` (Config, JWT/RBAC, Pydantic validation) → `backend/routers/` (6 API routers) → `backend/services/` (Priority engine, Wait estimator, Notifier, SSE event bus) → `backend/db/` (12-table normalized SQLite WAL schema).

### Project Structure
```text
mediq/
├── main.py                      # FastAPI entrypoint, static mount & HTML routes
├── requirements.txt             # Python dependencies
├── backend/
│   ├── core/                    # config.py, security.py (Argon2 + JWT/RBAC)
│   ├── db/                      # schema.sql (12 tables), database.py, seed.py
│   ├── schemas/                 # models.py (Pydantic contracts)
│   ├── services/                # priority_engine, wait_estimator, notifier, event_bus
│   └── routers/                 # auth, doctors, tokens, queue, stream, admin
├── frontend/
│   ├── login.html               # Sign-in & patient registration
│   ├── book.html                # Patient booking, QR pass & public ?track=<uuid>
│   ├── kiosk.html               # Lobby self-check-in & walk-in slip kiosk
│   ├── reception.html           # Reception intake, check-in, priority & handoffs
│   ├── doctor.html              # Consultation console, timer, delay & routing
│   ├── display.html             # Privacy-safe waiting room TV board + voice chime
│   ├── admin.html               # Analytics, SLA monitor, rules, staff, leaves & CSV
│   └── static/                  # manifest.json, css/style.css, js/app.js, js/qrcode.js
└── tests/
    └── test_mediq.py            # End-to-end automated pytest suite