"""Add one row per request for the dashboard, and remember which data files were loaded."""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "request_log",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("request_id", sa.String(36), nullable=False, index=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("route", sa.String(100), nullable=False),
        sa.Column("status", sa.Integer, nullable=False),
        sa.Column("role", sa.String(20)),
        sa.Column("outcome", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(50)),
        sa.Column("error_type", sa.String(100)),
        sa.Column("error_step", sa.String(50)),
        sa.Column("error_at", sa.String(200)),
        sa.Column("duration_ms", sa.Float, nullable=False),
        sa.Column("steps", sa.JSON, nullable=False),
        sa.Column("model_calls", sa.Integer, nullable=False),
        sa.Column("input_tokens", sa.Integer, nullable=False),
        sa.Column("output_tokens", sa.Integer, nullable=False),
        sa.Column("cost_usd", sa.Numeric(12, 8), nullable=False),
        sa.CheckConstraint("outcome IN ('ok', 'refused', 'rejected', 'error')", name="outcome"),
    )
    op.create_table(
        "loaded_files",
        sa.Column("name", sa.String(50), primary_key=True),
        sa.Column("sha256", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("loaded_files")
    op.drop_table("request_log")
