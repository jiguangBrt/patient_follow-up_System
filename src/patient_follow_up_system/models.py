from datetime import date, datetime
from enum import StrEnum
from typing import ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import (
    Enum as SqlEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, synonym

from patient_follow_up_system.database import Base


class UserRole(StrEnum):
    ADMIN = "admin"
    DOCTOR = "doctor"
    STUDENT = "student"
    PATIENT = "patient"


class PatientStatus(StrEnum):
    INCOMPLETE = "incomplete"
    ACTIVE = "active"
    ARCHIVED = "archived"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        index=True,
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    credential_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    role: Mapped[UserRole] = mapped_column(
        SqlEnum(
            UserRole,
            name="user_role",
            native_enum=False,
            values_callable=lambda enum_type: [role.value for role in enum_type],
        ),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    mentor_doctor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )


class PatientGrant(Base):
    """Current student settings; patient_id only preserves legacy limited scopes."""

    __tablename__ = "patient_grants"
    __table_args__ = (
        CheckConstraint("(starts_at IS NULL AND ends_at IS NULL) OR (starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at)", name="ck_patient_grant_dates"),
        CheckConstraint("can_view OR (NOT can_edit AND NOT can_review)", name="ck_patient_grant_view"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), index=True, nullable=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    granted_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(300))
    can_view: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    can_edit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    can_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp())


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (
        CheckConstraint(
            "lifecycle_status IN ('incomplete', 'active', 'archived')",
            name="ck_patient_lifecycle_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_code: Mapped[str] = mapped_column(
        String(32),
        unique=True,
        index=True,
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    patient_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"),
        unique=True,
        index=True,
        nullable=True,
    )
    responsible_doctor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"),
        index=True,
        nullable=True,
    )
    lifecycle_status: Mapped[str] = mapped_column(
        String(20), default=PatientStatus.INCOMPLETE.value, server_default="incomplete", nullable=False
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    archive_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )


class Encounter(Base):
    __tablename__ = "encounters"

    id: Mapped[int] = mapped_column(primary_key=True)
    encounter_code: Mapped[str] = mapped_column(
        String(32),
        unique=True,
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id"),
        index=True,
        nullable=False,
    )
    doctor_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    display_label: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )


class PatientInvitation(Base):
    __tablename__ = "patient_invitations"
    __table_args__ = (
        CheckConstraint("max_uses > 0", name="ck_invitation_max_uses_positive"),
        CheckConstraint("used_count >= 0", name="ck_invitation_used_count_nonnegative"),
        CheckConstraint(
            "used_count <= max_uses",
            name="ck_invitation_used_count_within_limit",
        ),
        CheckConstraint(
            "failed_verification_attempts >= 0",
            name="ck_invitation_failed_attempts_nonnegative",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    token_digest: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
    )
    verification_code_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id"),
        index=True,
        nullable=False,
    )
    encounter_id: Mapped[int | None] = mapped_column(
        ForeignKey("encounters.id"),
        index=True,
        nullable=True,
    )
    created_by_doctor_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    max_uses: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )
    used_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    failed_verification_attempts: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class PatientIntakeLink(Base):
    __tablename__ = "patient_intake_links"
    __table_args__ = (
        CheckConstraint("max_submissions > 0", name="ck_intake_link_max_positive"),
        CheckConstraint("used_count >= 0", name="ck_intake_link_used_nonnegative"),
        CheckConstraint("used_count <= max_submissions", name="ck_intake_link_within_limit"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    created_by_doctor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), unique=True, nullable=True)
    access_nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    max_submissions: Mapped[int] = mapped_column(Integer, default=100, server_default="100", nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PatientIntakeLinkEvent(Base):
    __tablename__ = "patient_intake_link_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    intake_link_id: Mapped[int] = mapped_column(ForeignKey("patient_intake_links.id"), index=True, nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    previous_token_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)


class PatientIntakeSubmission(Base):
    __tablename__ = "patient_intake_submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    intake_link_id: Mapped[int] = mapped_column(ForeignKey("patient_intake_links.id"), index=True, nullable=False)
    submission_digest: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    submitted_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    sex: Mapped[str] = mapped_column(String(20), nullable=False)
    date_of_birth: Mapped[str] = mapped_column(String(10), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    operator_relationship: Mapped[str] = mapped_column(String(30), nullable=False)
    notice_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    document_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    document_mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    document_storage_name: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    document_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extraction_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending", index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), nullable=True)
    duplicate_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    duplicate_candidate_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    reviewed_by_doctor_id = synonym("reviewed_by_id")


class PatientNoticeVersion(Base):
    __tablename__ = "patient_notice_versions"
    __table_args__ = (
        UniqueConstraint("notice_key", "version", name="uq_patient_notice_key_version"),
        Index(
            "uq_patient_notice_one_published",
            "notice_key",
            unique=True,
            sqlite_where=text("status = 'published' AND retired_at IS NULL"),
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'retired')",
            name="ck_patient_notice_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    notice_key: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    published_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    is_legacy_incomplete: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)


class PatientDemoConsent(Base):
    __tablename__ = "patient_demo_consents"
    __table_args__ = (
        UniqueConstraint("intake_submission_id", "notice_version_id", name="uq_intake_notice_consent"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    notice_version_id: Mapped[int] = mapped_column(ForeignKey("patient_notice_versions.id"), index=True, nullable=False)
    intake_submission_id: Mapped[int] = mapped_column(ForeignKey("patient_intake_submissions.id"), index=True, nullable=False)
    patient_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), index=True, nullable=True)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    context: Mapped[str] = mapped_column(String(50), nullable=False)
    notice_content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    is_legacy_incomplete: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)


class PatientDocument(Base):
    __tablename__ = "patient_documents"
    __table_args__ = (
        CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected')",
            name="ck_patient_document_review_status",
        ),
        CheckConstraint(
            "extraction_status IN ('pending', 'not_run')",
            name="ck_patient_document_extraction_status",
        ),
        CheckConstraint("size_bytes > 0", name="ck_patient_document_size_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    submitted_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    notice_version_id: Mapped[int] = mapped_column(ForeignKey("patient_notice_versions.id"), index=True, nullable=False)
    event_date: Mapped[date] = mapped_column(nullable=False, index=True)
    display_label: Mapped[str] = mapped_column(String(100), nullable=False)
    patient_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    notice_content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(20), default="not_run", server_default="not_run", nullable=False)
    review_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending", index=True, nullable=False)
    confirmed_event_date: Mapped[date | None] = mapped_column(nullable=True, index=True)
    confirmed_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    doctor_summary: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
    reviewed_by_doctor_id = synonym("reviewed_by_id")


class PatientEvent(Base):
    __tablename__ = "patient_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)


class AccountEvent(Base):
    __tablename__ = "account_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    target_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)


class UserOnboardingState(Base):
    __tablename__ = "user_onboarding_states"
    __table_args__ = (
        UniqueConstraint("user_id", "tour_key", name="uq_onboarding_user_tour"),
        CheckConstraint(
            "status IN ('pending', 'completed', 'skipped')",
            name="ck_onboarding_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    tour_key: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )


class ClinicalDocument(Base):
    """OCR workspace; patient_id stays NULL until a doctor explicitly files it."""
    __tablename__ = "clinical_documents"
    __table_args__ = (
        CheckConstraint("status IN ('buffered', 'filed', 'rejected')", name="ck_clinical_status"),
        CheckConstraint("extraction_status IN ('not_run', 'ready', 'manual', 'failed')", name="ck_clinical_extraction"),
        CheckConstraint("status != 'filed' OR patient_id IS NOT NULL", name="ck_clinical_filed_patient"),
        UniqueConstraint("source_kind", "source_id", name="uq_clinical_source"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_doctor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), index=True)
    visit_date: Mapped[date | None] = mapped_column(nullable=True)
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="buffer")
    source_id: Mapped[int | None] = mapped_column(Integer)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_name: Mapped[str] = mapped_column(String(100), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="buffered")
    extraction_status: Mapped[str] = mapped_column(String(20), nullable=False, default="not_run")
    extraction_error: Mapped[str | None] = mapped_column(String(500))
    extraction_version: Mapped[str | None] = mapped_column(String(100))
    document_type: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    pages: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
    __mapper_args__: ClassVar[dict] = {"version_id_col": version}


class ClinicalField(Base):
    __tablename__ = "clinical_fields"
    __table_args__ = (
        UniqueConstraint("document_id", "key", name="uq_clinical_field_key"),
        CheckConstraint("review_status IN ('pending', 'confirmed', 'corrected')", name="ck_clinical_field_review"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("clinical_documents.id"), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(50), nullable=False)
    candidate_value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column()
    candidate_status: Mapped[str] = mapped_column(String(20), default="missing", nullable=False)
    evidence: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    review_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    confirmed_value: Mapped[str | None] = mapped_column(Text)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClinicalReviewEvent(Base):
    __tablename__ = "clinical_review_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("clinical_documents.id"), index=True, nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    changes: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
