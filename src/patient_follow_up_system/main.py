import base64
import binascii
import hashlib
import os
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from openai import APIError, OpenAI
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from patient_follow_up_system.account_service import (
    create_user_account,
    update_user_password,
)
from patient_follow_up_system.accounts import PasswordReset, router as accounts_router
from patient_follow_up_system.auth import (
    authenticate_user,
    create_access_token,
    get_current_user,
    require_env,
    require_roles,
    verify_password,
)
from patient_follow_up_system.clinical import router as clinical_router
from patient_follow_up_system.database import get_db
from patient_follow_up_system.invitations import (
    MAX_FAILED_VERIFICATION_ATTEMPTS,
    InvitationState,
    digest_invitation_token,
    generate_invitation_token,
    generate_verification_code,
    hash_verification_code,
    invitation_qr_svg,
    invitation_state,
    verify_verification_code,
)
from patient_follow_up_system.link_urls import patient_link_token, public_base_url
from patient_follow_up_system.models import (
    Encounter,
    Patient,
    PatientDemoConsent,
    PatientDocument,
    PatientEvent,
    PatientIntakeLink,
    PatientIntakeLinkEvent,
    PatientIntakeSubmission,
    PatientInvitation,
    PatientNoticeVersion,
    PatientStatus,
    User,
    UserRole,
)
from patient_follow_up_system.patient_profile import (
    append_intake_profile,
    duplicate_error,
    find_duplicate_patients,
    intake_profile_changes,
    is_unknown_patient_name,
    latest_profile_record,
    router as patient_profile_router,
    validate_birth_date,
)
from patient_follow_up_system.patient_workspace import (
    router as patient_workspace_router,
)
from patient_follow_up_system.permissions import (
    intake_scope,
    patient_permissions,
    patient_scope,
    require_patient,
)
from patient_follow_up_system.team import router as team_router
from patient_follow_up_system.onboarding import router as onboarding_router
from patient_follow_up_system.web_pages import page_response

load_dotenv()

app = FastAPI(
    title="Patient Follow-up System MVP",
    version="0.1.0",
)
web_root = Path(__file__).resolve().parent / "web"
app.mount("/static", StaticFiles(directory=web_root), name="static")

app.include_router(accounts_router)
app.include_router(team_router)
app.include_router(patient_workspace_router)
app.include_router(patient_profile_router)
app.include_router(clinical_router)
app.include_router(onboarding_router)


class HealthResponse(BaseModel):
    status: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class ChatResponse(BaseModel):
    answer: str
    model: str


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)
    role: UserRole | Literal["team"] | None = None


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    expires_in: int


class UserResponse(BaseModel):
    id: int
    username: str
    display_name: str
    role: UserRole


class RoleDemoResponse(BaseModel):
    message: str
    username: str
    role: UserRole


class PatientCreateRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)


class PatientLifecycleRequest(BaseModel):
    action: Literal["archive", "restore"]
    reason: str | None = Field(default=None, max_length=500)


class PatientResponse(BaseModel):
    id: int
    patient_code: str
    display_name: str
    is_bound: bool
    lifecycle_status: PatientStatus
    created_at: datetime
    permissions: list[str] = Field(default_factory=list)


class EncounterCreateRequest(BaseModel):
    occurred_at: datetime
    display_label: str = Field(min_length=1, max_length=100)

    @field_validator("occurred_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone offset")
        return value


class EncounterResponse(BaseModel):
    id: int
    encounter_code: str
    patient_id: int
    occurred_at: datetime
    display_label: str
    created_at: datetime


class InvitationCreateRequest(BaseModel):
    encounter_id: int | None = Field(default=None, ge=1)
    expires_in_minutes: int = Field(default=60, ge=5, le=10080)
    max_uses: int = Field(default=1, ge=1, le=10)


class InvitationCreateResponse(BaseModel):
    id: int
    invitation_token: str
    verification_code: str
    invitation_url: str
    qr_svg: str
    created_at: datetime
    expires_at: datetime
    max_uses: int
    used_count: int
    state: InvitationState


class InvitationTokenRequest(BaseModel):
    invitation_token: str = Field(min_length=20, max_length=128)


class InvitationStatusResponse(BaseModel):
    state: InvitationState


class IntakeStatusResponse(InvitationStatusResponse):
    locked_name: str | None = None
    profile: dict | None = None
    submission_status: str | None = None
    submitted_at: datetime | None = None
    review_note: str | None = None


class InvitationBindRequest(BaseModel):
    invitation_token: str = Field(min_length=20, max_length=128)
    verification_code: str = Field(
        pattern=r"^(?:\d{6}|[23456789A-HJ-NP-Z]{8})$"
    )


class InvitationBindResponse(BaseModel):
    bound: bool
    already_bound: bool


class InvitationRegisterRequest(InvitationBindRequest):
    password: str = Field(min_length=8, max_length=128)


class InvitationRegisterResponse(BaseModel):
    username: str
    access_token: str
    token_type: str
    expires_in: int
    patient: PatientResponse


class InvitationRevokeResponse(BaseModel):
    id: int
    state: InvitationState


class IntakeLinkCreateResponse(BaseModel):
    id: int
    intake_token: str
    intake_url: str
    qr_svg: str
    expires_at: datetime | None
    display_name: str | None = None
    state: InvitationState = InvitationState.AVAILABLE


class IntakeTokenRequest(BaseModel):
    intake_token: str = Field(min_length=20, max_length=128)


class IntakeSubmissionRequest(IntakeTokenRequest):
    submission_key: str = Field(min_length=20, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)
    sex: str = Field(pattern=r"^(男|女|未说明)$")
    date_of_birth: str = Field(min_length=7, max_length=10)
    phone: str = Field(min_length=1, max_length=30)
    operator_relationship: str = Field(pattern=r"^(本人|家属协助)$")

    @field_validator("date_of_birth")
    @classmethod
    def valid_birth_date(cls, value):
        return validate_birth_date(value)

    @field_validator("display_name", "phone")
    @classmethod
    def nonblank_intake_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("姓名和手机号不能为空")
        return value
    notice_version_id: int = Field(ge=1)
    consent_given: bool
    duplicate_acknowledged: bool = False
    document_name: str | None = Field(default=None, min_length=1, max_length=255)
    document_mime_type: str | None = Field(
        default=None, pattern=r"^(image/jpeg|image/png|application/pdf)$"
    )
    document_base64: str | None = Field(
        default=None, min_length=4, max_length=11_000_000
    )


class IntakeSubmissionResponse(BaseModel):
    id: int
    display_name: str
    sex: str
    date_of_birth: str
    phone: str | None
    operator_relationship: str
    status: str
    created_at: datetime
    created_patient_id: int | None
    notice_version: str | None
    has_document: bool
    permissions: list[str] = Field(default_factory=list)
    extraction_status: str
    consented_at: datetime | None = None
    consent_is_legacy_incomplete: bool = False
    has_existing_profile: bool = False
    profile_changes: list[dict] = Field(default_factory=list)
    patient_lifecycle_status: PatientStatus | None = None
    reviewed_by_id: int | None = None


class PatientNoticeResponse(BaseModel):
    id: int
    notice_key: str
    version: str
    title: str
    content: str
    content_sha256: str
    effective_at: datetime


class PatientDocumentCreateRequest(BaseModel):
    event_date: date
    display_label: str = Field(min_length=1, max_length=100)
    patient_note: str | None = Field(default=None, max_length=500)
    notice_version_id: int = Field(ge=1)
    consent_given: bool
    document_name: str = Field(min_length=1, max_length=255)
    document_mime_type: str = Field(pattern=r"^(image/jpeg|image/png|application/pdf)$")
    document_base64: str = Field(min_length=4, max_length=11_000_000)


class PatientDocumentReviewRequest(BaseModel):
    action: str = Field(pattern=r"^(approve|reject)$")
    confirmed_event_date: date | None = None
    confirmed_label: str | None = Field(default=None, max_length=100)
    doctor_summary: str | None = Field(default=None, max_length=1000)


class PatientDocumentResponse(BaseModel):
    id: int
    patient_id: int
    event_date: date
    display_label: str
    patient_note: str | None
    original_name: str
    mime_type: str
    size_bytes: int
    review_status: str
    extraction_status: str
    confirmed_event_date: date | None
    confirmed_label: str | None
    doctor_summary: str | None
    consented_at: datetime
    notice_version: str
    reviewed_at: datetime | None
    reviewed_by_id: int | None = None
    created_at: datetime


class DoctorNoticeResponse(PatientNoticeResponse):
    status: str
    published_at: datetime


class IntakeReviewRequest(BaseModel):
    action: str = Field(pattern=r"^(approve|reject)$")
    review_note: str | None = Field(default=None, max_length=500)


def app_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def model_client() -> OpenAI:
    return OpenAI(
        base_url=app_env("MODEL_BASE_URL"),
        api_key=app_env("MODEL_API_KEY"),
        timeout=60.0,
    )


def user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
    )


def role_demo_response(user: User, message: str) -> RoleDemoResponse:
    return RoleDemoResponse(
        message=message,
        username=user.username,
        role=user.role,
    )


def patient_response(patient: Patient) -> PatientResponse:
    return PatientResponse(
        id=patient.id,
        patient_code=patient.patient_code,
        display_name=patient.display_name,
        is_bound=patient.patient_user_id is not None,
        lifecycle_status=patient.lifecycle_status,
        created_at=as_utc(patient.created_at),
    )


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def utc_for_sqlite(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def encounter_response(encounter: Encounter) -> EncounterResponse:
    return EncounterResponse(
        id=encounter.id,
        encounter_code=encounter.encounter_code,
        patient_id=encounter.patient_id,
        occurred_at=as_utc(encounter.occurred_at),
        display_label=encounter.display_label,
        created_at=as_utc(encounter.created_at),
    )


def invitation_create_response(
    invitation: PatientInvitation,
    invitation_token: str,
    verification_code: str,
    base_url: str,
) -> InvitationCreateResponse:
    invitation_url = f"{base_url.rstrip('/')}/invite#token={invitation_token}"
    return InvitationCreateResponse(
        id=invitation.id,
        invitation_token=invitation_token,
        verification_code=verification_code,
        invitation_url=invitation_url,
        qr_svg=invitation_qr_svg(invitation_url),
        created_at=as_utc(invitation.created_at),
        expires_at=as_utc(invitation.expires_at),
        max_uses=invitation.max_uses,
        used_count=invitation.used_count,
        state=InvitationState.AVAILABLE,
    )


def invitation_by_token(
    db: Session,
    invitation_token: str,
) -> PatientInvitation | None:
    if not invitation_token or len(invitation_token) > 128:
        return None
    return db.scalar(
        select(PatientInvitation).where(
            PatientInvitation.token_digest
            == digest_invitation_token(invitation_token)
        )
    )


def unavailable_invitation() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Invitation is unavailable.",
    )


def accessible_patient_or_404(
    db: Session,
    patient_id: int,
    current_user: User,
    operation: str = "view",
) -> Patient:
    return require_patient(db, patient_id, current_user, operation)


def current_patient_notice(db: Session, now: datetime | None = None) -> PatientNoticeVersion | None:
    current = now if now is not None and now.tzinfo is None else utc_for_sqlite(now or datetime.now(UTC))
    return db.scalar(
        select(PatientNoticeVersion)
        .where(
            PatientNoticeVersion.notice_key == "patient-intake-notice",
            PatientNoticeVersion.status == "published",
            PatientNoticeVersion.is_legacy_incomplete.is_(False),
            PatientNoticeVersion.published_at.is_not(None),
            PatientNoticeVersion.effective_at.is_not(None),
            PatientNoticeVersion.effective_at <= current,
            (PatientNoticeVersion.retired_at.is_(None) | (PatientNoticeVersion.retired_at > current)),
        )
        .order_by(PatientNoticeVersion.effective_at.desc(), PatientNoticeVersion.id.desc())
    )


def patient_document_response(
    document: PatientDocument,
    db: Session,
) -> PatientDocumentResponse:
    notice = db.get(PatientNoticeVersion, document.notice_version_id)
    return PatientDocumentResponse(
        id=document.id,
        patient_id=document.patient_id,
        event_date=document.event_date,
        display_label=document.display_label,
        patient_note=document.patient_note,
        original_name=document.original_name,
        mime_type=document.mime_type,
        size_bytes=document.size_bytes,
        review_status=document.review_status,
        extraction_status=document.extraction_status,
        confirmed_event_date=document.confirmed_event_date,
        confirmed_label=document.confirmed_label,
        doctor_summary=document.doctor_summary,
        consented_at=as_utc(document.consented_at),
        notice_version=notice.version if notice else "unknown",
        reviewed_at=as_utc(document.reviewed_at) if document.reviewed_at else None,
        reviewed_by_id=document.reviewed_by_id,
        created_at=as_utc(document.created_at),
    )


def decode_uploaded_document(
    document_base64: str,
    mime_type: str,
) -> tuple[bytes, str]:
    try:
        document_bytes = base64.b64decode(document_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Document data is invalid.") from exc
    if not document_bytes or len(document_bytes) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Document must be 8 MB or smaller.")
    signatures = {
        "image/jpeg": document_bytes.startswith(b"\xff\xd8\xff"),
        "image/png": document_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
        "application/pdf": document_bytes.startswith(b"%PDF-"),
    }
    if not signatures.get(mime_type, False):
        raise HTTPException(status_code=422, detail="Document type does not match its content.")
    suffix = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "application/pdf": ".pdf",
    }[mime_type]
    return document_bytes, suffix


def patient_upload_root() -> Path:
    return Path(os.getenv("PATIENT_UPLOAD_DIR", ".local/patient_uploads"))


def generate_record_code(db: Session, model: type, column, prefix: str) -> str:
    """Generate a non-identifying business code and avoid known collisions."""
    date_part = datetime.now(UTC).strftime("%Y%m%d")
    for _ in range(10):
        code = f"{prefix}-{date_part}-{secrets.token_hex(4).upper()}"
        if db.scalar(select(model.id).where(column == code)) is None:
            return code
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="暂时无法生成内部编号，请稍后重试。",
    )


def notice_response(notice: PatientNoticeVersion) -> PatientNoticeResponse:
    return PatientNoticeResponse(
        id=notice.id,
        notice_key=notice.notice_key,
        version=notice.version,
        title=notice.title,
        content=notice.content,
        content_sha256=notice.content_sha256,
        effective_at=as_utc(notice.effective_at),
    )


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/patient-notices/current", response_model=PatientNoticeResponse)
def read_current_patient_notice(
    db: Annotated[Session, Depends(get_db)],
) -> PatientNoticeResponse:
    notice = current_patient_notice(db)
    if notice is None:
        raise HTTPException(status_code=503, detail="当前没有可用的患者须知，请联系医护人员。")
    return notice_response(notice)


@app.get("/doctor/patient-notices/current", response_model=DoctorNoticeResponse)
def read_doctor_current_patient_notice(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT))],
) -> DoctorNoticeResponse:
    notice = current_patient_notice(db)
    if notice is None:
        raise HTTPException(status_code=404, detail="No current patient notice is available.")
    public = notice_response(notice)
    return DoctorNoticeResponse(
        **public.model_dump(),
        status=notice.status,
        published_at=as_utc(notice.published_at),
    )


@app.get("/", include_in_schema=False)
@app.get("/login", include_in_schema=False)
def login_page(request: Request) -> HTMLResponse:
    return page_response("login.html", request)


@app.get("/doctor", include_in_schema=False)
def doctor_page(request: Request) -> HTMLResponse:
    return page_response("doctor.html", request)


@app.get("/invite", include_in_schema=False)
def invitation_page(request: Request) -> HTMLResponse:
    return page_response("invite.html", request)


@app.get("/patient", include_in_schema=False)
def patient_page(request: Request) -> HTMLResponse:
    return page_response("patient.html", request)


@app.get("/intake", include_in_schema=False)
def intake_page(request: Request) -> HTMLResponse:
    return page_response("intake.html", request)


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    if os.getenv("MODEL_ENABLED", "true").lower() != "true":
        raise HTTPException(503, "当前试用部署未启用大模型服务。")
    model_name = app_env("MODEL_NAME")

    try:
        response = model_client().chat.completions.create(
            model=model_name,
            messages=[
                {
                    "role": "system",
                    "content": "你是患者随访系统的软件演示助手，不提供诊断或用药建议。",
                },
                {"role": "user", "content": request.message},
            ],
            temperature=0,
        )
    except APIError as exc:
        raise HTTPException(
            status_code=503,
            detail="Local model service is temporarily unavailable.",
        ) from exc

    answer = response.choices[0].message.content or ""
    return ChatResponse(answer=answer, model=model_name)


@app.post("/auth/login", response_model=TokenResponse)
def login(
    request: LoginRequest,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    user = authenticate_user(db, request.username, request.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    matches_entry = user.role in (UserRole.DOCTOR, UserRole.STUDENT) if request.role == "team" else user.role == request.role
    if request.role is not None and not matches_entry:
        role_name = {
            UserRole.PATIENT: "患者",
            UserRole.DOCTOR: "医生团队",
            UserRole.STUDENT: "医生团队",
            UserRole.ADMIN: "管理员",
        }[user.role]
        raise HTTPException(
            status_code=403,
            detail=f"这个账号属于{role_name}，请选择“{role_name}”后登录。",
        )

    expire_minutes = int(require_env("ACCESS_TOKEN_EXPIRE_MINUTES"))
    access_token = create_access_token(user.id, user.role, user.credential_version)
    user.last_login_at = utc_for_sqlite(datetime.now(UTC))
    db.commit()
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=expire_minutes * 60,
    )


@app.get("/auth/me", response_model=UserResponse)
def read_current_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    return user_response(current_user)


@app.post("/auth/password")
def change_own_password(
    request: PasswordChangeRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    if not verify_password(request.current_password, current_user.password_hash):
        raise HTTPException(400, "当前密码不正确。")
    update_user_password(
        db,
        actor=current_user,
        target=current_user,
        password=request.new_password,
        action="password_change",
    )
    db.commit()
    return {"changed": True}


@app.post(
    "/patients",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_patient(
    request: PatientCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR)),
    ],
) -> PatientResponse:
    patient = Patient(
        patient_code=generate_record_code(db, Patient, Patient.patient_code, "P"),
        display_name=request.display_name,
        responsible_doctor_id=current_user.id,
    )
    db.add(patient)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="系统生成患者编号时发生冲突，请重试。",
        ) from exc
    db.refresh(patient)
    return patient_response(patient)


@app.get("/patients", response_model=list[PatientResponse])
def list_patients(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT)),
    ],
) -> list[PatientResponse]:
    scope_condition = patient_scope(current_user)
    patients = db.scalars(
        select(Patient).where(scope_condition).order_by(Patient.id)
    ).all()
    output = []
    for patient in patients:
        info = patient_response(patient)
        info.permissions = patient_permissions(db, patient.id, current_user)
        output.append(info)
    return output


@app.get("/patients/{patient_id}", response_model=PatientResponse)
def read_patient(
    patient_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT)),
    ],
) -> PatientResponse:
    patient = accessible_patient_or_404(db, patient_id, current_user)
    return patient_response(patient)


@app.post("/patients/{patient_id}/lifecycle", response_model=PatientResponse)
def change_patient_lifecycle(
    patient_id: int,
    request: PatientLifecycleRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
):
    patient = accessible_patient_or_404(db, patient_id, current_user)
    now = utc_for_sqlite(datetime.now(UTC))
    if request.action == "archive":
        if patient.lifecycle_status != PatientStatus.ARCHIVED:
            patient.lifecycle_status = PatientStatus.ARCHIVED
            patient.archived_at = now
            patient.archived_by_id = current_user.id
            patient.archive_reason = request.reason.strip() if request.reason else None
            db.add(
                PatientEvent(
                    patient_id=patient.id,
                    actor_id=current_user.id,
                    action="archive",
                    details={"reason": patient.archive_reason},
                )
            )
    elif patient.lifecycle_status == PatientStatus.ARCHIVED:
        latest = latest_profile_record(db, patient.id)
        patient.lifecycle_status = (
            PatientStatus.ACTIVE
            if latest and latest.status == "confirmed"
            else PatientStatus.INCOMPLETE
        )
        db.add(
            PatientEvent(
                patient_id=patient.id,
                actor_id=current_user.id,
                action="restore",
                details={"previous_archive_reason": patient.archive_reason},
            )
        )
        patient.archived_at = None
        patient.archived_by_id = None
        patient.archive_reason = None
    db.commit()
    return patient_response(patient)


@app.get("/patients/{patient_id}/events")
def patient_lifecycle_events(
    patient_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT)),
    ],
):
    patient = accessible_patient_or_404(db, patient_id, current_user)
    rows = db.scalars(
        select(PatientEvent)
        .where(PatientEvent.patient_id == patient.id)
        .order_by(PatientEvent.id.desc())
    )
    return [
        {
            "id": row.id,
            "action": row.action,
            "actor_id": row.actor_id,
            "details": row.details,
            "created_at": as_utc(row.created_at),
        }
        for row in rows
    ]


@app.post("/patients/{patient_id}/account/password", response_model=PatientResponse)
def reset_patient_password(
    patient_id: int,
    request: PasswordReset,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
):
    patient = accessible_patient_or_404(db, patient_id, current_user)
    patient_user = db.get(User, patient.patient_user_id) if patient.patient_user_id else None
    if patient_user is None or patient_user.role != UserRole.PATIENT:
        raise HTTPException(404, "该患者尚未关联本人账号。")
    update_user_password(
        db,
        actor=current_user,
        target=patient_user,
        password=request.password,
        action="password_reset",
    )
    db.commit()
    return patient_response(patient)


@app.post(
    "/patients/{patient_id}/invitations",
    response_model=InvitationCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_patient_invitation(
    patient_id: int,
    request: InvitationCreateRequest,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR)),
    ],
) -> InvitationCreateResponse:
    patient = accessible_patient_or_404(db, patient_id, current_user)

    if request.encounter_id is not None:
        encounter = db.scalar(
            select(Encounter).where(
                Encounter.id == request.encounter_id,
                Encounter.patient_id == patient.id,
                Encounter.doctor_id == current_user.id,
            )
        )
        if encounter is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Encounter was not found in the allowed data scope.",
            )

    invitation_token = generate_invitation_token()
    verification_code = generate_verification_code()
    expires_at = datetime.now(UTC) + timedelta(
        minutes=request.expires_in_minutes
    )
    invitation = PatientInvitation(
        token_digest=digest_invitation_token(invitation_token),
        verification_code_hash=hash_verification_code(verification_code),
        patient_id=patient.id,
        encounter_id=request.encounter_id,
        created_by_doctor_id=current_user.id,
        expires_at=utc_for_sqlite(expires_at),
        max_uses=request.max_uses,
    )
    db.add(invitation)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invitation could not be created.",
        ) from exc
    db.refresh(invitation)
    return invitation_create_response(
        invitation,
        invitation_token,
        verification_code,
        public_base_url(http_request),
    )


@app.post(
    "/invitations/status",
    response_model=InvitationStatusResponse,
)
def read_invitation_status(
    request: InvitationTokenRequest,
    db: Annotated[Session, Depends(get_db)],
) -> InvitationStatusResponse:
    invitation = invitation_by_token(db, request.invitation_token)
    state = (
        InvitationState.UNAVAILABLE
        if invitation is None
        else invitation_state(invitation)
    )
    return InvitationStatusResponse(state=state)


@app.post(
    "/invitations/{invitation_id}/revoke",
    response_model=InvitationRevokeResponse,
)
def revoke_invitation(
    invitation_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR)),
    ],
) -> InvitationRevokeResponse:
    invitation = db.scalar(
        select(PatientInvitation).where(
            PatientInvitation.id == invitation_id,
            PatientInvitation.created_by_doctor_id == current_user.id,
        )
    )
    if invitation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation was not found in the allowed data scope.",
        )
    if invitation.revoked_at is None:
        invitation.revoked_at = utc_for_sqlite(datetime.now(UTC))
        db.commit()
    return InvitationRevokeResponse(
        id=invitation.id,
        state=InvitationState.REVOKED,
    )


@app.post(
    "/invitations/bind",
    response_model=InvitationBindResponse,
)
def bind_patient_invitation(
    request: InvitationBindRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.PATIENT)),
    ],
) -> InvitationBindResponse:
    invitation = invitation_by_token(db, request.invitation_token)
    if invitation is None:
        raise unavailable_invitation()

    patient = db.get(Patient, invitation.patient_id)
    if patient is None:
        raise unavailable_invitation()

    state = invitation_state(invitation)
    if state in {
        InvitationState.EXPIRED,
        InvitationState.REVOKED,
        InvitationState.LOCKED,
    }:
        raise unavailable_invitation()
    if state == InvitationState.EXHAUSTED:
        if patient.patient_user_id == current_user.id:
            return InvitationBindResponse(bound=True, already_bound=True)
        raise unavailable_invitation()

    if not verify_verification_code(
        request.verification_code,
        invitation.verification_code_hash,
    ):
        invitation.failed_verification_attempts += 1
        if (
            invitation.failed_verification_attempts
            >= MAX_FAILED_VERIFICATION_ATTEMPTS
        ):
            invitation.locked_at = utc_for_sqlite(datetime.now(UTC))
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation verification failed.",
        )

    existing_patient = db.scalar(
        select(Patient).where(Patient.patient_user_id == current_user.id)
    )
    if patient.patient_user_id not in (None, current_user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Patient profile cannot be bound to this account.",
        )
    if existing_patient is not None and existing_patient.id != patient.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account is already bound to another patient profile.",
        )

    already_bound = patient.patient_user_id == current_user.id
    patient.patient_user_id = current_user.id
    invitation.used_count += 1
    invitation.last_used_at = utc_for_sqlite(datetime.now(UTC))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Patient profile could not be bound.",
        ) from exc
    return InvitationBindResponse(
        bound=True,
        already_bound=already_bound,
    )


@app.post(
    "/invitations/register",
    response_model=InvitationRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_and_bind_patient_invitation(
    request: InvitationRegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> InvitationRegisterResponse:
    invitation = invitation_by_token(db, request.invitation_token)
    if invitation is None:
        raise unavailable_invitation()
    patient = db.get(Patient, invitation.patient_id)
    if patient is None:
        raise unavailable_invitation()
    if invitation_state(invitation) != InvitationState.AVAILABLE:
        raise unavailable_invitation()

    if not verify_verification_code(request.verification_code, invitation.verification_code_hash):
        invitation.failed_verification_attempts += 1
        if invitation.failed_verification_attempts >= MAX_FAILED_VERIFICATION_ATTEMPTS:
            invitation.locked_at = utc_for_sqlite(datetime.now(UTC))
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation verification failed.",
        )
    if patient.patient_user_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该患者档案已经关联账号，请使用已有账号登录。",
        )
    user = create_user_account(
        db,
        actor=None,
        display_name=patient.display_name,
        password=request.password,
        role=UserRole.PATIENT,
    )
    try:
        patient.patient_user_id = user.id
        invitation.used_count += 1
        invitation.last_used_at = utc_for_sqlite(datetime.now(UTC))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="账号创建或患者档案关联失败，请重试。",
        ) from exc
    db.refresh(patient)
    return InvitationRegisterResponse(
        username=user.username,
        access_token=create_access_token(user.id, user.role, user.credential_version),
        token_type="bearer",
        expires_in=int(require_env("ACCESS_TOKEN_EXPIRE_MINUTES")) * 60,
        patient=patient_response(patient),
    )


def intake_submission_response(
    submission: PatientIntakeSubmission,
    db: Session | None = None,
) -> IntakeSubmissionResponse:
    consent = None
    existing_profile = None
    target_patient = None
    if db is not None:
        consent = db.scalar(
            select(PatientDemoConsent).where(
                PatientDemoConsent.intake_submission_id == submission.id
            )
        )
        link = db.get(PatientIntakeLink, submission.intake_link_id)
        patient_id = submission.created_patient_id or link.patient_id
        if patient_id:
            target_patient = db.get(Patient, patient_id)
            existing_profile = latest_profile_record(db, patient_id, submission.id)
    return IntakeSubmissionResponse(
        id=submission.id,
        display_name=submission.display_name,
        sex=submission.sex,
        date_of_birth=submission.date_of_birth,
        phone=submission.phone,
        operator_relationship=submission.operator_relationship,
        status=submission.status,
        created_at=as_utc(submission.created_at),
        created_patient_id=submission.created_patient_id,
        notice_version=submission.notice_version,
        has_document=bool(submission.document_storage_name),
        extraction_status=submission.extraction_status,
        consented_at=(as_utc(consent.consented_at) if consent else None),
        consent_is_legacy_incomplete=(consent.is_legacy_incomplete if consent else False),
        has_existing_profile=existing_profile is not None,
        profile_changes=(
            intake_profile_changes(submission, existing_profile.basic)
            if existing_profile
            else []
        ),
        patient_lifecycle_status=(
            target_patient.lifecycle_status if target_patient else None
        ),
        reviewed_by_id=submission.reviewed_by_id,
    )


def intake_link_state(link: PatientIntakeLink) -> InvitationState:
    if link.revoked_at is not None:
        return InvitationState.REVOKED
    if link.patient_id is not None and link.access_nonce:
        return InvitationState.AVAILABLE
    if link.expires_at <= utc_for_sqlite(datetime.now(UTC)):
        return InvitationState.EXPIRED
    if link.used_count >= link.max_submissions:
        return InvitationState.EXHAUSTED
    return InvitationState.AVAILABLE


def patient_qr_response(link, patient, http_request):
    token = patient_link_token(link.access_nonce)
    url = f"{public_base_url(http_request)}/intake#token={token}"
    return IntakeLinkCreateResponse(
        id=link.id,
        intake_token=token,
        intake_url=url,
        qr_svg=invitation_qr_svg(url),
        expires_at=None,
        display_name=patient.display_name,
        state=intake_link_state(link),
    )


def record_intake_link_event(db, link, actor, action, previous_token_digest=None):
    db.add(
        PatientIntakeLinkEvent(
            intake_link_id=link.id,
            actor_id=actor.id,
            action=action,
            previous_token_digest=previous_token_digest,
            token_digest=link.token_digest,
        )
    )


@app.post("/patients/{patient_id}/intake-link", response_model=IntakeLinkCreateResponse)
def patient_intake_link(
    patient_id: int,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
):
    patient = accessible_patient_or_404(db, patient_id, current_user)
    if patient.lifecycle_status == PatientStatus.ARCHIVED:
        raise HTTPException(409, "已归档档案不能生成或轮换普通补录二维码。")
    link = db.scalar(
        select(PatientIntakeLink).where(PatientIntakeLink.patient_id == patient.id)
    )
    if link is None:
        nonce = secrets.token_urlsafe(32)
        link = PatientIntakeLink(
            patient_id=patient.id,
            access_nonce=nonce,
            token_digest=digest_invitation_token(patient_link_token(nonce)),
            created_by_doctor_id=current_user.id,
            expires_at=datetime(9999, 1, 1),
        )
        db.add(link)
        try:
            db.flush()
            record_intake_link_event(db, link, current_user, "create")
            db.commit()
        except IntegrityError:
            db.rollback()
            link = db.scalar(
                select(PatientIntakeLink).where(
                    PatientIntakeLink.patient_id == patient.id
                )
            )
            if link is None:
                raise HTTPException(409, "生成二维码发生冲突，请重试。")
    return patient_qr_response(link, patient, http_request)


@app.post("/patients/{patient_id}/intake-link/rotate", response_model=IntakeLinkCreateResponse)
def rotate_patient_intake_link(
    patient_id: int,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
):
    patient = accessible_patient_or_404(db, patient_id, current_user)
    if patient.lifecycle_status == PatientStatus.ARCHIVED:
        raise HTTPException(409, "已归档档案不能生成或轮换普通补录二维码。")
    link = db.scalar(
        select(PatientIntakeLink).where(PatientIntakeLink.patient_id == patient.id)
    )
    if link is None:
        return patient_intake_link(patient_id, http_request, db, current_user)
    db.execute(
        update(PatientIntakeLink)
        .where(PatientIntakeLink.id == link.id)
        .values(used_count=PatientIntakeLink.used_count)
    )
    db.refresh(link)
    previous_digest = link.token_digest
    nonce = secrets.token_urlsafe(32)
    link.access_nonce = nonce
    link.token_digest = digest_invitation_token(patient_link_token(nonce))
    link.revoked_at = None
    link.used_count = 0
    record_intake_link_event(db, link, current_user, "rotate", previous_digest)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "二维码轮换发生冲突，请重试。") from exc
    return patient_qr_response(link, patient, http_request)


@app.get(
    "/patients/{patient_id}/intake-submissions",
    response_model=list[IntakeSubmissionResponse],
)
def patient_intake_submissions(
    patient_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
):
    accessible_patient_or_404(db, patient_id, current_user)
    rows = db.scalars(
        select(PatientIntakeSubmission)
        .join(
            PatientIntakeLink,
            PatientIntakeSubmission.intake_link_id == PatientIntakeLink.id,
        )
        .where(PatientIntakeLink.patient_id == patient_id)
        .order_by(PatientIntakeSubmission.id.desc())
    ).all()
    return [intake_submission_response(row, db) for row in rows]


@app.post("/intake-links", response_model=IntakeLinkCreateResponse, status_code=201)
def create_intake_link(
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
) -> IntakeLinkCreateResponse:
    token = generate_invitation_token()
    expires_at = datetime.now(UTC) + timedelta(days=7)
    link = PatientIntakeLink(
        token_digest=digest_invitation_token(token),
        created_by_doctor_id=current_user.id,
        expires_at=utc_for_sqlite(expires_at),
    )
    db.add(link)
    db.flush()
    record_intake_link_event(db, link, current_user, "create")
    db.commit()
    db.refresh(link)
    url = f"{public_base_url(http_request)}/intake#token={token}"
    return IntakeLinkCreateResponse(
        id=link.id,
        intake_token=token,
        intake_url=url,
        qr_svg=invitation_qr_svg(url),
        expires_at=as_utc(link.expires_at),
    )


def latest_patient_submission(db: Session, link_id: int):
    # Historical duplicate requests may exist; an unresolved request takes priority.
    return db.scalar(
        select(PatientIntakeSubmission)
        .where(PatientIntakeSubmission.intake_link_id == link_id)
        .order_by(
            (PatientIntakeSubmission.status == "pending").desc(),
            PatientIntakeSubmission.id.desc(),
        )
    )


@app.post("/intake-links/status", response_model=IntakeStatusResponse)
def read_intake_link_status(
    request: IntakeTokenRequest,
    db: Annotated[Session, Depends(get_db)],
) -> IntakeStatusResponse:
    link = db.scalar(
        select(PatientIntakeLink).where(
            PatientIntakeLink.token_digest
            == digest_invitation_token(request.intake_token)
        )
    )
    if link is None:
        return IntakeStatusResponse(state=InvitationState.UNAVAILABLE)
    state = intake_link_state(link)
    if state != InvitationState.AVAILABLE:
        return IntakeStatusResponse(state=state)
    patient = db.get(Patient, link.patient_id) if link.patient_id else None
    latest = latest_patient_submission(db, link.id) if patient else None
    profile = None
    if patient:
        formal = latest_profile_record(db, patient.id)
        if formal:
            profile = {
                "display_name": (
                    None
                    if is_unknown_patient_name(formal.basic.get("display_name"))
                    else formal.basic.get("display_name")
                ),
                "sex": formal.basic.get("sex") or "未说明",
                "date_of_birth": formal.basic.get("date_of_birth") or "",
                "phone": formal.basic.get("phone") or "",
                "operator_relationship": formal.operator_relationship or "本人",
                "has_document": False,
            }
        if latest:
            profile = {
                "display_name": latest.display_name,
                "sex": latest.sex,
                "date_of_birth": latest.date_of_birth,
                "phone": latest.phone,
                "operator_relationship": latest.operator_relationship,
                "has_document": bool(latest.document_storage_name),
            }
    return IntakeStatusResponse(
        state=state,
        locked_name=(
            patient.display_name
            if patient and not is_unknown_patient_name(patient.display_name)
            else None
        ),
        submission_status=latest.status if latest else None,
        submitted_at=as_utc(latest.created_at) if latest else None,
        review_note=latest.review_note if latest else None,
        profile=profile,
    )


@app.post("/intake-links/{link_id}/revoke", response_model=InvitationRevokeResponse)
def revoke_intake_link(
    link_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
) -> InvitationRevokeResponse:
    link = db.scalar(select(PatientIntakeLink).where(PatientIntakeLink.id == link_id, PatientIntakeLink.created_by_doctor_id == current_user.id))
    if link is None:
        raise HTTPException(status_code=404, detail="Intake link was not found in the allowed data scope.")
    if link.revoked_at is None:
        link.revoked_at = utc_for_sqlite(datetime.now(UTC))
        record_intake_link_event(db, link, current_user, "revoke")
        db.commit()
    return InvitationRevokeResponse(id=link.id, state=InvitationState.REVOKED)


@app.get("/intake-links/{link_id}/events")
def intake_link_events(
    link_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR))],
):
    link = db.scalar(
        select(PatientIntakeLink).where(
            PatientIntakeLink.id == link_id,
            PatientIntakeLink.created_by_doctor_id == current_user.id,
        )
    )
    if link is None:
        raise HTTPException(404, "Intake link was not found in the allowed data scope.")
    rows = db.scalars(
        select(PatientIntakeLinkEvent)
        .where(PatientIntakeLinkEvent.intake_link_id == link.id)
        .order_by(PatientIntakeLinkEvent.id)
    )
    return [
        {
            "action": row.action,
            "actor_id": row.actor_id,
            "previous_token_digest": row.previous_token_digest,
            "token_digest": row.token_digest,
            "created_at": as_utc(row.created_at),
        }
        for row in rows
    ]


@app.post("/intake-submissions", response_model=IntakeSubmissionResponse, status_code=201)
def submit_intake(
    request: IntakeSubmissionRequest,
    db: Annotated[Session, Depends(get_db)],
) -> IntakeSubmissionResponse:
    link = db.scalar(select(PatientIntakeLink).where(PatientIntakeLink.token_digest == digest_invitation_token(request.intake_token)))
    now = utc_for_sqlite(datetime.now(UTC))
    if link is None:
        raise unavailable_invitation()
    # Serialize submissions on the link, including SQLite where FOR UPDATE is ignored.
    # The value does not change; the write lock lasts until commit or rollback.
    db.execute(
        update(PatientIntakeLink)
        .where(PatientIntakeLink.id == link.id)
        .values(used_count=PatientIntakeLink.used_count)
    )
    db.refresh(link)
    if intake_link_state(link) != InvitationState.AVAILABLE:
        raise unavailable_invitation()
    patient = db.get(Patient, link.patient_id) if link.patient_id else None
    if (
        patient
        and request.display_name != patient.display_name
        and not is_unknown_patient_name(patient.display_name)
    ):
        raise HTTPException(422, "患者姓名由医生设定，不能修改。")
    submission_digest = digest_invitation_token(request.intake_token + ":" + request.submission_key)
    existing = db.scalar(select(PatientIntakeSubmission).where(PatientIntakeSubmission.submission_digest == submission_digest))
    if existing is not None:
        return intake_submission_response(existing, db)
    if patient and patient.lifecycle_status == PatientStatus.ARCHIVED:
        raise unavailable_invitation()
    duplicates = find_duplicate_patients(
        db,
        responsible_doctor_id=(
            patient.responsible_doctor_id if patient else link.created_by_doctor_id
        ),
        display_name=request.display_name,
        date_of_birth=request.date_of_birth,
        phone=request.phone,
        exclude_patient_id=patient.id if patient else None,
    )
    if duplicates and not request.duplicate_acknowledged:
        raise duplicate_error(duplicates, public=True)
    if patient:
        latest = latest_patient_submission(db, link.id)
        if latest and latest.status == "pending":
            raise HTTPException(409, "信息已提交，等待医生审核，请勿重复提交。")
        if latest and latest.status == "approved" and not any(
            (request.document_name, request.document_mime_type, request.document_base64)
        ):
            raise HTTPException(409, "建档已经通过，无需重复提交；补交病历请选择文件。")
    if not request.consent_given:
        raise HTTPException(status_code=422, detail="Demo notice consent is required.")
    notice = current_patient_notice(db, now)
    if notice is None or notice.id != request.notice_version_id:
        raise HTTPException(
            status_code=409,
            detail="患者须知已更新或不可用，请重新阅读当前版本后再提交。",
        )
    document_fields = {}
    parts = (request.document_name, request.document_mime_type, request.document_base64)
    if any(part is not None for part in parts):
        if not all(parts):
            raise HTTPException(422, "请完整提供资料名称、类型和文件内容，或暂不上传。")
        document_bytes, suffix = decode_uploaded_document(request.document_base64, request.document_mime_type)
        upload_root = Path(os.getenv("INTAKE_UPLOAD_DIR", ".local/intake_uploads"))
        upload_root.mkdir(parents=True, exist_ok=True)
        storage_name = f"{secrets.token_hex(24)}{suffix}"
        (upload_root / storage_name).write_bytes(document_bytes)
        document_fields = {"document_name": Path(request.document_name).name, "document_mime_type": request.document_mime_type, "document_storage_name": storage_name, "document_sha256": hashlib.sha256(document_bytes).hexdigest()}
    submission = PatientIntakeSubmission(
        intake_link_id=link.id,
        submission_digest=submission_digest,
        display_name=request.display_name,
        sex=request.sex,
        date_of_birth=request.date_of_birth,
        phone=request.phone,
        operator_relationship=request.operator_relationship,
        notice_version=notice.version,
        consented_at=utc_for_sqlite(datetime.now(UTC)),
        duplicate_acknowledged=bool(duplicates and request.duplicate_acknowledged),
        duplicate_candidate_ids=[item.id for item in duplicates],
        **document_fields,
    )
    if link.patient_id is None:
        link.used_count += 1
    db.add(submission)
    db.flush()
    db.add(
        PatientDemoConsent(
            notice_version_id=notice.id,
            intake_submission_id=submission.id,
            patient_id=link.patient_id,
            consented_at=submission.consented_at,
            context="patient-qr-web" if link.patient_id else "anonymous-intake-web",
            notice_content_sha256=notice.content_sha256,
        )
    )
    db.commit()
    db.refresh(submission)
    return intake_submission_response(submission, db)


@app.get("/intake-submissions", response_model=list[IntakeSubmissionResponse])
def list_intake_submissions(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT))],
) -> list[IntakeSubmissionResponse]:
    items = db.scalars(
        select(PatientIntakeSubmission)
        .join(PatientIntakeLink, PatientIntakeSubmission.intake_link_id == PatientIntakeLink.id)
        .where(intake_scope(current_user))
        .order_by(PatientIntakeSubmission.id.desc())
    ).all()
    output = []
    for item in items:
        info = intake_submission_response(item, db)
        info.permissions = [action for action in ("view", "edit", "review") if db.scalar(
            select(PatientIntakeSubmission.id).join(PatientIntakeLink).where(PatientIntakeSubmission.id == item.id, intake_scope(current_user, action))
        ) is not None]
        output.append(info)
    return output


@app.get("/intake-submissions/{submission_id}/document", response_class=FileResponse)
def read_intake_document(
    submission_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT))],
) -> FileResponse:
    submission = db.scalar(
        select(PatientIntakeSubmission)
        .join(PatientIntakeLink, PatientIntakeSubmission.intake_link_id == PatientIntakeLink.id)
        .where(PatientIntakeSubmission.id == submission_id, intake_scope(current_user))
    )
    if submission is None:
        raise HTTPException(status_code=404, detail="Intake document was not found in the allowed data scope.")
    if not submission.document_storage_name or not submission.document_mime_type or not submission.document_name:
        raise HTTPException(status_code=404, detail="此次申请仅提交了基本信息，未上传病历文件。")
    path = Path(os.getenv("INTAKE_UPLOAD_DIR", ".local/intake_uploads")) / submission.document_storage_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="原始文件当前不可用，请联系管理员检查文件存储。")
    return FileResponse(path, media_type=submission.document_mime_type, filename=submission.document_name, headers={"Cache-Control": "no-store"})


@app.post("/intake-submissions/{submission_id}/review", response_model=IntakeSubmissionResponse)
def review_intake_submission(
    submission_id: int,
    request: IntakeReviewRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT))],
) -> IntakeSubmissionResponse:
    submission = db.scalar(
        select(PatientIntakeSubmission)
        .join(PatientIntakeLink, PatientIntakeSubmission.intake_link_id == PatientIntakeLink.id)
        .where(PatientIntakeSubmission.id == submission_id, intake_scope(current_user, "review"))
    )
    if submission is None:
        raise HTTPException(status_code=404, detail="Intake submission was not found in the allowed data scope.")
    if submission.status != "pending":
        return intake_submission_response(submission, db)
    if request.action == "reject":
        submission.status = "rejected"
    else:
        if not submission.notice_version:
            raise HTTPException(status_code=409, detail="Submission is incomplete and cannot be approved.")
        link = db.get(PatientIntakeLink, submission.intake_link_id)
        target_id = submission.created_patient_id or link.patient_id
        patient = db.get(Patient, target_id) if target_id else None
        if patient and patient.lifecycle_status == PatientStatus.ARCHIVED:
            raise HTTPException(409, "该档案已归档，不能审核新的普通补录；请先由所属医生恢复保留。")
        if patient is None:
            patient = Patient(
                patient_code=generate_record_code(db, Patient, Patient.patient_code, "P"),
                display_name=submission.display_name,
                responsible_doctor_id=link.created_by_doctor_id,
            )
            db.add(patient)
            db.flush()
        submission.status = "approved"
        submission.created_patient_id = patient.id
    submission.reviewed_by_id = current_user.id
    submission.reviewed_at = utc_for_sqlite(datetime.now(UTC))
    submission.review_note = request.review_note
    if submission.status == "approved":
        append_intake_profile(db, submission, patient, current_user)
        if submission.duplicate_acknowledged:
            db.add(
                PatientEvent(
                    patient_id=patient.id,
                    actor_id=current_user.id,
                    action="duplicate_keep",
                    details={"candidate_ids": submission.duplicate_candidate_ids},
                )
            )
    db.commit()
    db.refresh(submission)
    return intake_submission_response(submission, db)


@app.post(
    "/patients/{patient_id}/documents",
    response_model=PatientDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_patient_document(
    patient_id: int,
    request: PatientDocumentCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.PATIENT))],
) -> PatientDocumentResponse:
    patient = accessible_patient_or_404(db, patient_id, current_user)
    if patient.patient_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Patient was not found in the allowed data scope.")
    if patient.lifecycle_status == PatientStatus.ARCHIVED:
        raise HTTPException(409, "该档案已归档，不能继续提交普通资料。")
    if not request.consent_given:
        raise HTTPException(status_code=422, detail="当前患者须知的演示同意是提交资料的必要步骤。")
    notice = current_patient_notice(db)
    if notice is None or notice.id != request.notice_version_id:
        raise HTTPException(status_code=409, detail="患者须知已更新，请重新阅读当前版本后再提交。")

    document_bytes, suffix = decode_uploaded_document(
        request.document_base64,
        request.document_mime_type,
    )
    upload_root = patient_upload_root()
    upload_root.mkdir(parents=True, exist_ok=True)
    storage_name = f"{secrets.token_hex(24)}{suffix}"
    storage_path = upload_root / storage_name
    storage_path.write_bytes(document_bytes)
    now = utc_for_sqlite(datetime.now(UTC))
    document = PatientDocument(
        patient_id=patient.id,
        submitted_by_user_id=current_user.id,
        notice_version_id=notice.id,
        event_date=request.event_date,
        display_label=request.display_label,
        patient_note=request.patient_note or None,
        original_name=Path(request.document_name).name,
        mime_type=request.document_mime_type,
        storage_name=storage_name,
        sha256=hashlib.sha256(document_bytes).hexdigest(),
        size_bytes=len(document_bytes),
        notice_content_sha256=notice.content_sha256,
        consented_at=now,
        extraction_status="not_run",
        review_status="pending",
    )
    db.add(document)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        storage_path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail="资料提交失败，请重试。") from exc
    db.refresh(document)
    return patient_document_response(document, db)


@app.get(
    "/patients/{patient_id}/documents",
    response_model=list[PatientDocumentResponse],
)
def list_patient_documents(
    patient_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT))],
) -> list[PatientDocumentResponse]:
    patient = accessible_patient_or_404(db, patient_id, current_user)
    documents = db.scalars(
        select(PatientDocument)
        .where(PatientDocument.patient_id == patient.id)
        .order_by(PatientDocument.id.desc())
    ).all()
    documents.sort(
        key=lambda document: (
            document.confirmed_event_date or document.event_date,
            document.id,
        ),
        reverse=True,
    )
    return [patient_document_response(document, db) for document in documents]


@app.get("/patient-documents/{document_id}/file", response_class=FileResponse)
def read_patient_document_file(
    document_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT))],
) -> FileResponse:
    document = db.get(PatientDocument, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document was not found in the allowed data scope.")
    accessible_patient_or_404(db, document.patient_id, current_user)
    path = patient_upload_root() / document.storage_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Document file is unavailable.")
    return FileResponse(path, media_type=document.mime_type, filename=document.original_name, headers={"Cache-Control": "no-store"})


@app.post(
    "/patient-documents/{document_id}/review",
    response_model=PatientDocumentResponse,
)
def review_patient_document(
    document_id: int,
    request: PatientDocumentReviewRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT))],
) -> PatientDocumentResponse:
    document = db.get(PatientDocument, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document was not found in the allowed data scope.")
    accessible_patient_or_404(db, document.patient_id, current_user, "review")
    if document.review_status != "pending":
        return patient_document_response(document, db)
    if request.action == "approve":
        if not request.confirmed_event_date or not request.confirmed_label or not request.doctor_summary:
            raise HTTPException(status_code=422, detail="审核通过前请确认事件日期、资料名称和摘要。")
        document.review_status = "approved"
        document.confirmed_event_date = request.confirmed_event_date
        document.confirmed_label = request.confirmed_label
        document.doctor_summary = request.doctor_summary
    else:
        document.review_status = "rejected"
        document.doctor_summary = request.doctor_summary or "资料未通过审核，请重新提交清晰完整的虚构或去标识化资料。"
    document.reviewed_by_id = current_user.id
    document.reviewed_at = utc_for_sqlite(datetime.now(UTC))
    db.commit()
    db.refresh(document)
    return patient_document_response(document, db)


@app.post(
    "/patients/{patient_id}/encounters",
    response_model=EncounterResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_encounter(
    patient_id: int,
    request: EncounterCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR)),
    ],
) -> EncounterResponse:
    patient = accessible_patient_or_404(db, patient_id, current_user, "edit")
    encounter = Encounter(
        encounter_code=generate_record_code(db, Encounter, Encounter.encounter_code, "E"),
        patient_id=patient.id,
        doctor_id=current_user.id,
        occurred_at=utc_for_sqlite(request.occurred_at),
        display_label=request.display_label,
    )
    db.add(encounter)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="系统生成就诊编号时发生冲突，请重试。",
        ) from exc
    db.refresh(encounter)
    return encounter_response(encounter)


@app.get(
    "/patients/{patient_id}/encounters",
    response_model=list[EncounterResponse],
)
def list_encounters(
    patient_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR, UserRole.STUDENT, UserRole.PATIENT)),
    ],
) -> list[EncounterResponse]:
    patient = accessible_patient_or_404(db, patient_id, current_user)
    encounters = db.scalars(
        select(Encounter)
        .where(Encounter.patient_id == patient.id)
        .order_by(Encounter.occurred_at, Encounter.id)
    ).all()
    return [encounter_response(encounter) for encounter in encounters]


@app.get("/demo/admin", response_model=RoleDemoResponse)
def admin_demo(
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.ADMIN)),
    ],
) -> RoleDemoResponse:
    return role_demo_response(current_user, "Admin demo access granted.")


@app.get("/demo/doctor", response_model=RoleDemoResponse)
def doctor_demo(
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.DOCTOR)),
    ],
) -> RoleDemoResponse:
    return role_demo_response(current_user, "Doctor demo access granted.")


@app.get("/demo/patient", response_model=RoleDemoResponse)
def patient_demo(
    current_user: Annotated[
        User,
        Depends(require_roles(UserRole.PATIENT)),
    ],
) -> RoleDemoResponse:
    return role_demo_response(current_user, "Patient demo access granted.")
