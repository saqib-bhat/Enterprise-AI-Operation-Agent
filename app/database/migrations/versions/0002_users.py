"""Add users, sessions and usage counters, and forbid deciding your own request."""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("username", sa.String(50), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255)),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('viewer', 'requester', 'approver', 'admin')", name="role"),
    )
    op.create_table(
        "user_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.create_table(
        "usage_counters",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("count", sa.Integer, nullable=False),
    )
    # NOT VALID: older rows hold free text names, so only new decisions are checked.
    op.execute("ALTER TABLE approval_requests ADD CONSTRAINT ck_approval_requests_not_own "
               "CHECK (decided_by <> requested_by) NOT VALID")


def downgrade() -> None:
    op.execute("ALTER TABLE approval_requests DROP CONSTRAINT ck_approval_requests_not_own")
    for table in ("usage_counters", "user_sessions", "users"):
        op.drop_table(table)
