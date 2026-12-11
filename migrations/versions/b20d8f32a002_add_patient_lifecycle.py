"""Patient lifecycle, duplicate acknowledgement, and lifecycle history."""

from alembic import op
import sqlalchemy as sa

revision = "b20d8f32a002"
down_revision = "a10c7e21f001"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("patients") as batch:
        batch.add_column(sa.Column("lifecycle_status", sa.String(20), server_default="incomplete", nullable=False))
        batch.add_column(sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("archived_by_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("archive_reason", sa.String(500), nullable=True))
        batch.create_foreign_key("fk_patients_archived_by", "users", ["archived_by_id"], ["id"])
        batch.create_check_constraint(
            "ck_patient_lifecycle_status",
            "lifecycle_status IN ('incomplete', 'active', 'archived')",
        )
    op.execute(
        "UPDATE patients SET lifecycle_status = 'active' WHERE EXISTS "
        "(SELECT 1 FROM patient_profile_records "
        "WHERE patient_profile_records.patient_id = patients.id "
        "AND patient_profile_records.status = 'confirmed')"
    )
    with op.batch_alter_table("patient_intake_submissions") as batch:
        batch.add_column(sa.Column("duplicate_acknowledged", sa.Boolean(), server_default="0", nullable=False))
        batch.add_column(sa.Column("duplicate_candidate_ids", sa.JSON(), server_default="[]", nullable=False))
    op.create_table(
        "patient_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
    )
    op.create_index("ix_patient_events_patient_id", "patient_events", ["patient_id"])


def downgrade():
    bind = op.get_bind()
    archived = bind.execute(sa.text("SELECT COUNT(*) FROM patients WHERE lifecycle_status = 'archived'")).scalar_one()
    events = bind.execute(sa.text("SELECT COUNT(*) FROM patient_events")).scalar_one()
    if archived or events:
        raise RuntimeError("Refusing to discard patient lifecycle history during downgrade.")
    op.drop_index("ix_patient_events_patient_id", table_name="patient_events")
    op.drop_table("patient_events")
    with op.batch_alter_table("patient_intake_submissions") as batch:
        batch.drop_column("duplicate_candidate_ids")
        batch.drop_column("duplicate_acknowledged")
    with op.batch_alter_table("patients") as batch:
        batch.drop_constraint("ck_patient_lifecycle_status", type_="check")
        batch.drop_constraint("fk_patients_archived_by", type_="foreignkey")
        batch.drop_column("archive_reason")
        batch.drop_column("archived_by_id")
        batch.drop_column("archived_at")
        batch.drop_column("lifecycle_status")
