from backend.core.security import hash_password
from backend.db.database import get_connection, init_db


def seed_db() -> None:
    """Seeds default facility config, departments, priority rules, and starter accounts."""
    init_db()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            # 1. Default Facility Configuration (Hospital mode by default; toggleable to Clinic in /admin)
            conn.execute(
                """
                INSERT OR IGNORE INTO facility_settings (
                    id, facility_name, facility_mode,
                    enable_kiosk_checkin, enable_stage_routing, default_daily_cap
                ) VALUES (1, 'MediQ Multi-Specialty Hospital', 'hospital', 1, 1, 40)
                """
            )

            # 2. Departments
            departments = [
                ("General Medicine", "Ground Floor - Block A"),
                ("Cardiology", "Floor 2 - Block B"),
                ("Pediatrics", "Floor 1 - Block A"),
                ("Orthopedics", "Floor 1 - Block C"),
            ]
            for name, floor_wing in departments:
                conn.execute(
                    "INSERT OR IGNORE INTO departments (name, floor_wing) VALUES (?, ?)",
                    (name, floor_wing),
                )

            dept_map = {
                row["name"]: row["id"]
                for row in conn.execute("SELECT id, name FROM departments").fetchall()
            }

            # 3. Priority & Fairness Rules
            # senior.max_skips_before_boost = max consecutive senior turns before a regular patient
            # regular.max_skips_before_boost = rejoin skip_offset when an on_hold patient arrives
            rules = [
                ("emergency", "Emergency", 100, 0),
                ("senior", "Senior Citizen (60+)", 50, 2),
                ("regular", "Regular", 10, 2),
            ]
            for code, label, weight, cap in rules:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO priority_rules (
                        priority_code, label, weight, max_skips_before_boost, is_active
                    ) VALUES (?, ?, ?, ?, 1)
                    """,
                    (code, label, weight, cap),
                )

            def ensure_user(full_name: str, email: str, phone: str, password: str, role: str) -> int:
                row = conn.execute(
                    "SELECT id FROM users WHERE email = ?", (email,)
                ).fetchone()
                if row:
                    return row["id"]
                cur = conn.execute(
                    """
                    INSERT INTO users (full_name, email, phone, password_hash, role)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (full_name, email, phone, hash_password(password), role),
                )
                return cur.lastrowid

            # 4. Admin & Reception Staff
            admin_uid = ensure_user(
                "Hospital Admin", "admin@mediq.local", "9000000001", "Admin@123", "admin"
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO staff (user_id, department_id, name, staff_role, desk_number)
                VALUES (?, NULL, 'Hospital Admin', 'admin', 'HQ-1')
                """,
                (admin_uid,),
            )

            rec_uid = ensure_user(
                "Front Desk Reception", "reception@mediq.local", "9000000002", "Staff@123", "reception"
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO staff (user_id, department_id, name, staff_role, desk_number)
                VALUES (?, ?, 'Front Desk Reception', 'reception', 'Desk-1')
                """,
                (rec_uid, dept_map["General Medicine"]),
            )

            # 5. Starter Doctors
            starter_doctors = [
                ("Dr. Ananya Nair", "ananya@mediq.local", "9000000011", "Doctor@123", "Cardiology", "OPD-204", 10.0),
                ("Dr. Rahul Menon", "rahul@mediq.local", "9000000012", "Doctor@123", "General Medicine", "OPD-101", 8.0),
                ("Dr. Meera Krishnan", "meera@mediq.local", "9000000013", "Doctor@123", "Pediatrics", "OPD-112", 12.0),
            ]
            for name, email, phone, pwd, dept_name, room, avg_mins in starter_doctors:
                uid = ensure_user(name, email, phone, pwd, "doctor")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO doctors (
                        user_id, department_id, name, room_number,
                        opd_start_time, opd_end_time, max_daily_tokens, avg_consult_mins
                    ) VALUES (?, ?, ?, ?, '09:00', '17:00', 40, ?)
                    """,
                    (uid, dept_map[dept_name], name, room, avg_mins),
                )

            # 6. Starter Patient Account
            pat_uid = ensure_user(
                "Arjun Varma", "patient@mediq.local", "9876543210", "Patient@123", "patient"
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO patients (user_id, full_name, phone, age, gender, is_senior)
                VALUES (?, 'Arjun Varma', '9876543210', 30, 'Male', 0)
                """,
                (pat_uid,),
            )

            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


if __name__ == "__main__":
    seed_db()
    with get_connection() as conn:
        tables = [
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        users = conn.execute("SELECT email, role FROM users ORDER BY id").fetchall()
        print(f"Seeded {len(tables)} tables: {', '.join(tables)}")
        print("Starter accounts:")
        for u in users:
            print(f"  - {u['role']:10s} | {u['email']}")
