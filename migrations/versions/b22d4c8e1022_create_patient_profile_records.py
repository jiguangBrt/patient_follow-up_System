"""Create versioned patient profiles and extend intake basics."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa

revision = "b22d4c8e1022"
down_revision = "c31f9a2e8d04"
branch_labels = None
depends_on = None


def datetime_value(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def local_date(value):
    value = datetime_value(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(ZoneInfo("Asia/Shanghai")).date()


def unknown_lifestyle():
    return {
        "smoking": "未知/待确认",
        "cigarettes_per_day": None,
        "smoking_years": None,
        "quit_smoking_month": None,
        "drinking": "未知/待确认",
        "drinking_frequency": None,
        "alcohol_amount": None,
        "drinking_years": None,
        "quit_drinking_month": None,
        "diet": [],
        "diet_other": None,
        "sleep_quality": "未知/待确认",
        "sleep_hours": None,
        "sleep_start": None,
        "sleep_end": None,
    }


def upgrade():
    with op.batch_alter_table("patient_intake_submissions") as batch_op:
        batch_op.add_column(sa.Column("phone", sa.String(length=30), nullable=True))
        batch_op.alter_column(
            "date_of_birth",
            existing_type=sa.Date(),
            type_=sa.String(length=10),
            existing_nullable=False,
        )

    op.create_table(
        "patient_profile_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("recorded_on", sa.Date(), nullable=False),
        sa.Column("basic", sa.JSON(), nullable=False),
        sa.Column("lifestyle", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("intake_submission_id", sa.Integer(), sa.ForeignKey("patient_intake_submissions.id"), nullable=True),
        sa.Column("operator_relationship", sa.String(length=30), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirmed_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.UniqueConstraint("patient_id", "version", name="uq_patient_profile_version"),
        sa.UniqueConstraint("intake_submission_id", name="uq_patient_profile_intake"),
        sa.CheckConstraint("status IN ('draft', 'confirmed')", name="ck_patient_profile_status"),
        sa.CheckConstraint("source IN ('intake', 'staff')", name="ck_patient_profile_source"),
    )
    op.create_index(
        "ix_patient_profile_records_patient_id",
        "patient_profile_records",
        ["patient_id"],
    )

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, created_patient_id, display_name, sex, date_of_birth, phone, "
            "operator_relationship, submitted_by_user_id, reviewed_by_doctor_id, reviewed_at, created_at "
            "FROM patient_intake_submissions "
            "WHERE status = 'approved' AND created_patient_id IS NOT NULL ORDER BY id"
        )
    ).mappings()
    profile_table = sa.table(
        "patient_profile_records",
        sa.column("patient_id", sa.Integer),
        sa.column("version", sa.Integer),
        sa.column("recorded_on", sa.Date),
        sa.column("basic", sa.JSON),
        sa.column("lifestyle", sa.JSON),
        sa.column("source", sa.String),
        sa.column("intake_submission_id", sa.Integer),
        sa.column("operator_relationship", sa.String),
        sa.column("status", sa.String),
        sa.column("created_by_id", sa.Integer),
        sa.column("confirmed_by_id", sa.Integer),
        sa.column("confirmed_at", sa.DateTime),
        sa.column("created_at", sa.DateTime),
    )
    migrated_patients = set()
    for row in rows:
        patient_id = row["created_patient_id"]
        if patient_id in migrated_patients:
            continue
        migrated_patients.add(patient_id)
        basic = {
            "display_name": row["display_name"],
            "sex": row["sex"],
            "date_of_birth": row["date_of_birth"],
            "phone": row["phone"],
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
        connection.execute(
            profile_table.insert().values(
                patient_id=patient_id,
                version=1,
                recorded_on=local_date(row["created_at"]),
                basic=basic,
                lifestyle=unknown_lifestyle(),
                source="intake",
                intake_submission_id=row["id"],
                operator_relationship=row["operator_relationship"],
                status="confirmed",
                created_by_id=row["submitted_by_user_id"],
                confirmed_by_id=row["reviewed_by_doctor_id"],
                confirmed_at=datetime_value(row["reviewed_at"]),
                created_at=datetime_value(row["created_at"]),
            )
        )


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT COUNT(*) FROM patient_profile_records")):
        raise RuntimeError("已有正式档案版本，拒绝降级删除；请先备份并人工处理。")
    if connection.scalar(sa.text("SELECT COUNT(*) FROM patient_intake_submissions WHERE length(date_of_birth) = 7")):
        raise RuntimeError("已有年月出生日期，旧版本无法表示，拒绝降级。")
    op.drop_index("ix_patient_profile_records_patient_id", table_name="patient_profile_records")
    op.drop_table("patient_profile_records")
    with op.batch_alter_table("patient_intake_submissions") as batch_op:
        batch_op.alter_column(
            "date_of_birth",
            existing_type=sa.String(length=10),
            type_=sa.Date(),
            existing_nullable=False,
        )
        batch_op.drop_column("phone")
