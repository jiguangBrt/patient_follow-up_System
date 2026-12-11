from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from test_accounts_clinical import PASSWORD, auth
from test_accounts_clinical import env as account_env  # noqa: F401
from test_patient_profile import intake_payload, profile_request, published_notice
from test_team_permissions import grant, team  # noqa: F401

from patient_follow_up_system.models import (
    AccountEvent,
    PatientIntakeLink,
    PatientIntakeSubmission,
    User,
)


def test_admin_generates_login_names_for_every_role_and_accounts_can_login(account_env):
    client, factory, ids = account_env
    admin = auth(client, "admin")
    created = []
    for role in ("doctor", "student", "patient"):
        response = client.post(
            "/admin/accounts",
            headers=admin,
            json={
                "display_name": f"虚构自动{role}",
                "password": PASSWORD,
                "role": role,
                "mentor_doctor_id": ids["doctor"] if role == "student" else None,
            },
        )
        assert response.status_code == 201, response.text
        account = response.json()
        assert account["username"]
        assert account["mentor_doctor_id"] == (ids["doctor"] if role == "student" else None)
        assert client.post(
            "/auth/login", json={"username": account["username"], "password": PASSWORD}
        ).status_code == 200
        created.append(account)
    listed = client.get("/admin/accounts", headers=admin).json()
    assert {item["username"] for item in created} <= {item["username"] for item in listed}
    with factory() as db:
        events = db.scalars(select(AccountEvent).where(AccountEvent.action == "create")).all()
        assert {event.target_id for event in events} >= {item["id"] for item in created}


def test_generated_username_collision_is_retried_without_user_input(account_env, monkeypatch):
    client, _, _ = account_env
    admin = auth(client, "admin")
    usernames = iter(("doctor", "doc_retry_success"))
    monkeypatch.setattr(
        "patient_follow_up_system.account_service.generate_username",
        lambda role: next(usernames),
    )
    response = client.post(
        "/admin/accounts",
        headers=admin,
        json={"display_name": "虚构冲突重试", "password": PASSWORD, "role": "doctor"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["username"] == "doc_retry_success"
    assert auth(client, "doc_retry_success")


def test_password_change_invalidates_old_token_and_requires_new_password(account_env):
    client, factory, ids = account_env
    old_headers = auth(client, "doctor")
    response = client.post(
        "/auth/password",
        headers=old_headers,
        json={"current_password": PASSWORD, "new_password": "Changed-test-2026!"},
    )
    assert response.status_code == 200, response.text
    assert "password" not in response.text
    assert client.get("/auth/me", headers=old_headers).status_code == 401
    assert client.post(
        "/auth/login", json={"username": "doctor", "password": PASSWORD}
    ).status_code == 401
    new_login = client.post(
        "/auth/login", json={"username": "doctor", "password": "Changed-test-2026!"}
    )
    assert new_login.status_code == 200
    new_headers = {"Authorization": "Bearer " + new_login.json()["access_token"]}
    assert client.get("/auth/me", headers=new_headers).status_code == 200
    with factory() as db:
        user = db.get(User, ids["doctor"])
        assert user.credential_version == 1
        assert user.password_hash != "Changed-test-2026!"
        assert db.scalar(select(AccountEvent).where(AccountEvent.action == "password_change"))


def test_admin_and_owner_password_resets_are_scoped_and_invalidate_tokens(account_env):
    client, _, ids = account_env
    patient_headers = auth(client, "patient")
    other_doctor = auth(client, "other_doctor")
    denied = client.post(
        f"/patients/{ids['patient_record']}/account/password",
        headers=other_doctor,
        json={"password": "Other-doctor-reset-2026!"},
    )
    assert denied.status_code == 404
    owner = auth(client, "doctor")
    reset = client.post(
        f"/patients/{ids['patient_record']}/account/password",
        headers=owner,
        json={"password": "Owner-reset-2026!"},
    )
    assert reset.status_code == 200, reset.text
    assert client.get("/auth/me", headers=patient_headers).status_code == 401
    assert client.post(
        "/auth/login", json={"username": "patient", "password": PASSWORD}
    ).status_code == 401
    assert client.post(
        "/auth/login", json={"username": "patient", "password": "Owner-reset-2026!"}
    ).status_code == 200

    doctor_headers = auth(client, "doctor")
    admin = auth(client, "admin")
    reset = client.post(
        f"/admin/accounts/{ids['doctor']}/password",
        headers=admin,
        json={"password": "Admin-reset-2026!"},
    )
    assert reset.status_code == 200, reset.text
    assert "password_hash" not in reset.json() and "password" not in reset.json()
    assert client.get("/auth/me", headers=doctor_headers).status_code == 401
    assert client.post(
        "/auth/login", json={"username": "doctor", "password": "Admin-reset-2026!"}
    ).status_code == 200
    assert client.post(
        f"/admin/accounts/{ids['patient']}/password",
        headers=other_doctor,
        json={"password": "Not-allowed-2026!"},
    ).status_code == 403


def test_patient_lifecycle_formal_archive_restore_and_permission(account_env):
    client, _, ids = account_env
    doctor = auth(client, "doctor")
    created = client.post("/patients", headers=doctor, json={"display_name": "虚构生命周期"})
    assert created.status_code == 201
    patient = created.json()
    assert patient["lifecycle_status"] == "incomplete"
    path = f"/patients/{patient['id']}/profile-records"
    draft = client.post(path, headers=doctor, json=profile_request())
    assert draft.status_code == 201, draft.text
    assert client.get(f"/patients/{patient['id']}", headers=doctor).json()["lifecycle_status"] == "incomplete"
    confirmed = client.post(
        path,
        headers=doctor,
        json=profile_request(status="confirmed", base_version=1),
    )
    assert confirmed.status_code == 201, confirmed.text
    assert client.get(f"/patients/{patient['id']}", headers=doctor).json()["lifecycle_status"] == "active"
    assert client.post(
        f"/patients/{patient['id']}/lifecycle",
        headers=auth(client, "other_doctor"),
        json={"action": "archive"},
    ).status_code == 404
    archived = client.post(
        f"/patients/{patient['id']}/lifecycle",
        headers=doctor,
        json={"action": "archive", "reason": "虚构测试归档"},
    )
    assert archived.status_code == 200 and archived.json()["lifecycle_status"] == "archived"
    assert client.post(path, headers=doctor, json=profile_request()).status_code == 409
    events = client.get(f"/patients/{patient['id']}/events", headers=doctor).json()
    assert events[0]["action"] == "archive" and events[0]["details"]["reason"] == "虚构测试归档"
    restored = client.post(
        f"/patients/{patient['id']}/lifecycle", headers=doctor, json={"action": "restore"}
    )
    assert restored.status_code == 200 and restored.json()["lifecycle_status"] == "active"
    assert client.get(f"/patients/{patient['id']}/events", headers=doctor).json()[0]["action"] == "restore"


def test_duplicate_requires_complete_identity_and_explicit_keep(account_env):
    client, _, _ = account_env
    doctor = auth(client, "doctor")
    patients = [
        client.post("/patients", headers=doctor, json={"display_name": f"虚构查重{index}"}).json()
        for index in range(3)
    ]
    first_path = f"/patients/{patients[0]['id']}/profile-records"
    assert client.post(first_path, headers=doctor, json=profile_request(status="confirmed")).status_code == 201
    incomplete = client.post(
        f"/patients/{patients[1]['id']}/profile-records",
        headers=doctor,
        json=profile_request(basic={**profile_request()["basic"], "phone": "13800009999"}),
    )
    assert incomplete.status_code == 201, incomplete.text
    duplicate_path = f"/patients/{patients[2]['id']}/profile-records"
    warning = client.post(duplicate_path, headers=doctor, json=profile_request())
    assert warning.status_code == 409
    assert warning.json()["detail"]["code"] == "possible_duplicate"
    assert warning.json()["detail"]["candidates"][0]["id"] == patients[0]["id"]
    kept = client.post(
        duplicate_path,
        headers=doctor,
        json=profile_request(duplicate_acknowledged=True),
    )
    assert kept.status_code == 201, kept.text
    events = client.get(f"/patients/{patients[2]['id']}/events", headers=doctor).json()
    assert events[0]["action"] == "duplicate_keep"
    assert events[0]["details"]["candidate_ids"] == [patients[0]["id"]]


def test_public_intake_duplicate_warning_does_not_disclose_other_record(account_env):
    client, factory, ids = account_env
    doctor = auth(client, "doctor")
    assert client.post(
        f"/patients/{ids['patient_record']}/profile-records",
        headers=doctor,
        json=profile_request(status="confirmed"),
    ).status_code == 201
    notice_id = published_notice(factory)
    qr = client.post("/intake-links", headers=doctor).json()
    payload = intake_payload(
        qr,
        profile_request()["basic"],
        notice_id,
        date_of_birth="2000-05",
        phone="13800000001",
    )
    warning = client.post("/intake-submissions", json=payload)
    assert warning.status_code == 409
    assert warning.json()["detail"]["code"] == "possible_duplicate"
    assert "candidates" not in warning.json()["detail"]
    kept = client.post(
        "/intake-submissions", json={**payload, "duplicate_acknowledged": True}
    )
    assert kept.status_code == 201, kept.text
    assert "duplicate_candidate_ids" not in kept.json()


def test_qr_rotation_revokes_old_token_and_preserves_prefill_review_audit(account_env):
    client, factory, ids = account_env
    doctor = auth(client, "doctor")
    patient_id = ids["patient_record"]
    saved = client.post(
        f"/patients/{patient_id}/profile-records",
        headers=doctor,
        json=profile_request(status="confirmed"),
    )
    assert saved.status_code == 201, saved.text
    notice_id = published_notice(factory)
    old_qr = client.post(f"/patients/{patient_id}/intake-link", headers=doctor).json()
    old_status = client.post("/intake-links/status", json={"intake_token": old_qr["intake_token"]})
    assert old_status.json()["profile"]["phone"] == "13800000001"
    assert client.post(
        f"/patients/{patient_id}/intake-link/rotate",
        headers=auth(client, "other_doctor"),
    ).status_code == 404
    new_qr = client.post(f"/patients/{patient_id}/intake-link/rotate", headers=doctor).json()
    assert new_qr["intake_token"] != old_qr["intake_token"]
    assert client.post(
        "/intake-links/status", json={"intake_token": old_qr["intake_token"]}
    ).json()["state"] == "unavailable"
    old_payload = intake_payload(old_qr, saved.json()["basic"], notice_id)
    assert client.post("/intake-submissions", json=old_payload).status_code == 410
    new_status = client.post("/intake-links/status", json={"intake_token": new_qr["intake_token"]})
    assert new_status.json()["profile"]["date_of_birth"] == "2000-05"
    new_payload = intake_payload(new_qr, saved.json()["basic"], notice_id)
    submitted = client.post("/intake-submissions", json=new_payload)
    assert submitted.status_code == 201, submitted.text
    assert client.post(
        f"/intake-submissions/{submitted.json()['id']}/review",
        headers=doctor,
        json={"action": "approve"},
    ).status_code == 200
    events = client.get(f"/intake-links/{new_qr['id']}/events", headers=doctor).json()
    assert [event["action"] for event in events] == ["create", "rotate"]
    assert events[-1]["previous_token_digest"] != events[-1]["token_digest"]
    client.post(f"/intake-links/{new_qr['id']}/revoke", headers=doctor)
    assert client.post(
        "/intake-links/status", json={"intake_token": new_qr["intake_token"]}
    ).json()["state"] == "revoked"
    rotated = client.post(f"/patients/{patient_id}/intake-link/rotate", headers=doctor).json()
    assert rotated["state"] == "available"
    assert [
        event["action"]
        for event in client.get(f"/intake-links/{new_qr['id']}/events", headers=doctor).json()
    ] == ["create", "rotate", "revoke", "rotate"]


def test_profile_base_version_rejects_stale_second_tab(account_env):
    client, _, ids = account_env
    doctor = auth(client, "doctor")
    path = f"/patients/{ids['patient_record']}/profile-records"
    first = client.post(path, headers=doctor, json=profile_request(base_version=0))
    assert first.status_code == 201, first.text
    stale = client.post(path, headers=doctor, json=profile_request(base_version=0))
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "version_conflict"
    assert stale.json()["detail"]["current_version"] == 1
    records = client.get(path, headers=doctor).json()
    assert records["current_version"] == 1 and len(records["records"]) == 1


def test_patient_rename_synchronizes_only_bound_patient_account(account_env):
    client, factory, ids = account_env
    doctor = auth(client, "doctor")
    original_names = {}
    with factory() as db:
        for user_id in (ids["doctor"], ids["other_doctor"], ids["patient"]):
            original_names[user_id] = db.get(User, user_id).display_name
    response = client.post(
        f"/patients/{ids['patient_record']}/profile-records",
        headers=doctor,
        json=profile_request(basic={**profile_request()["basic"], "display_name": "虚构同步姓名"}),
    )
    assert response.status_code == 201, response.text
    with factory() as db:
        assert db.get(User, ids["patient"]).display_name == "虚构同步姓名"
        assert db.get(User, ids["doctor"]).display_name == original_names[ids["doctor"]]
        assert db.get(User, ids["other_doctor"]).display_name == original_names[ids["other_doctor"]]


def test_student_review_uses_role_neutral_reviewer_identity(team):
    client, factory, ids, doctor, student, student_id = team
    assert grant(team, is_permanent=True, can_review=True).status_code == 201
    with factory() as db:
        link = PatientIntakeLink(
            token_digest="student-reviewer-link",
            created_by_doctor_id=ids["doctor"],
            patient_id=ids["patient_record"],
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        db.add(link)
        db.flush()
        submission = PatientIntakeSubmission(
            intake_link_id=link.id,
            submission_digest="student-reviewer-submission",
            display_name="虚构学生审核",
            sex="未说明",
            date_of_birth="1980-01",
            phone="13800000001",
            operator_relationship="本人",
            notice_version="1",
        )
        db.add(submission)
        db.commit()
        submission_id = submission.id
    reviewed = client.post(
        f"/intake-submissions/{submission_id}/review",
        headers=student,
        json={"action": "approve"},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["reviewed_by_id"] == student_id
    with factory() as db:
        stored = db.get(PatientIntakeSubmission, submission_id)
        assert stored.reviewed_by_id == student_id
        assert stored.reviewed_by_doctor_id == student_id
