from pwdlib import PasswordHash
from backend.database import get_connection, init_db

password_hasher = PasswordHash.recommended()


def seed_data() -> None:
    init_db()
    with get_connection() as conn:
        # 1. Seed Priority Rules (Emergency > Senior > Regular > Late/No-Show)
        rules = [
            ("emergency", "Staff-Marked Emergency", 100, 1),
            ("senior", "Senior Citizen (60+)", 75, 2),
            ("regular", "Regular Patient", 50, 3),
            ("late_arrival", "Late Arrival Re-entry", 30, 4),
            ("no_show", "No-Show Re-entry", 20, 5),
        ]
        conn.executemany(
            """
            INSERT OR IGNORE INTO priority_rules (priority_code, label, weight, max_skips_before_boost)
            VALUES (?, ?, ?, ?)
            """,
            rules,
        )

        # 2. Seed Users (Admin, Doctors, Reception)
        users = [
            ("System Admin", "admin@mediq.local", "9000000001", password_hasher.hash("Admin@123"), "admin"),
            ("Dr. Ananya Nair", "doctor1@mediq.local", "9000000002", password_hasher.hash("Doctor@123"), "doctor"),
            ("Dr. Rahul Menon", "doctor2@mediq.local", "9000000003", password_hasher.hash("Doctor@123"), "doctor"),
            ("Meera Krishnan", "reception@mediq.local", "9000000004", password_hasher.hash("Staff@123"), "reception"),
        ]
        conn.executemany(
            """
            INSERT OR IGNORE INTO users (full_name, email, phone, password_hash, role)
            VALUES (?, ?, ?, ?, ?)
            """,
            users,
        )

        # 3. Link Doctors
        doc1 = conn.execute("SELECT id FROM users WHERE email = 'doctor1@mediq.local'").fetchone()
        doc2 = conn.execute("SELECT id FROM users WHERE email = 'doctor2@mediq.local'").fetchone()
        if doc1:
            conn.execute(
                """
                INSERT OR IGNORE INTO doctors (user_id, name, department, room_number, avg_consult_mins)
                VALUES (?, 'Dr. Ananya Nair', 'General Medicine', 'OPD-101', 10.0)
                """,
                (doc1["id"],),
            )
        if doc2:
            conn.execute(
                """
                INSERT OR IGNORE INTO doctors (user_id, name, department, room_number, avg_consult_mins)
                VALUES (?, 'Dr. Rahul Menon', 'Pediatrics', 'OPD-102', 12.0)
                """,
                (doc2["id"],),
            )

        # 4. Link Reception Staff
        rec = conn.execute("SELECT id FROM users WHERE email = 'reception@mediq.local'").fetchone()
        if rec:
            conn.execute(
                """
                INSERT OR IGNORE INTO staff (user_id, name, staff_role, desk_number)
                VALUES (?, 'Meera Krishnan', 'reception', 'Desk-1')
                """,
                (rec["id"],),
            )

        conn.commit()


if __name__ == "__main__":
    seed_data()
    print("MediQ database initialized and seeded successfully.")