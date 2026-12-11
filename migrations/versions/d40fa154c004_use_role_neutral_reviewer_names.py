"""Use role-neutral reviewer names while preserving review history."""

from alembic import op

revision = "d40fa154c004"
down_revision = "c30e9143b003"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("patient_intake_submissions") as batch:
        batch.alter_column("reviewed_by_doctor_id", new_column_name="reviewed_by_id")
    with op.batch_alter_table("patient_documents") as batch:
        batch.alter_column("reviewed_by_doctor_id", new_column_name="reviewed_by_id")
    op.drop_index("ix_patient_documents_reviewed_by_doctor_id", table_name="patient_documents")
    op.create_index(
        "ix_patient_documents_reviewed_by_id",
        "patient_documents",
        ["reviewed_by_id"],
    )


def downgrade():
    op.drop_index("ix_patient_documents_reviewed_by_id", table_name="patient_documents")
    with op.batch_alter_table("patient_documents") as batch:
        batch.alter_column("reviewed_by_id", new_column_name="reviewed_by_doctor_id")
    op.create_index(
        "ix_patient_documents_reviewed_by_doctor_id",
        "patient_documents",
        ["reviewed_by_doctor_id"],
    )
    with op.batch_alter_table("patient_intake_submissions") as batch:
        batch.alter_column("reviewed_by_id", new_column_name="reviewed_by_doctor_id")
