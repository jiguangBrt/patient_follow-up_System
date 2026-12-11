import base64
from datetime import UTC, datetime, timedelta
import hashlib

import pytest
from sqlalchemy import select
from test_accounts_clinical import auth, png_bytes
from test_accounts_clinical import env as account_env  # noqa: F401 -- shared fixture
from test_team_permissions import grant, team  # noqa: F401 -- shared fixtures

from patient_follow_up_system.models import (
    Patient,
    PatientIntakeLink,
    PatientIntakeSubmission,
    PatientNoticeVersion,
)
from patient_follow_up_system.patient_profile import calculated_age, calculated_bmi
from patient_follow_up_system.profile_models import PatientProfileRecord


def basic(**changes):
    value = {
        "display_name": "虚构完整患者",
        "sex": "女",
        "date_of_birth": "2000-05",
        "phone": "13800000001",
        "height_cm": 170,
        "weight_jin": 130,
        "ethnicity": "汉族",
        "province_code": "110000",
        "city_code": "110000",
        "district_code": "110108",
        "address_detail": "虚构街道 1 号",
        "occupation": "虚构职业",
        "education": "虚构文化程度",
    }
    value.update(changes)
    return value


def lifestyle(**changes):
    value = {
        "smoking": "当前吸烟",
        "cigarettes_per_day": 10,
        "smoking_years": 5,
        "quit_smoking_month": None,
        "drinking": "偶尔",
        "drinking_frequency": "每周1-2次",
        "alcohol_amount": "虚构每次量",
        "drinking_years": 6,
        "quit_drinking_month": None,
        "diet": ["清淡", "其他"],
        "diet_other": "虚构其他饮食",
        "sleep_quality": "一般",
        "sleep_hours": 8,
        "sleep_start": "23:30",
        "sleep_end": "06:30",
    }
    value.update(changes)
    return value


def profile_request(**changes):
    value = {
        "recorded_on": "2026-05-01",
        "basic": basic(),
        "lifestyle": lifestyle(),
        "status": "draft",
    }
    value.update(changes)
    return value


def test_complete_profile_round_trip_versions_derived_values_and_patient_scope(account_env):
    client, factory, ids = account_env
    doctor = auth(client)
    patient_id = ids["patient_record"]
    response = client.post(
        f"/patients/{patient_id}/profile-records", headers=doctor, json=profile_request()
    )
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["version"] == 1
    assert saved["basic"]["age"] == 26
    assert saved["basic"]["bmi"] == 22.5
    assert saved["basic"]["region_label"] == "北京市 海淀区"
    assert saved["source"] == "staff" and saved["created_by_id"] == ids["doctor"]
    assert saved["status"] == "draft" and saved["confirmed_by_id"] is None
    assert saved["lifestyle"]["sleep_start"] == "23:30"
    assert saved["lifestyle"]["sleep_end"] == "06:30"
    with factory() as db:
        assert db.get(Patient, patient_id).display_name == "虚构完整患者"

    patient_headers = auth(client, "patient")
    read = client.get(f"/patients/{patient_id}/profile-records", headers=patient_headers)
    assert read.status_code == 200
    assert read.headers["Cache-Control"] == "no-store"
    assert read.json()["records"][0]["basic"] == saved["basic"]
    assert len(read.json()["options"]["ethnicities"]) == 56
    assert client.post(
        f"/patients/{patient_id}/profile-records", headers=patient_headers, json=profile_request()
    ).status_code == 403
    assert client.get(
        f"/patients/{patient_id}/profile-records", headers=auth(client, "other_doctor")
    ).status_code == 404

    second = profile_request(
        recorded_on="2026-06-15",
        basic=basic(display_name="虚构第二版", date_of_birth="2000-05-16", height_cm=None, weight_jin=None),
        lifestyle=lifestyle(
            smoking="未知/待确认", cigarettes_per_day=None, smoking_years=None,
            drinking="从不饮酒", drinking_frequency=None, alcohol_amount=None, drinking_years=None,
            diet=[], diet_other=None, sleep_quality="未知/待确认", sleep_hours=None,
            sleep_start=None, sleep_end=None,
        ),
        status="confirmed",
    )
    confirmed = client.post(
        f"/patients/{patient_id}/profile-records", headers=doctor, json=second
    )
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["version"] == 2
    assert confirmed.json()["basic"]["age"] == 26
    assert confirmed.json()["basic"]["bmi"] is None
    assert confirmed.json()["confirmed_by_id"] == ids["doctor"]
    records = client.get(f"/patients/{patient_id}/profile-records", headers=doctor).json()["records"]
    assert [row["version"] for row in records] == [2, 1]
    assert records[1]["lifestyle"]["diet"] == ["清淡", "其他"]
    assert records[1]["basic"]["height_cm"] == 170


def test_unknown_profile_is_explicit_and_does_not_infer_values(account_env):
    client, _, ids = account_env
    response = client.post(
        f"/patients/{ids['patient_record']}/profile-records",
        headers=auth(client),
        json=profile_request(
            basic=basic(
                sex="未说明", height_cm=None, weight_jin=None, ethnicity="未说明",
                province_code=None, city_code=None, district_code=None,
                address_detail=None, occupation=None, education=None,
            ),
            lifestyle={
                "smoking": "未知/待确认",
                "drinking": "未知/待确认",
                "diet": [],
                "sleep_quality": "未知/待确认",
            },
        ),
    )
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["basic"]["bmi"] is None
    assert saved["basic"]["region_label"] == "未说明"
    assert saved["lifestyle"]["smoking"] == "未知/待确认"
    assert saved["lifestyle"]["cigarettes_per_day"] is None
    assert saved["lifestyle"]["drinking"] == "未知/待确认"
    assert saved["lifestyle"]["diet"] == [] and saved["lifestyle"]["diet_other"] is None
    assert saved["lifestyle"]["sleep_hours"] is None
    assert saved["lifestyle"]["sleep_start"] is None and saved["lifestyle"]["sleep_end"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"smoking": "从不"},
        {"smoking": "既往吸烟", "quit_smoking_month": None},
        {"smoking": "当前吸烟", "quit_smoking_month": "2025-01"},
        {"drinking": "近期戒酒", "quit_drinking_month": None},
        {"drinking": "经常", "quit_drinking_month": "2025-01"},
        {"diet": ["其他"], "diet_other": None},
        {"diet": ["清淡"], "diet_other": "不应保留"},
        {"sleep_start": None},
        {"sleep_end": None},
    ],
)
def test_confirmed_conditional_followups_reject_contradictions(account_env, changes):
    client, _, ids = account_env
    response = client.post(
        f"/patients/{ids['patient_record']}/profile-records",
        headers=auth(client),
        json=profile_request(lifestyle=lifestyle(**changes)),
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    "basic_changes",
    [
        {"phone": ""},
        {"date_of_birth": "2000-02-30"},
        {"height_cm": 250},
        {"weight_jin": 1000},
        {"district_code": "130102"},
        {"ethnicity": "未确认民族"},
    ],
)
def test_basic_profile_validates_required_units_and_options(account_env, basic_changes):
    client, _, ids = account_env
    response = client.post(
        f"/patients/{ids['patient_record']}/profile-records",
        headers=auth(client),
        json=profile_request(basic=basic(**basic_changes)),
    )
    assert response.status_code == 422, response.text


def test_age_uses_first_day_for_month_only_and_bmi_uses_jin():
    assert calculated_age("2000-05", datetime(2026, 4, 30).date()) == 25
    assert calculated_age("2000-05", datetime(2026, 5, 1).date()) == 26
    assert calculated_age("2000-05-16", datetime(2026, 5, 15).date()) == 25
    assert calculated_age("2000-05-16", datetime(2026, 5, 16).date()) == 26
    assert calculated_bmi({"height_cm": 170, "weight_jin": 130}) == 22.5
    assert calculated_bmi({"height_cm": None, "weight_jin": 130}) is None


def test_student_view_edit_review_permissions_are_independent(team):
    client, _, ids, doctor, student, _ = team
    patient_id = ids["patient_record"]
    assert client.get(f"/patients/{patient_id}/profile-records", headers=student).status_code == 404
    assert grant(team).status_code == 201
    assert client.get(f"/patients/{patient_id}/profile-records", headers=student).status_code == 200
    assert client.post(
        f"/patients/{patient_id}/profile-records", headers=student, json=profile_request()
    ).status_code == 404
    assert grant(team, can_edit=True).status_code == 201
    draft = client.post(
        f"/patients/{patient_id}/profile-records", headers=student, json=profile_request()
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["status"] == "draft"
    assert client.post(
        f"/patients/{patient_id}/profile-records", headers=student,
        json=profile_request(status="confirmed"),
    ).status_code == 404
    assert grant(team, can_edit=True, can_review=True).status_code == 201
    confirmed = client.post(
        f"/patients/{patient_id}/profile-records", headers=student,
        json=profile_request(status="confirmed"),
    )
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["created_by_id"] == confirmed.json()["confirmed_by_id"]
    assert client.get(f"/patients/{ids['other_record']}/profile-records", headers=student).status_code == 404


def test_intake_approval_creates_source_linked_confirmed_profile(account_env):
    client, factory, ids = account_env
    with factory() as db:
        link = PatientIntakeLink(
            token_digest="profile-intake-link-digest",
            created_by_doctor_id=ids["doctor"],
            patient_id=ids["patient_record"],
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        db.add(link)
        db.flush()
        submission = PatientIntakeSubmission(
            intake_link_id=link.id,
            submission_digest="profile-intake-submission-digest",
            display_name="虚构扫码患者",
            sex="男",
            date_of_birth="1980-02",
            phone="13800000002",
            operator_relationship="家属协助",
            notice_version="1.0",
            status="pending",
        )
        db.add(submission)
        db.commit()
        submission_id = submission.id
    approved = client.post(
        f"/intake-submissions/{submission_id}/review", headers=auth(client), json={"action": "approve"}
    )
    assert approved.status_code == 200, approved.text
    records = client.get(
        f"/patients/{ids['patient_record']}/profile-records", headers=auth(client)
    ).json()["records"]
    assert len(records) == 1
    assert records[0]["source"] == "intake"
    assert records[0]["intake_submission_id"] == submission_id
    assert records[0]["operator_relationship"] == "家属协助"
    assert records[0]["basic"]["phone"] == "13800000002"
    assert records[0]["basic"]["date_of_birth"] == "1980-02"
    assert records[0]["status"] == "confirmed"
    assert records[0]["lifestyle"]["smoking"] == "未知/待确认"
    assert client.post(
        f"/intake-submissions/{submission_id}/review", headers=auth(client), json={"action": "approve"}
    ).status_code == 200
    with factory() as db:
        assert len(db.scalars(select(PatientProfileRecord)).all()) == 1


def test_region_allows_known_city_with_unknown_district(account_env):
    client, _, ids = account_env
    response = client.post(
        f"/patients/{ids['patient_record']}/profile-records",
        headers=auth(client),
        json=profile_request(basic=basic(district_code=None)),
    )
    assert response.status_code == 201, response.text
    assert response.json()["basic"]["district_code"] is None
    assert response.json()["basic"]["region_label"] == "北京市"


def published_notice(factory):
    content = "虚构患者须知"
    with factory() as db:
        notice = PatientNoticeVersion(
            notice_key="patient-intake-notice",
            version="1.0",
            title="虚构患者须知",
            content=content,
            content_sha256=hashlib.sha256(content.encode()).hexdigest(),
            status="published",
            published_at=datetime.now(UTC),
            effective_at=datetime.now(UTC),
        )
        db.add(notice)
        db.commit()
        return notice.id


def intake_payload(qr, patient, notice_id, **changes):
    value = {
        "intake_token": qr["intake_token"],
        "submission_key": "patient-profile-change-submission-001",
        "display_name": patient["display_name"],
        "sex": "男",
        "date_of_birth": "2001-06",
        "phone": "13900000002",
        "operator_relationship": "本人",
        "notice_version_id": notice_id,
        "consent_given": True,
    }
    value.update(changes)
    return value


def test_intake_prefills_formal_profile_and_approval_appends_patient_changes(account_env):
    client, factory, ids = account_env
    doctor = auth(client)
    patient_id = ids["patient_record"]
    notice_id = published_notice(factory)
    original = client.post(
        f"/patients/{patient_id}/profile-records", headers=doctor, json=profile_request()
    )
    assert original.status_code == 201, original.text
    original = original.json()
    qr = client.post(f"/patients/{patient_id}/intake-link", headers=doctor).json()
    status = client.post("/intake-links/status", json={"intake_token": qr["intake_token"]})
    assert status.status_code == 200, status.text
    prefilled = status.json()["profile"]
    assert prefilled["display_name"] == original["basic"]["display_name"]
    assert prefilled["sex"] == "女"
    assert prefilled["date_of_birth"] == "2000-05"
    assert prefilled["phone"] == "13800000001"

    payload = intake_payload(qr, original["basic"], notice_id)
    submitted = client.post("/intake-submissions", json=payload)
    assert submitted.status_code == 201, submitted.text
    changes = {item["label"]: item for item in submitted.json()["profile_changes"]}
    assert changes["性别"] == {"field": "sex", "label": "性别", "before": "女", "after": "男"}
    assert changes["出生日期"]["before"] == "2000-05"
    assert changes["出生日期"]["after"] == "2001-06"
    assert changes["手机号"]["before"] == "13800000001"
    assert changes["手机号"]["after"] == "13900000002"
    listed = client.get("/intake-submissions", headers=doctor).json()[0]
    assert {item["label"] for item in listed["profile_changes"]} == {"性别", "出生日期", "手机号"}

    approved = client.post(
        f"/intake-submissions/{submitted.json()['id']}/review", headers=doctor, json={"action": "approve"}
    )
    assert approved.status_code == 200, approved.text
    assert {item["label"] for item in approved.json()["profile_changes"]} == {"性别", "出生日期", "手机号"}
    records = client.get(f"/patients/{patient_id}/profile-records", headers=doctor).json()["records"]
    assert [row["version"] for row in records] == [2, 1]
    assert records[0]["source"] == "intake"
    assert records[0]["basic"]["sex"] == "男"
    assert records[0]["basic"]["date_of_birth"] == "2001-06"
    assert records[0]["basic"]["phone"] == "13900000002"
    assert records[0]["basic"]["height_cm"] == 170
    assert records[0]["lifestyle"] == original["lifestyle"]
    assert records[1]["basic"]["sex"] == "女" and records[1]["basic"]["phone"] == "13800000001"

    supplement = intake_payload(
        qr,
        original["basic"],
        notice_id,
        submission_key="patient-profile-unchanged-document-001",
        document_name="fictional.png",
        document_mime_type="image/png",
        document_base64=base64.b64encode(png_bytes()).decode(),
    )
    supplement = client.post("/intake-submissions", json=supplement)
    assert supplement.status_code == 201, supplement.text
    assert supplement.json()["has_existing_profile"] is True
    assert supplement.json()["profile_changes"] == []
    assert client.post(
        f"/intake-submissions/{supplement.json()['id']}/review", headers=doctor, json={"action": "approve"}
    ).status_code == 200
    records = client.get(f"/patients/{patient_id}/profile-records", headers=doctor).json()["records"]
    assert [row["version"] for row in records] == [2, 1]


def test_unknown_patient_name_is_editable_by_patient_and_replaced_on_approval(account_env):
    client, factory, ids = account_env
    doctor = auth(client)
    patient_id = ids["patient_record"]
    notice_id = published_notice(factory)
    with factory() as db:
        patient = db.get(Patient, patient_id)
        patient.display_name = "未知用户_2026-12-10 10:00:00"
        db.commit()
    qr = client.post(f"/patients/{patient_id}/intake-link", headers=doctor).json()
    status = client.post("/intake-links/status", json={"intake_token": qr["intake_token"]})
    assert status.json()["locked_name"] is None
    payload = intake_payload(
        qr,
        {"display_name": "虚构患者真实姓名"},
        notice_id,
        display_name="虚构患者真实姓名",
    )
    submitted = client.post("/intake-submissions", json=payload)
    assert submitted.status_code == 201, submitted.text
    assert client.post(
        f"/intake-submissions/{submitted.json()['id']}/review", headers=doctor, json={"action": "approve"}
    ).status_code == 200
    with factory() as db:
        assert db.get(Patient, patient_id).display_name == "虚构患者真实姓名"
    record = client.get(f"/patients/{patient_id}/profile-records", headers=doctor).json()["records"][0]
    assert record["version"] == 1
    assert record["basic"]["display_name"] == "虚构患者真实姓名"
    assert record["source"] == "intake"
