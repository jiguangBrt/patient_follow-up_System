from datetime import date, datetime

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from patient_follow_up_system.database import Base


class PatientProfileRecord(Base):
    __tablename__ = "patient_profile_records"
    __table_args__ = (
        UniqueConstraint("patient_id", "version", name="uq_patient_profile_version"),
        CheckConstraint("status IN ('draft', 'confirmed')", name="ck_patient_profile_status"),
        CheckConstraint("source IN ('intake', 'staff')", name="ck_patient_profile_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    recorded_on: Mapped[date] = mapped_column(Date, nullable=False)
    basic: Mapped[dict] = mapped_column(JSON, nullable=False)
    lifestyle: Mapped[dict] = mapped_column(JSON, nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    intake_submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("patient_intake_submissions.id"), unique=True, nullable=True
    )
    operator_relationship: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )
