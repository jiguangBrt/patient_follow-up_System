import re
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from patient_follow_up_system.auth import get_current_user, require_roles
from patient_follow_up_system.database import get_db
from patient_follow_up_system.models import (
    Patient,
    PatientEvent,
    PatientIntakeSubmission,
    PatientStatus,
    User,
    UserRole,
)
from patient_follow_up_system.permissions import require_patient
from patient_follow_up_system.profile_models import PatientProfileRecord
from patient_follow_up_system.profile_options import (
    DIET_OPTIONS,
    DRINKING_FREQUENCIES,
    ETHNICITIES,
    region_label,
    valid_region,
)

router = APIRouter()
SHANGHAI = ZoneInfo("Asia/Shanghai")
BIRTH_PATTERN = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$")
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def today():
    return datetime.now(SHANGHAI).date()


def birth_parts(value):
    match = BIRTH_PATTERN.fullmatch(value)
    if not match:
        raise ValueError("出生日期格式应为 YYYY-MM 或 YYYY-MM-DD")
    year, month, day = (int(part) if part else None for part in match.groups())
    try:
        date(year, month, day or 1)
    except ValueError as exc:
        raise ValueError("出生日期不是有效日期") from exc
    return year, month, day


def validate_birth_date(value, on=None):
    value = value.strip()
    year, month, day = birth_parts(value)
    if date(year, month, day or 1) > (on or today()):
        raise ValueError("出生日期不能晚于记录日期")
    return value


def validate_month(value):
    if value is None:
        return None
    if not MONTH_PATTERN.fullmatch(value):
        raise ValueError("时间格式应为 YYYY-MM")
    try:
        datetime.strptime(value, "%Y-%m")
    except ValueError as exc:
        raise ValueError("时间不是有效月份") from exc
    return value


def optional_text(value):
    if value is None:
        return None
    value = value.strip()
    return value or None


class BasicProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=100)
    sex: Literal["未说明", "男", "女"] = "未说明"
    date_of_birth: str
    phone: str = Field(min_length=1, max_length=30)
    height_cm: StrictInt | None = Field(default=None, gt=0, lt=250)
    weight_jin: StrictInt | None = Field(default=None, gt=0, lt=1000)
    ethnicity: str = "未说明"
    province_code: str | None = Field(default=None, pattern=r"^\d{6}$")
    city_code: str | None = Field(default=None, pattern=r"^\d{6}$")
    district_code: str | None = Field(default=None, pattern=r"^\d{6}$")
    address_detail: str | None = Field(default=None, max_length=300)
    occupation: str | None = Field(default=None, max_length=100)
    education: str | None = Field(default=None, max_length=100)

    @field_validator("display_name", "phone")
    @classmethod
    def required_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("姓名和手机号不能为空")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def valid_birth(cls, value):
        return validate_birth_date(value)

    @field_validator("ethnicity")
    @classmethod
    def valid_ethnicity(cls, value):
        if value not in (*ETHNICITIES, "未说明"):
            raise ValueError("民族选项不正确")
        return value

    @field_validator("address_detail", "occupation", "education")
    @classmethod
    def blank_is_unknown(cls, value):
        return optional_text(value)

    @model_validator(mode="after")
    def check_region(self):
        if not valid_region(self.model_dump()):
            raise ValueError("居住地区层级不完整或选项不正确")
        return self


class LifestyleProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    smoking: Literal["未知/待确认", "从不", "既往吸烟", "当前吸烟"] = "未知/待确认"
    cigarettes_per_day: StrictInt | None = Field(default=None, gt=0)
    smoking_years: StrictInt | None = Field(default=None, ge=0)
    quit_smoking_month: str | None = None
    drinking: Literal["未知/待确认", "从不饮酒", "近期戒酒", "偶尔", "经常"] = "未知/待确认"
    drinking_frequency: Literal["几乎每天", "每周3-5次", "每周1-2次", "每月1-2次", "更少"] | None = None
    alcohol_amount: str | None = Field(default=None, max_length=200)
    drinking_years: StrictInt | None = Field(default=None, ge=0)
    quit_drinking_month: str | None = None
    diet: list[str] = Field(default_factory=list)
    diet_other: str | None = Field(default=None, max_length=300)
    sleep_quality: Literal["未知/待确认", "质量佳", "一般", "差"] = "未知/待确认"
    sleep_hours: StrictInt | None = Field(default=None, ge=0, le=24)
    sleep_start: str | None = None
    sleep_end: str | None = None

    @field_validator("quit_smoking_month", "quit_drinking_month")
    @classmethod
    def valid_quit_month(cls, value):
        return validate_month(value)

    @field_validator("alcohol_amount", "diet_other")
    @classmethod
    def blank_is_unknown(cls, value):
        return optional_text(value)

    @field_validator("diet")
    @classmethod
    def valid_diet(cls, value):
        if any(item not in DIET_OPTIONS for item in value) or len(set(value)) != len(value):
            raise ValueError("饮食选项不正确或重复")
        return value

    @field_validator("sleep_start", "sleep_end")
    @classmethod
    def valid_sleep_time(cls, value):
        if value is not None and not TIME_PATTERN.fullmatch(value):
            raise ValueError("睡眠时间格式应为 HH:MM")
        return value

    @model_validator(mode="after")
    def check_followups(self):
        smoking_fields = ("cigarettes_per_day", "smoking_years", "quit_smoking_month")
        values = [getattr(self, key) for key in smoking_fields]
        if self.smoking in ("未知/待确认", "从不") and any(value is not None for value in values):
            raise ValueError("未知或从不吸烟时不能填写吸烟追问")
        if self.smoking == "既往吸烟" and any(value is None for value in values):
            raise ValueError("既往吸烟需要填写每日支数、吸烟年数和戒烟月份")
        if self.smoking == "当前吸烟" and (self.cigarettes_per_day is None or self.smoking_years is None or self.quit_smoking_month is not None):
            raise ValueError("当前吸烟需要填写每日支数和吸烟年数，不填写戒烟月份")

        drinking_fields = ("drinking_frequency", "alcohol_amount", "drinking_years", "quit_drinking_month")
        values = [getattr(self, key) for key in drinking_fields]
        if self.drinking in ("未知/待确认", "从不饮酒") and any(value is not None for value in values):
            raise ValueError("未知或从不饮酒时不能填写饮酒追问")
        if self.drinking == "近期戒酒" and any(value is None for value in values):
            raise ValueError("近期戒酒需要填写频率、每次量、饮酒年数和戒酒月份")
        if self.drinking in ("偶尔", "经常") and (any(value is None for value in values[:3]) or self.quit_drinking_month is not None):
            raise ValueError("偶尔或经常饮酒需要填写频率、每次量和饮酒年数，不填写戒酒月份")
        if ("其他" in self.diet) != (self.diet_other is not None):
            raise ValueError("选择其他饮食时必须填写说明，未选择时不能保留说明")
        if (self.sleep_start is None) != (self.sleep_end is None):
            raise ValueError("睡眠时间的入睡和起床时间需同时填写或同时保持未知")
        return self


class ProfileRecordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recorded_on: date
    basic: BasicProfile
    lifestyle: LifestyleProfile
    status: Literal["draft", "confirmed"] = "draft"
    base_version: int | None = Field(default=None, ge=0)
    duplicate_acknowledged: bool = False

    @model_validator(mode="after")
    def check_record_dates(self):
        if self.recorded_on > today():
            raise ValueError("档案记录日期不能晚于今天")
        validate_birth_date(self.basic.date_of_birth, self.recorded_on)
        record_month = self.recorded_on.isoformat()[:7]
        for value in (self.lifestyle.quit_smoking_month, self.lifestyle.quit_drinking_month):
            if value and value > record_month:
                raise ValueError("戒烟或戒酒月份不能晚于档案记录月份")
        return self


def default_lifestyle():
    return LifestyleProfile().model_dump()


def default_basic(patient, submission=None):
    return {
        "display_name": submission.display_name if submission else patient.display_name,
        "sex": submission.sex if submission else "未说明",
        "date_of_birth": submission.date_of_birth if submission else None,
        "phone": submission.phone if submission else None,
        "height_cm": None,
        "weight_jin": None,
        "ethnicity": "未说明",
        "province_code": None,
        "city_code": None,
        "district_code": None,
        "address_detail": None,
        "occupation": None,
        "education": None,
    }


def calculated_age(date_of_birth, recorded_on):
    if not date_of_birth:
        return None
    year, month, day = birth_parts(date_of_birth)
    birthday = date(year, month, day or 1)
    return recorded_on.year - birthday.year - ((recorded_on.month, recorded_on.day) < (birthday.month, birthday.day))


def calculated_bmi(basic):
    if basic.get("height_cm") is None or basic.get("weight_jin") is None:
        return None
    height_m = Decimal(basic["height_cm"]) / Decimal(100)
    weight_kg = Decimal(basic["weight_jin"]) / Decimal(2)
    return float((weight_kg / (height_m * height_m)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def record_response(row):
    basic = dict(row.basic)
    basic["age"] = calculated_age(basic.get("date_of_birth"), row.recorded_on)
    basic["bmi"] = calculated_bmi(basic)
    basic["region_label"] = region_label(basic)
    return {
        "id": row.id,
        "patient_id": row.patient_id,
        "version": row.version,
        "recorded_on": row.recorded_on,
        "basic": basic,
        "lifestyle": row.lifestyle,
        "source": row.source,
        "intake_submission_id": row.intake_submission_id,
        "operator_relationship": row.operator_relationship,
        "status": row.status,
        "created_by_id": row.created_by_id,
        "confirmed_by_id": row.confirmed_by_id,
        "confirmed_at": row.confirmed_at,
        "created_at": row.created_at,
        "legacy_incomplete": any(basic.get(key) in (None, "") for key in ("display_name", "date_of_birth", "phone")),
    }


def profile_payload(db, patient):
    rows = db.scalars(
        select(PatientProfileRecord)
        .where(PatientProfileRecord.patient_id == patient.id)
        .order_by(PatientProfileRecord.version.desc())
    ).all()
    initial = {
        "recorded_on": today(),
        "basic": default_basic(patient),
        "lifestyle": default_lifestyle(),
        "status": "draft",
        "version": None,
    }
    return {
        "records": [record_response(row) for row in rows],
        "initial": initial,
        "current_version": rows[0].version if rows else 0,
        "patient_status": patient.lifecycle_status,
        "options": {
            "ethnicities": ETHNICITIES,
            "diet": DIET_OPTIONS,
            "drinking_frequencies": DRINKING_FREQUENCIES,
        },
    }


def is_unknown_patient_name(value):
    return bool(value and value.startswith("未知用户_"))


def latest_profile_record(db, patient_id, exclude_intake_id=None):
    query = select(PatientProfileRecord).where(PatientProfileRecord.patient_id == patient_id)
    if exclude_intake_id is not None:
        query = query.where(
            (PatientProfileRecord.intake_submission_id != exclude_intake_id)
            | PatientProfileRecord.intake_submission_id.is_(None)
        )
    return db.scalar(query.order_by(PatientProfileRecord.version.desc()).limit(1))


def sync_patient_account_name(db, patient):
    if patient.patient_user_id is None:
        return
    account = db.get(User, patient.patient_user_id)
    if account and account.role == UserRole.PATIENT:
        account.display_name = patient.display_name


def find_duplicate_patients(
    db,
    *,
    responsible_doctor_id,
    display_name,
    date_of_birth,
    phone,
    exclude_patient_id=None,
):
    name = (display_name or "").strip()
    birth = (date_of_birth or "").strip()
    mobile = (phone or "").strip()
    if not name or not birth or not mobile:
        return []
    query = select(Patient).where(
        Patient.responsible_doctor_id == responsible_doctor_id,
        Patient.lifecycle_status != PatientStatus.ARCHIVED,
    )
    if exclude_patient_id is not None:
        query = query.where(Patient.id != exclude_patient_id)
    matches = []
    for candidate in db.scalars(query):
        if candidate.display_name.strip().casefold() != name.casefold():
            continue
        record = latest_profile_record(db, candidate.id)
        if not record:
            continue
        basic = record.basic
        if (
            (basic.get("date_of_birth") or "").strip() == birth
            and (basic.get("phone") or "").strip() == mobile
            and (basic.get("display_name") or "").strip().casefold() == name.casefold()
        ):
            matches.append(candidate)
    return matches


def duplicate_error(candidates, public=False):
    detail = {
        "code": "possible_duplicate",
        "message": "发现姓名、出生日期和手机号均相同的疑似重复档案，请核对；确认不是同一人后可明确保留。",
    }
    if not public:
        detail["candidates"] = [
            {
                "id": patient.id,
                "patient_code": patient.patient_code,
                "display_name": patient.display_name,
            }
            for patient in candidates
        ]
    return HTTPException(409, detail)


def intake_profile_changes(submission, basic):
    labels = {
        "display_name": "姓名",
        "sex": "性别",
        "date_of_birth": "出生日期",
        "phone": "手机号",
    }
    changes = []
    for key, label in labels.items():
        before = basic.get(key)
        after = getattr(submission, key)
        if before != after:
            changes.append({"field": key, "label": label, "before": before, "after": after})
    return changes


def append_intake_profile(db, submission, patient, reviewer):
    latest = latest_profile_record(db, patient.id)
    if latest and not intake_profile_changes(submission, latest.basic):
        patient.display_name = submission.display_name
        patient.lifecycle_status = PatientStatus.ACTIVE
        sync_patient_account_name(db, patient)
        return None
    created_at = submission.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    basic = dict(latest.basic) if latest else default_basic(patient, submission)
    for key in ("display_name", "sex", "date_of_birth", "phone"):
        basic[key] = getattr(submission, key)
    row = PatientProfileRecord(
        patient_id=patient.id,
        version=latest.version + 1 if latest else 1,
        recorded_on=created_at.astimezone(SHANGHAI).date(),
        basic=basic,
        lifestyle=dict(latest.lifestyle) if latest else default_lifestyle(),
        source="intake",
        intake_submission_id=submission.id,
        operator_relationship=submission.operator_relationship,
        status="confirmed",
        created_by_id=submission.submitted_by_user_id,
        confirmed_by_id=reviewer.id,
        confirmed_at=submission.reviewed_at,
        created_at=submission.created_at,
    )
    patient.display_name = submission.display_name
    patient.lifecycle_status = PatientStatus.ACTIVE
    sync_patient_account_name(db, patient)
    db.add(row)
    return row


@router.get("/patients/{patient_id}/profile-records")
def read_profile_records(
    patient_id: int,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT))],
):
    response.headers["Cache-Control"] = "no-store"
    return profile_payload(db, require_patient(db, patient_id, user))


@router.post("/patients/{patient_id}/profile-records", status_code=201)
def save_profile_record(
    patient_id: int,
    request: ProfileRecordRequest,
    http_request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT))],
):
    response.headers["Cache-Control"] = "no-store"
    operation = "review" if request.status == "confirmed" else "edit"
    patient = require_patient(db, patient_id, user, operation)
    db.execute(update(Patient).where(Patient.id == patient_id).values(id=Patient.id))
    db.expire_all()
    user = get_current_user(http_request.headers.get("authorization", "").removeprefix("Bearer "), db)
    patient = require_patient(db, patient_id, user, operation)
    version = db.scalar(
        select(func.max(PatientProfileRecord.version)).where(PatientProfileRecord.patient_id == patient_id)
    ) or 0
    if request.base_version is not None and request.base_version != version:
        raise HTTPException(
            409,
            {
                "code": "version_conflict",
                "message": "档案已有新版本，请刷新后核对再保存。",
                "current_version": version,
            },
        )
    duplicates = find_duplicate_patients(
        db,
        responsible_doctor_id=patient.responsible_doctor_id,
        display_name=request.basic.display_name,
        date_of_birth=request.basic.date_of_birth,
        phone=request.basic.phone,
        exclude_patient_id=patient.id,
    )
    if duplicates and not request.duplicate_acknowledged:
        raise duplicate_error(duplicates)
    if duplicates:
        db.add(
            PatientEvent(
                patient_id=patient.id,
                actor_id=user.id,
                action="duplicate_keep",
                details={"candidate_ids": [item.id for item in duplicates]},
            )
        )
    confirmed = request.status == "confirmed"
    row = PatientProfileRecord(
        patient_id=patient_id,
        version=version + 1,
        recorded_on=request.recorded_on,
        basic=request.basic.model_dump(),
        lifestyle=request.lifestyle.model_dump(),
        source="staff",
        status=request.status,
        created_by_id=user.id,
        confirmed_by_id=user.id if confirmed else None,
        confirmed_at=datetime.now(UTC) if confirmed else None,
    )
    patient.display_name = request.basic.display_name
    if confirmed:
        patient.lifecycle_status = PatientStatus.ACTIVE
    sync_patient_account_name(db, patient)
    db.add(row)
    db.commit()
    db.refresh(row)
    return record_response(row)
