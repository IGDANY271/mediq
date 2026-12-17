import os
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path

# Isolate tests in a temporary SQLite database before app modules load
_TMP_DIR = tempfile.mkdtemp(prefix="mediq_test_")
os.environ["MEDIQ_DB_PATH"] = str(Path(_TMP_DIR) / "test_mediq.db")

import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
    shutil.rmtree(_TMP_DIR, ignore_errors=True)


def _login(client: TestClient, email: str, password: str) -> dict:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_health_and_html_routes(client: TestClient):
    res = client.get("/health")
    assert res.status_code == 200

    root = client.get("/", follow_redirects=False)
    assert root.status_code == 307

    for path in ("/login", "/book", "/kiosk", "/reception", "/doctor", "/display", "/admin"):
        page = client.get(path)
        assert page.status_code == 200, f"{path} returned {page.status_code}"


def test_auth_and_rbac_guards(client: TestClient):
    bad = client.post("/api/auth/login", json={"email": "admin@mediq.local", "password": "wrong"})
    assert bad.status_code == 401

    unauth = client.get("/api/admin/settings")
    assert unauth.status_code in (401, 403)

    patient = _login(client, "patient@mediq.local", "Patient@123")
    doctor = _login(client, "ananya@mediq.local", "Doctor@123")
    today = date.today().isoformat()

    assert client.get(f"/api/queue/overview?booked_date={today}", headers=_headers(patient["access_token"])).status_code == 403
    assert client.get("/api/tokens/my", headers=_headers(doctor["access_token"])).status_code == 403


def test_booking_qr_tracking_and_kiosk_checkin(client: TestClient):
    today = date.today().isoformat()
    reg = client.post(
        "/api/auth/register",
        json={
            "full_name": "Pytest Patient",
            "age": 30,
            "gender": "Female",
            "phone": "9990001111",
            "email": "pytest.patient@example.com",
            "password": "Password@123",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    p_headers = _headers(reg.json()["access_token"])

    docs = client.get(f"/api/doctors?booked_date={today}").json()
    doc_id = docs[0]["id"]

    # Remote online booking starts unchecked-in when kiosk gate is active
    booked = client.post("/api/tokens/book", json={"doctor_id": doc_id, "booked_date": today}, headers=p_headers)
    assert booked.status_code == 201, booked.text
    tok = booked.json()
    assert tok["token_number"].startswith(f"D{doc_id}-")
    assert not tok["is_checked_in"]
    assert tok["queue_position"] is None

    # Public QR tracking is privacy-safe
    track = client.get(f"/api/tokens/track/{tok['token_uuid']}")
    assert track.status_code == 200
    track_data = track.json()
    assert track_data["token_number"] == tok["token_number"]
    assert "patient_phone" not in track_data
    assert "email" not in track_data

    # Lobby kiosk check-in places patient in active queue at #1
    ci = client.post("/api/tokens/checkin", json={"token_number": tok["token_number"]})
    assert ci.status_code == 200, ci.text
    checked = ci.json()["checked_in_tokens"]
    assert len(checked) == 1
    assert checked[0]["queue_position"] == 1

    mine = client.get("/api/tokens/my", headers=p_headers)
    assert mine.status_code == 200
    assert len(mine.json()["tokens"]) == 1


def test_starvation_free_priority_engine(client: TestClient):
    today = date.today().isoformat()
    rec_headers = _headers(_login(client, "reception@mediq.local", "Staff@123")["access_token"])
    rahul = _login(client, "rahul@mediq.local", "Doctor@123")
    doc_id = rahul["user"]["doctor_id"]
    doc_headers = _headers(rahul["access_token"])

    walk_ins = [
        ("Senior One", "9100000001", 72, "senior"),
        ("Senior Two", "9100000002", 68, "senior"),
        ("Senior Three", "9100000003", 65, "senior"),
        ("Regular One", "9100000004", 31, "regular"),
        ("Emergency One", "9100000005", 45, "emergency"),
    ]
    for name, phone, age, prio in walk_ins:
        r = client.post(
            "/api/queue/walk-in",
            json={
                "doctor_id": doc_id,
                "full_name": name,
                "phone": phone,
                "age": age,
                "gender": "Male",
                "priority_code": prio,
                "booked_date": today,
            },
            headers=rec_headers,
        )
        assert r.status_code in (200, 201), r.text

    queue = client.get(f"/api/queue/doctor/{doc_id}", headers=doc_headers).json()["waiting_queue"]
    order = [t["priority_code"] for t in queue]
    # Emergency first, then max 2 consecutive seniors before a regular slot
    assert order == ["emergency", "senior", "senior", "regular", "senior"], order


def test_consult_no_show_rejoin_handoff_and_tv_privacy(client: TestClient):
    today = date.today().isoformat()
    rec_headers = _headers(_login(client, "reception@mediq.local", "Staff@123")["access_token"])
    meera = _login(client, "meera@mediq.local", "Doctor@123")
    doc_id = meera["user"]["doctor_id"]
    doc_headers = _headers(meera["access_token"])

    created = []
    for idx in range(1, 4):
        r = client.post(
            "/api/queue/walk-in",
            json={
                "doctor_id": doc_id,
                "full_name": f"Walkin {idx}",
                "phone": f"920000000{idx}",
                "age": 25 + idx,
                "gender": "Other",
                "priority_code": "regular",
                "booked_date": today,
            },
            headers=rec_headers,
        )
        assert r.status_code in (200, 201), r.text
        created.append(r.json())

    # Call P1 -> No-Show -> Rejoin behind skip_offset
    call1 = client.post(f"/api/queue/doctor/{doc_id}/call-next", headers=doc_headers)
    assert call1.status_code == 200
    p1_id = call1.json()["called_token"]["id"]
    assert p1_id == created[0]["id"]

    ns = client.post(f"/api/queue/token/{p1_id}/no-show", headers=doc_headers)
    assert ns.status_code == 200

    rejoin = client.post(f"/api/queue/token/{p1_id}/rejoin", headers=rec_headers)
    assert rejoin.status_code == 200
    assert rejoin.json()["queue_position"] == 3

    # Call P2 -> Start -> Complete with Lab handoff
    call2 = client.post(f"/api/queue/doctor/{doc_id}/call-next", headers=doc_headers)
    assert call2.status_code == 200
    p2_id = call2.json()["called_token"]["id"]
    assert p2_id == created[1]["id"]

    assert client.post(f"/api/queue/token/{p2_id}/start", headers=doc_headers).status_code == 200
    done = client.post(
        f"/api/queue/token/{p2_id}/complete",
        json={"handoff_stage": "lab", "notes": "CBC ordered"},
        headers=doc_headers,
    )
    assert done.status_code == 200
    assert done.json()["rolling_avg_mins"] > 0

    # Public TV board hides personal details and shows Lab counter call
    disp = client.get("/api/display")
    assert disp.status_code == 200
    disp_data = disp.json()
    board_text = str(disp_data["boards"])
    assert "patient_name" not in board_text
    assert "patient_phone" not in board_text
    assert any(h["care_stage"] == "lab" for h in disp_data["ancillary_calls"])

    # Advance Lab -> Pharmacy -> Completed
    assert client.post(f"/api/queue/token/{p2_id}/complete-stage?next_stage=pharmacy", headers=rec_headers).status_code == 200
    assert client.post(f"/api/queue/token/{p2_id}/complete-stage?next_stage=completed", headers=rec_headers).status_code == 200


def test_delay_leave_blocking_and_admin_exports(client: TestClient):
    today = date.today().isoformat()
    leave_date = (date.today() + timedelta(days=2)).isoformat()

    admin_headers = _headers(_login(client, "admin@mediq.local", "Admin@123")["access_token"])
    ananya = _login(client, "ananya@mediq.local", "Doctor@123")
    doc_id = ananya["user"]["doctor_id"]
    doc_headers = _headers(ananya["access_token"])
    pat_headers = _headers(_login(client, "patient@mediq.local", "Patient@123")["access_token"])

    # Delay broadcast and clear
    assert client.post(f"/api/queue/doctor/{doc_id}/delay", json={"delay_mins": 15}, headers=doc_headers).status_code == 200
    assert client.post(f"/api/queue/doctor/{doc_id}/delay", json={"delay_mins": 0}, headers=doc_headers).status_code == 200

    # Schedule leave and verify booking is blocked
    lv = client.post(
        "/api/admin/leaves",
        json={"doctor_id": doc_id, "leave_date": leave_date, "reason": "Conference"},
        headers=admin_headers,
    )
    assert lv.status_code in (200, 201), lv.text
    leave_id = lv.json().get("id")
    if leave_id is None:
        leaves = client.get("/api/admin/leaves", headers=admin_headers).json()
        leave_id = next(l["id"] for l in leaves if l["doctor_id"] == doc_id and l["leave_date"] == leave_date)

    docs_on_leave = client.get(f"/api/doctors?booked_date={leave_date}").json()
    target = next(d for d in docs_on_leave if d["id"] == doc_id)
    assert target["on_leave"]

    blocked = client.post(
        "/api/tokens/book",
        json={"doctor_id": doc_id, "booked_date": leave_date},
        headers=pat_headers,
    )
    assert blocked.status_code in (400, 409)

    assert client.delete(f"/api/admin/leaves/{leave_id}", headers=admin_headers).status_code == 200

    # Analytics & CSV export
    analytics = client.get(f"/api/admin/analytics?booked_date={today}", headers=admin_headers)
    assert analytics.status_code == 200
    assert "kpis" in analytics.json()

    csv_res = client.get(f"/api/admin/export-csv?booked_date={today}", headers=admin_headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers.get("content-type", "")