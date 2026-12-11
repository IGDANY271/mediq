import sqlite3
from backend.services.notifier import notify_approaching_turns
from backend.services.wait_estimator import update_wait_estimates


def get_rule_caps(conn: sqlite3.Connection) -> tuple[int, int]:
    """Returns (max_consecutive_seniors, late_rejoin_offset) from priority_rules."""
    rows = conn.execute(
        "SELECT priority_code, max_skips_before_boost FROM priority_rules WHERE is_active = 1"
    ).fetchall()
    rule_map = {r["priority_code"]: int(r["max_skips_before_boost"]) for r in rows}
    max_seniors = max(1, rule_map.get("senior", 2))
    rejoin_offset = max(0, rule_map.get("regular", 2))
    return max_seniors, rejoin_offset


def get_facility_flags(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        """
        SELECT facility_name, facility_mode, enable_kiosk_checkin,
               enable_stage_routing, default_daily_cap
        FROM facility_settings
        WHERE id = 1
        """
    ).fetchone()
    if not row:
        return {
            "facility_name": "MediQ Health Center",
            "facility_mode": "hospital",
            "enable_kiosk_checkin": 1,
            "enable_stage_routing": 1,
            "default_daily_cap": 40,
        }
    return dict(row)


def decrement_rejoin_offsets(
    conn: sqlite3.Connection, doctor_id: int, booked_date: str
) -> None:
    """Decrements skip_offset by 1 for waiting rejoined tokens whenever a call advances the queue."""
    conn.execute(
        """
        UPDATE opd_tokens
        SET skip_offset = skip_offset - 1
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor'
          AND status = 'waiting' AND skip_offset > 0
        """,
        (doctor_id, booked_date),
    )


def update_senior_streak_on_call(
    conn: sqlite3.Connection, doctor_id: int, called_priority: str
) -> None:
    """Updates doctor's consecutive senior counter to prevent regular-patient starvation."""
    if called_priority == "senior":
        conn.execute(
            "UPDATE doctors SET senior_streak = senior_streak + 1 WHERE id = ?",
            (doctor_id,),
        )
    elif called_priority == "regular":
        conn.execute(
            "UPDATE doctors SET senior_streak = 0 WHERE id = ?",
            (doctor_id,),
        )


def recalculate_queue(
    conn: sqlite3.Connection,
    doctor_id: int,
    booked_date: str,
    trigger_notifications: bool = True,
) -> list[dict]:
    """
    Deterministically orders a doctor's active waiting queue inside an open transaction:
      1. Enforces lobby check-in gate when facility_settings.enable_kiosk_checkin = 1.
      2. Places staff-marked emergencies first (FIFO).
      3. Interleaves seniors & regulars respecting the consecutive senior cap (starvation-free).
      4. Inserts late-rejoined tokens (skip_offset > 0) at their offset behind emergencies.
      5. Recomputes rolling wait-time estimates and fires approaching-turn alerts.
    """
    flags = get_facility_flags(conn)
    require_checkin = bool(flags["enable_kiosk_checkin"])
    max_seniors, _ = get_rule_caps(conn)

    doc = conn.execute(
        "SELECT senior_streak FROM doctors WHERE id = ?", (doctor_id,)
    ).fetchone()
    current_streak = int(doc["senior_streak"]) if doc else 0

    all_waiting = conn.execute(
        """
        SELECT id, token_number, priority_code, is_checked_in, skip_offset, queue_position
        FROM opd_tokens
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor' AND status = 'waiting'
        ORDER BY id ASC
        """,
        (doctor_id, booked_date),
    ).fetchall()

    conn.execute(
        """
        UPDATE opd_tokens
        SET queue_position = NULL
        WHERE doctor_id = ? AND booked_date = ? AND care_stage = 'doctor' AND status != 'waiting'
        """,
        (doctor_id, booked_date),
    )

    emergencies = []
    seniors = []
    regulars = []
    rejoined = []
    unchecked_ids = []

    for row in all_waiting:
        if require_checkin and not row["is_checked_in"]:
            unchecked_ids.append(row["id"])
            continue

        if row["priority_code"] == "emergency":
            emergencies.append(dict(row))
        elif int(row["skip_offset"]) > 0:
            rejoined.append(dict(row))
        elif row["priority_code"] == "senior":
            seniors.append(dict(row))
        else:
            regulars.append(dict(row))

    for uid in unchecked_ids:
        conn.execute(
            "UPDATE opd_tokens SET queue_position = NULL, estimated_wait_mins = 0 WHERE id = ?",
            (uid,),
        )

    non_emergency: list[dict] = []
    sim_streak = current_streak
    s_idx, r_idx = 0, 0

    while s_idx < len(seniors) or r_idx < len(regulars):
        if s_idx < len(seniors) and (sim_streak < max_seniors or r_idx >= len(regulars)):
            non_emergency.append(seniors[s_idx])
            s_idx += 1
            sim_streak += 1
        elif r_idx < len(regulars):
            non_emergency.append(regulars[r_idx])
            r_idx += 1
            sim_streak = 0

    rejoined.sort(key=lambda t: (int(t["skip_offset"]), int(t["id"])))
    for token in rejoined:
        insert_at = min(int(token["skip_offset"]), len(non_emergency))
        non_emergency.insert(insert_at, token)

    ordered = emergencies + non_emergency

    for pos, token in enumerate(ordered, start=1):
        token["queue_position"] = pos
        conn.execute(
            "UPDATE opd_tokens SET queue_position = ? WHERE id = ?",
            (pos, token["id"]),
        )

    update_wait_estimates(conn, doctor_id, booked_date)

    if trigger_notifications:
        notify_approaching_turns(conn, doctor_id, booked_date)

    return ordered