"""Audit patient QR creation, rotation, and revocation."""

from alembic import op
import sqlalchemy as sa

revision = "c30e9143b003"
down_revision = "b20d8f32a002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "patient_intake_link_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("intake_link_id", sa.Integer(), sa.ForeignKey("patient_intake_links.id"), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("previous_token_digest", sa.String(64), nullable=True),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
    )
    op.create_index(
        "ix_patient_intake_link_events_intake_link_id",
        "patient_intake_link_events",
        ["intake_link_id"],
    )


def downgrade():
    events = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM patient_intake_link_events")).scalar_one()
    if events:
        raise RuntimeError("Refusing to discard QR rotation and revocation history during downgrade.")
    op.drop_index("ix_patient_intake_link_events_intake_link_id", table_name="patient_intake_link_events")
    op.drop_table("patient_intake_link_events")
