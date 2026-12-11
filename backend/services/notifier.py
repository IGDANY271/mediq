import sqlite3


def create_notification(
    conn: sqlite3.Connection,
    token_id: int,
    patient_id: int,
    message: str,
    notification_type: str,
) -> None:
    conn.execute(
        """
        INSERT INTO notifications (token_id, patient_id, message, notification_type)
        VALUES (?, ?, ?, ?)
        """,
        (token_id, patient_id, message, notification_type),
    )


def notify_approaching_turns(
    conn: sqlite3.Connection, doctor_id: int, booked_date: str
) -> None:
    """Sends a one-time alert when a checked-in patient enters the top 3 queue positions."""
    upcoming = conn.execute(
        """
        SELECT id, patient_id, token_number, queue_position, estimated_wait_mins
        FROM opd_tokens
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
          AND status = 'waiting' AND queue_position IS NOT NULL AND queue_position <= 3
        ORDER BY queue_position ASC
        """,
        (doctor_id, booked_date),
    ).fetchall()

    for row in upcoming:
        exists = conn.execute(
            """
            SELECT 1 FROM notifications
            WHERE token_id = ? AND notification_type = 'turn_approaching'
            LIMIT 1
            """,
            (row["id"],),
        ).fetchone()
        if not exists:
            msg = (
                f"Your turn is approaching! Token {row['token_number']} is now "
                f"#{row['queue_position']} in queue (Est. wait: {row['estimated_wait_mins']} mins)."
            )
            create_notification(
                conn, row["id"], row["patient_id"], msg, "turn_approaching"
            )


def notify_called(
    conn: sqlite3.Connection, token_id: int, patient_id: int, token_number: str, room_number: str
) -> None:
    create_notification(
        conn,
        token_id,
        patient_id,
        f"Token {token_number} is now CALLED. Please proceed to Room {room_number}.",
        "called",
    )


def notify_on_hold(
    conn: sqlite3.Connection, token_id: int, patient_id: int, token_number: str
) -> None:
    create_notification(
        conn,
        token_id,
        patient_id,
        f"Token {token_number} was marked On-Hold (missed call). Report to Reception to rejoin the queue.",
        "on_hold",
    )


def notify_delay(
    conn: sqlite3.Connection, doctor_id: int, booked_date: str, delay_mins: int, doctor_name: str
) -> None:
    if delay_mins <= 0:
        return
    waiting = conn.execute(
        """
        SELECT id, patient_id, token_number
        FROM opd_tokens
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor' AND status = 'waiting'
        """,
        (doctor_id, booked_date),
    ).fetchall()
    for row in waiting:
        create_notification(
            conn,
            row["id"],
            row["patient_id"],
            f"Delay Notice: {doctor_name} is running approximately {delay_mins} mins behind schedule.",
            "delay",
        )


def notify_handoff(
    conn: sqlite3.Connection, token_id: int, patient_id: int, token_number: str, stage: str
) -> None:
    stage_label = "Lab / Diagnostics" if stage == "lab" else "Pharmacy"
    create_notification(
        conn,
        token_id,
        patient_id,
        f"Token {token_number} has been routed to {stage_label}. Present your QR pass at the counter.",
        "handoff",
    )