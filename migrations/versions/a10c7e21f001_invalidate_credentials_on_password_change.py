"""Invalidate persisted credentials after a password change."""

from alembic import op
import sqlalchemy as sa

revision = "a10c7e21f001"
down_revision = "b22d4c8e1022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "credential_version",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )


def downgrade():
    changed = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM users WHERE credential_version != 0")
    ).scalar_one()
    if changed:
        raise RuntimeError("Refusing to discard credential invalidation state during downgrade.")
    op.drop_column("users", "credential_version")
