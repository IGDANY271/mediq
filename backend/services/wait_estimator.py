import sqlite3
from datetime import datetime, timezone


def get_rolling_avg_duration(conn: sqlite3.Connection, doctor_id: int) -> float:
    """
    Computes rolling consultation duration using the doctor's last 5 completed visits.
    Applies cold-start smoothing with doctors.avg_consult_mins when fewer than 5 records exist.
    """
    doc = conn.execute(
        "SELECT avg_consult_mins FROM doctors WHERE id = ?", (doctor_id,)
    ).fetchone()
    baseline = float(doc["avg_consult_mins"]) if doc else 10.0

    rows = conn.execute(
        """
        SELECT duration_mins
        FROM consultation_records
        WHERE doctor_id = ? AND duration_mins IS NOT NULL AND duration_mins > 0
        ORDER BY completed_at DESC, id DESC
        LIMIT 5
        """,
        (doctor_id,),
    ).fetchall()

    if not rows:
        return round(baseline, 1)

    durations = [float(r["duration_mins"]) for r in rows]
    count = len(durations)
    if count < 5:
        smoothed = ((5 - count) * baseline + sum(durations)) / 5.0
        return round(smoothed, 1)

    return round(sum(durations) / 5.0, 1)


def get_active_remaining_mins(
    conn: sqlite3.Connection, doctor_id: int, booked_date: str, rolling_avg: float
) -> float:
    """Returns estimated remaining time for the currently consulting or called patient."""
    consulting = conn.execute(
        """
        SELECT cr.started_at
        FROM opd_tokens t
        LEFT JOIN consultation_records cr ON cr.token_id = t.id
        WHERE t.doctor_id = ? AND t.booked_date = ? AND t.care_stage = 'doctor'
          AND t.status = 'consulting'
        ORDER BY t.id ASC
        LIMIT 1
        """,
        (doctor_id, booked_date),
    ).fetchone()

    if consulting:
        started_raw = consulting["started_at"]
        if started_raw:
            try:
                started_dt = datetime.fromisoformat(started_raw)
                if started_dt.tzinfo is None:
                    started_dt = started_dt.replace(tzinfo=timezone.utc)
                elapsed = (datetime.now(timezone.utc) - started_dt).total_seconds() / 60.0
                return max(1.0, rolling_avg - max(0.0, elapsed))
            except ValueError:
                return rolling_avg
        return rolling_avg

    called = conn.execute(
        """
        SELECT id FROM opd_tokens
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
          AND status = 'called'
        LIMIT 1
        """,
        (doctor_id, booked_date),
    ).fetchone()

    return rolling_avg if called else 0.0


def update_wait_estimates(
    conn: sqlite3.Connection, doctor_id: int, booked_date: str
) -> float:
    """
    Updates estimated_wait_mins for all active waiting tokens of a doctor:
      Est. Wait = (Patients Ahead * Rolling Avg) + Active Remaining + Reported Delay
    """
    doc = conn.execute(
        "SELECT reported_delay_mins FROM doctors WHERE id = ?", (doctor_id,)
    ).fetchone()
    reported_delay = int(doc["reported_delay_mins"]) if doc else 0

    rolling_avg = get_rolling_avg_duration(conn, doctor_id)
    active_remaining = get_active_remaining_mins(conn, doctor_id, booked_date, rolling_avg)

    waiting_tokens = conn.execute(
        """
        SELECT id, queue_position
        FROM opd_tokens
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
          AND status = 'waiting' AND queue_position IS NOT NULL
        ORDER BY queue_position ASC
        """,
        (doctor_id, booked_date),
    ).fetchall()

    for row in waiting_tokens:
        patients_ahead = max(0, int(row["queue_position"]) - 1)
        est_mins = int(round((patients_ahead * rolling_avg) + active_remaining + reported_delay))
        conn.execute(
            "UPDATE opd_tokens SET estimated_wait_mins = ? WHERE id = ?",
            (est_mins, row["id"]),
        )

    conn.execute(
        """
        UPDATE opd_tokens
        SET estimated_wait_mins = 0
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
          AND (status != 'waiting' OR queue_position IS NULL)
        """,
        (doctor_id, booked_date),
    )

    return rolling_avg